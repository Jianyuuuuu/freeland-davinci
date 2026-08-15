"""Small in-process execution boundary for the Resolve remote bridge.

The worker deliberately does not try to kill a stuck Python thread.  A timeout
opens the circuit, cancels work which has not started, and emits a watchdog
event so a supervising process can terminate this worker if necessary.
"""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Any, Callable, Generic, TypeVar, cast

from .adapter import ResolveAdapter


T = TypeVar("T")


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class ResolveWorkerError(RuntimeError):
    """Base error raised by the Resolve worker boundary."""


class WorkerClosedError(ResolveWorkerError):
    pass


class CircuitOpenError(ResolveWorkerError):
    pass


class DuplicateRequestError(ResolveWorkerError):
    pass


class RequestTimeoutError(ResolveWorkerError, TimeoutError):
    pass


@dataclass(frozen=True)
class WatchdogEvent:
    request_id: str
    timeout_seconds: float
    mutation: bool


@dataclass
class _RequestRecord(Generic[T]):
    mutation: bool
    status: str = "pending"
    result: T | None = None
    error: BaseException | None = None


class ResolveWorker:
    """Run Resolve calls serially on one reusable worker thread.

    ``request_id`` is the idempotency boundary.  A completed request returns
    its cached result when submitted again, while in-flight, failed, cancelled,
    or timed-out IDs are rejected without executing the operation again.

    Mutations never retry.  Read-only calls retry only when ``retries`` is
    explicitly greater than zero.  Timeout is a watchdog budget for the whole
    request, including queue time and any read retries.
    """

    def __init__(
        self,
        adapter_factory: Callable[[], ResolveAdapter] = ResolveAdapter,
        *,
        default_timeout: float | None = None,
        cooldown_seconds: float = 0.0,
        on_watchdog_trip: Callable[[WatchdogEvent], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if default_timeout is not None and default_timeout <= 0:
            raise ValueError("default_timeout must be greater than zero")
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds cannot be negative")

        self._adapter_factory = adapter_factory
        self._default_timeout = default_timeout
        self._cooldown_seconds = cooldown_seconds
        self._on_watchdog_trip = on_watchdog_trip
        self._clock = clock
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="resolve-worker")
        # Future callbacks may run synchronously inside ``cancel()`` or
        # ``add_done_callback()``.  Re-entrancy prevents those callbacks from
        # deadlocking while state transitions still remain serialized.
        self._lock = threading.RLock()
        self._adapter: ResolveAdapter | None = None
        self._adapter_closed = False
        self._closed = False
        self._circuit_state = CircuitState.CLOSED
        self._circuit_reason: str | None = None
        self._circuit_opened_at: float | None = None
        self._requests: dict[str, _RequestRecord[Any]] = {}
        self._pending: set[Future[Any]] = set()

    @property
    def circuit_state(self) -> CircuitState:
        with self._lock:
            return self._circuit_state

    @property
    def circuit_reason(self) -> str | None:
        with self._lock:
            return self._circuit_reason

    def execute(
        self,
        operation: Callable[[ResolveAdapter], T],
        *,
        request_id: str,
        mutation: bool = False,
        timeout: float | None = None,
        retries: int = 0,
    ) -> T:
        if not request_id or not request_id.strip():
            raise ValueError("request_id must be a non-empty string")
        if retries < 0:
            raise ValueError("retries cannot be negative")
        if mutation and retries:
            raise ValueError("mutation requests cannot be retried")
        budget = self._default_timeout if timeout is None else timeout
        if budget is not None and budget <= 0:
            raise ValueError("timeout must be greater than zero")

        with self._lock:
            self._ensure_available_locked()
            previous = self._requests.get(request_id)
            if previous is not None:
                if previous.mutation != mutation:
                    raise DuplicateRequestError(
                        f"Request id {request_id!r} was already used with a different operation kind"
                    )
                if previous.status == "completed":
                    return cast(T, previous.result)
                raise DuplicateRequestError(
                    f"Request id {request_id!r} already has status {previous.status}; it will not be executed again"
                )

            record: _RequestRecord[T] = _RequestRecord(mutation=mutation)
            self._requests[request_id] = record
            future = self._executor.submit(self._run, operation, retries)
            self._pending.add(future)
            future.add_done_callback(self._future_done)

        try:
            result = future.result(timeout=budget)
        except TimeoutError as exc:
            with self._lock:
                record.status = "timed_out"
                record.error = exc
                self._trip_circuit_locked(f"request {request_id!r} exceeded {budget} seconds", future)
            event = WatchdogEvent(request_id=request_id, timeout_seconds=cast(float, budget), mutation=mutation)
            if self._on_watchdog_trip is not None:
                try:
                    self._on_watchdog_trip(event)
                except Exception:
                    # Watchdog notification is best-effort; hook failure must
                    # not hide the request timeout which opened the circuit.
                    pass
            raise RequestTimeoutError(
                f"Resolve request {request_id!r} exceeded its {budget} second watchdog budget"
            ) from exc
        except CancelledError as exc:
            with self._lock:
                record.status = "cancelled"
                record.error = exc
            raise CircuitOpenError(
                f"Resolve request {request_id!r} was cancelled because the worker circuit opened"
            ) from exc
        except BaseException as exc:
            with self._lock:
                record.status = "failed"
                record.error = exc
            raise
        else:
            with self._lock:
                record.status = "completed"
                record.result = result
            return result

    def reset_circuit(
        self,
        health_check: Callable[[ResolveAdapter], Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> None:
        """Close an open circuit after cooldown and a successful health check.

        Reset is refused while a timed-out call is still running because a
        Python thread cannot be terminated safely.  A process supervisor should
        replace the process instead when that call never returns.
        """

        with self._lock:
            if self._closed:
                raise WorkerClosedError("Resolve worker is closed")
            if self._circuit_state is CircuitState.CLOSED:
                return
            if any(not future.done() for future in self._pending):
                raise CircuitOpenError("Cannot reset while a timed-out Resolve call is still running")
            opened_at = self._circuit_opened_at
            if opened_at is not None:
                remaining = self._cooldown_seconds - (self._clock() - opened_at)
                if remaining > 0:
                    raise CircuitOpenError(f"Circuit cooldown has {remaining:.3f} seconds remaining")
            if health_check is None:
                raise CircuitOpenError("A health check is required to reset an open circuit")
            self._circuit_state = CircuitState.HALF_OPEN

        check_future = self._executor.submit(self._run, health_check, 0)
        with self._lock:
            self._pending.add(check_future)
            check_future.add_done_callback(self._future_done)
        try:
            check_future.result(timeout=timeout)
        except BaseException as exc:
            with self._lock:
                self._circuit_state = CircuitState.OPEN
                self._circuit_reason = f"health check failed: {exc}"
                self._circuit_opened_at = self._clock()
            raise CircuitOpenError("Resolve worker health check failed") from exc

        with self._lock:
            self._circuit_state = CircuitState.CLOSED
            self._circuit_reason = None
            self._circuit_opened_at = None

    def close(self, *, wait: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for future in self._pending:
                future.cancel()
        self._executor.shutdown(wait=wait, cancel_futures=True)
        if wait:
            self._close_adapter()

    def __enter__(self) -> "ResolveWorker":
        with self._lock:
            if self._closed:
                raise WorkerClosedError("Resolve worker is closed")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def _run(self, operation: Callable[[ResolveAdapter], T], retries: int) -> T:
        adapter = self._get_adapter()
        for attempt in range(retries + 1):
            try:
                return operation(adapter)
            except Exception:
                if attempt == retries:
                    raise
        raise AssertionError("unreachable")

    def _get_adapter(self) -> ResolveAdapter:
        # Only the single executor thread calls this method.
        if self._adapter is None:
            self._adapter = self._adapter_factory()
        return self._adapter

    def _future_done(self, future: Future[Any]) -> None:
        should_close = False
        with self._lock:
            self._pending.discard(future)
            should_close = self._closed and not self._pending
        if should_close:
            self._close_adapter()

    def _close_adapter(self) -> None:
        with self._lock:
            if self._adapter_closed:
                return
            self._adapter_closed = True
            adapter = self._adapter
        if adapter is not None:
            adapter.close()

    def _ensure_available_locked(self) -> None:
        if self._closed:
            raise WorkerClosedError("Resolve worker is closed")
        if self._circuit_state is not CircuitState.CLOSED:
            reason = self._circuit_reason or "health check in progress"
            raise CircuitOpenError(f"Resolve worker circuit is {self._circuit_state.value}: {reason}")

    def _trip_circuit_locked(self, reason: str, timed_out_future: Future[Any]) -> None:
        self._circuit_state = CircuitState.OPEN
        self._circuit_reason = reason
        self._circuit_opened_at = self._clock()
        for future in self._pending:
            if future is not timed_out_future:
                future.cancel()
