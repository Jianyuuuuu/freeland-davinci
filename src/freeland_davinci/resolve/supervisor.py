"""Process boundary for Resolve operations which may block indefinitely.

Only a fixed registry of top-level production handlers is callable.  Payloads
are normalized through JSON before they cross the process boundary, so callers
cannot smuggle callables or arbitrary pickle objects into the child.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import math
import multiprocessing
from multiprocessing.connection import Connection, wait
import os
from pathlib import Path
import re
import tempfile
import time
from types import MappingProxyType
from typing import Any

from .adapter import ResolveAdapter
from .errors import DavinciError, ErrorCode


OperationHandler = Callable[[dict[str, Any]], Any]

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_COMMON_FIELDS = frozenset(
    {
        "spec_path",
        "fps",
        "mode",
        "backend",
        "request_id",
        "settle_seconds",
        "timeline_name",
        "track_type",
        "track_index",
        "item_index",
        "name",
        "item_id",
        "current",
        "comp_index",
        "comp_name",
    }
)
_TARGET_FIELDS = frozenset(
    {
        "timeline_name",
        "track_type",
        "track_index",
        "item_index",
        "name",
        "item_id",
        "current",
        "comp_index",
        "comp_name",
    }
)
_PROBE_FIELDS = frozenset(
    {
        "project_name",
        "timeline_name",
        "track_type",
        "track_index",
        "item_index",
        "item_id",
        "comp_index",
        "comp_name",
        "probe_ids",
        "request_id",
        "timeout_seconds",
        "settle_seconds",
        "render_output_dir",
    }
)
_OPERATION_FIELDS = MappingProxyType(
    {
        "fusion_motion.check": _COMMON_FIELDS,
        "fusion_motion.render": _COMMON_FIELDS
        | {"project_name", "output_dir", "image_format", "allow_render"},
        "fusion_motion.plan": _COMMON_FIELDS,
        "fusion_motion.apply": _COMMON_FIELDS
        | {
            "dry_run",
            "allow_unverified_inplace",
            "allow_provisioned_loader_skeleton",
            "project_name",
            "hero_output_dir",
            "allow_hero_render",
        },
        "fusion_motion.apply_batch": frozenset(
            {
                "manifest_path",
                "timeline_name",
                "track_index",
                "mode",
                "settle_seconds",
                "allow_provisioned_loader_skeleton",
                "request_id",
                "dry_run",
            }
        ),
        "fusion_motion.import_batch": frozenset(
            {
                "manifest_path",
                "timeline_name",
                "track_index",
                "record_frame",
                "bin_path",
                "asset_dir",
                "width",
                "height",
                "settle_seconds",
                "request_id",
                "create_timeline",
                "save_project",
                "expected_project",
                "aesthetic_certification_run",
                "dry_run",
            }
        ),
        "fusion_motion.provision": frozenset(
            {
                "spec_path",
                "request_id",
                "timeline_name",
                "track_index",
                "record_frame",
                "comp_name",
                "bin_path",
                "asset_dir",
                "width",
                "height",
                "settle_seconds",
                "dry_run",
            }
        ),
        "fusion_motion.provision_batch": frozenset(
            {
                "manifest_path",
                "request_id",
                "timeline_name",
                "track_index",
                "record_frame",
                "bin_path",
                "asset_dir",
                "width",
                "height",
                "settle_seconds",
                "verify_fusion_page_transition",
                "dry_run",
            }
        ),
        "fusion_motion.inspect": _TARGET_FIELDS | {"request_id"},
        "fusion_motion.acceptance": frozenset(
            {
                "case_id",
                "project_name",
                "timeline_name",
                "record_frame",
                "hero_output_dir",
                "request_id",
                "timeout_seconds",
                "settle_seconds",
                "asset_dir",
                "allow_mutation",
            }
        ),
        "fusion_motion.acceptance_preflight": frozenset(
            {
                "case_id",
                "project_name",
                "timeline_name",
                "record_frame",
                "hero_output_dir",
                "request_id",
                "timeout_seconds",
                "settle_seconds",
                "asset_dir",
            }
        ),
        "fusion_motion.gate0": frozenset(
            {
                "manifest_path",
                "project_name",
                "timeline_name",
                "fps",
                "width",
                "height",
                "record_frame",
                "append_record_frame",
                "track_index",
                "asset_dir",
                "request_id",
                "timeout_seconds",
                "settle_seconds",
                "allow_mutation",
            }
        ),
        "fusion_motion.gate0_preflight": frozenset(
            {
                "manifest_path",
                "project_name",
                "timeline_name",
                "fps",
                "width",
                "height",
                "record_frame",
                "append_record_frame",
                "track_index",
                "asset_dir",
                "request_id",
                "settle_seconds",
            }
        ),
        "fusion.capabilities": _TARGET_FIELDS | {"request_id"},
        "fusion.probe.preflight": _PROBE_FIELDS,
        "fusion.probe.run": _PROBE_FIELDS | {"allow_mutation"},
    }
)


def _fusion_motion_plan(payload: dict[str, Any]) -> Any:
    return _run_fusion_motion("plan", payload)


def _fusion_motion_check(payload: dict[str, Any]) -> Any:
    return _run_fusion_motion("check", payload)


def _fusion_motion_render(payload: dict[str, Any]) -> Any:
    return _run_fusion_motion("render", payload)


def _fusion_motion_apply(payload: dict[str, Any]) -> Any:
    return _run_fusion_motion("apply", payload)


def _fusion_motion_provision(payload: dict[str, Any]) -> Any:
    from freeland_davinci.services.fusion import FusionService
    from freeland_davinci.services.item import ItemService
    from freeland_davinci.services.media import MediaService
    from freeland_davinci.services.timeline import TimelineService
    from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

    adapter = ResolveAdapter()
    try:
        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).provision(request_id=payload.get("request_id"), **arguments)
    finally:
        adapter.close()


def _fusion_motion_apply_batch(payload: dict[str, Any]) -> Any:
    from freeland_davinci.services.fusion import FusionService
    from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

    adapter = ResolveAdapter()
    try:
        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionMotionWorkflow(FusionService(adapter)).apply_batch(
            request_id=payload.get("request_id"),
            **arguments,
        )
    finally:
        adapter.close()


def _fusion_motion_provision_batch(payload: dict[str, Any]) -> Any:
    from freeland_davinci.services.fusion import FusionService
    from freeland_davinci.services.item import ItemService
    from freeland_davinci.services.media import MediaService
    from freeland_davinci.services.timeline import TimelineService
    from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

    adapter = ResolveAdapter()
    try:
        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).provision_batch(request_id=payload.get("request_id"), **arguments)
    finally:
        adapter.close()


def _fusion_motion_import_batch(payload: dict[str, Any]) -> Any:
    from freeland_davinci.services.fusion import FusionService
    from freeland_davinci.services.item import ItemService
    from freeland_davinci.services.media import MediaService
    from freeland_davinci.services.timeline import TimelineService
    from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

    adapter = ResolveAdapter()
    try:
        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).import_batch(request_id=payload.get("request_id"), **arguments)
    finally:
        adapter.close()


def _fusion_motion_inspect(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService
        from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionMotionWorkflow(FusionService(adapter)).inspect(**arguments)
    finally:
        adapter.close()


def _fusion_motion_acceptance(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService
        from freeland_davinci.services.item import ItemService
        from freeland_davinci.services.media import MediaService
        from freeland_davinci.services.timeline import TimelineService
        from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).acceptance(supervised=True, **payload)
    finally:
        adapter.close()


def _fusion_motion_acceptance_preflight(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService
        from freeland_davinci.services.item import ItemService
        from freeland_davinci.services.media import MediaService
        from freeland_davinci.services.timeline import TimelineService
        from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).acceptance_preflight(supervised=True, **payload)
    finally:
        adapter.close()


def _fusion_motion_gate0(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService
        from freeland_davinci.services.item import ItemService
        from freeland_davinci.services.media import MediaService
        from freeland_davinci.services.timeline import TimelineService
        from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).gate0(supervised=True, **payload)
    finally:
        adapter.close()


def _fusion_motion_gate0_preflight(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService
        from freeland_davinci.services.item import ItemService
        from freeland_davinci.services.media import MediaService
        from freeland_davinci.services.timeline import TimelineService
        from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

        return FusionMotionWorkflow(
            FusionService(adapter),
            MediaService(adapter),
            TimelineService(adapter),
            ItemService(adapter),
        ).gate0_preflight(supervised=True, **payload)
    finally:
        adapter.close()


def _fusion_capabilities(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService

        arguments = {key: value for key, value in payload.items() if key != "request_id"}
        return FusionService(adapter).capabilities(**arguments)
    finally:
        adapter.close()


def _fusion_probe_preflight(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService

        return FusionService(adapter).probe_preflight(**payload)
    finally:
        adapter.close()


def _fusion_probe_run(payload: dict[str, Any]) -> Any:
    adapter = ResolveAdapter()
    try:
        from freeland_davinci.services.fusion import FusionService

        return FusionService(adapter).probe_run(supervised=True, **payload)
    finally:
        adapter.close()


def _run_fusion_motion(action: str, payload: dict[str, Any]) -> Any:
    # Imports stay in the child and do not initialize Resolve in the parent.
    from freeland_davinci.services.fusion import FusionService
    from freeland_davinci.workflows.fusion_motion import FusionMotionWorkflow

    arguments = dict(payload)
    spec_path = arguments.pop("spec_path")
    adapter = ResolveAdapter()
    try:
        workflow = FusionMotionWorkflow(FusionService(adapter))
        if action == "check":
            method = workflow.check_connected
            arguments["supervised"] = True
        elif action == "render":
            method = workflow.render_connected
            arguments["supervised"] = True
        elif action == "plan":
            method = workflow.plan
        else:
            method = workflow.apply
            arguments["supervised"] = True
        return method(spec_path, **arguments)
    finally:
        adapter.close()


_PRODUCTION_HANDLERS: Mapping[str, OperationHandler] = MappingProxyType(
    {
        "fusion_motion.check": _fusion_motion_check,
        "fusion_motion.render": _fusion_motion_render,
        "fusion_motion.plan": _fusion_motion_plan,
        "fusion_motion.apply": _fusion_motion_apply,
        "fusion_motion.apply_batch": _fusion_motion_apply_batch,
        "fusion_motion.import_batch": _fusion_motion_import_batch,
        "fusion_motion.provision": _fusion_motion_provision,
        "fusion_motion.provision_batch": _fusion_motion_provision_batch,
        "fusion_motion.inspect": _fusion_motion_inspect,
        "fusion_motion.acceptance": _fusion_motion_acceptance,
        "fusion_motion.acceptance_preflight": _fusion_motion_acceptance_preflight,
        "fusion_motion.gate0": _fusion_motion_gate0,
        "fusion_motion.gate0_preflight": _fusion_motion_gate0_preflight,
        "fusion.capabilities": _fusion_capabilities,
        "fusion.probe.preflight": _fusion_probe_preflight,
        "fusion.probe.run": _fusion_probe_run,
    }
)


def _child_main(
    sender: Connection,
    operation: str,
    payload: dict[str, Any],
    test_handler: OperationHandler | None,
) -> None:
    """Top-level spawn-safe child entrypoint."""

    try:
        handler = test_handler if test_handler is not None else _PRODUCTION_HANDLERS.get(operation)
        if handler is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unsupported supervised operation: {operation}")
        result = handler(payload)
        envelope = {"status": "ok", "data": _json_value(result, "operation result")}
    except DavinciError as exc:
        envelope = {
            "status": "error",
            "error": {
                "kind": "davinci",
                "code": exc.code.value,
                "message": exc.message,
                "details": _safe_details(exc.details),
            },
        }
    except BaseException as exc:
        envelope = {
            "status": "error",
            "error": {
                "kind": "unknown",
                "code": ErrorCode.UNKNOWN_ERROR.value,
                "message": _safe_exception_message(exc),
                "details": {"exception_type": type(exc).__name__},
            },
        }

    try:
        sender.send(envelope)
    except BaseException:
        # The parent owns timeout/crash reporting if the result pipe is broken.
        pass
    finally:
        sender.close()


class ResolveSupervisor:
    """Execute one fixed Resolve operation in a disposable child process.

    The supervisor never retries.  ``request_id`` is mandatory and is injected
    into the workflow payload, ensuring an unknown-state timeout can be
    reconciled against deterministic Shadow Comp artifacts.

    ``_test_handler`` exists only for fake process tests.  Normal construction
    always dispatches through the immutable production registry.
    """

    operations = frozenset(_PRODUCTION_HANDLERS)

    def __init__(
        self,
        *,
        default_timeout: float = 60.0,
        termination_grace: float = 0.25,
        start_method: str = "spawn",
        _test_handler: OperationHandler | None = None,
    ):
        default_timeout = _positive_seconds(default_timeout, "default_timeout")
        termination_grace = _positive_seconds(termination_grace, "termination_grace")
        try:
            context = multiprocessing.get_context(start_method)
        except ValueError as exc:
            raise ValueError(f"Unsupported multiprocessing start method: {start_method}") from exc
        self._context = context
        self._default_timeout = default_timeout
        self._termination_grace = termination_grace
        self._test_handler = _test_handler
        self._quarantine_path = Path(tempfile.gettempdir()) / f"freeland-davinci-resolve-{os.getuid()}.quarantine.json"

    def execute(
        self,
        operation: str,
        payload: Mapping[str, Any],
        *,
        request_id: str,
        timeout: float | None = None,
    ) -> Any:
        operation = self._validate_operation(operation)
        request_id = self._validate_request_id(request_id)
        budget = self._default_timeout if timeout is None else timeout
        budget = _positive_seconds(budget, "timeout")
        normalized = self._normalize_payload(operation, payload, request_id)
        mutating = _operation_mutates(operation, normalized)
        self._assert_not_quarantined()

        receiver, sender = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=_child_main,
            args=(sender, operation, normalized, self._test_handler),
            name=f"resolve-{operation.replace('.', '-')}",
            daemon=False,
        )
        try:
            process.start()
        except BaseException:
            receiver.close()
            sender.close()
            raise
        sender.close()

        try:
            ready = wait((receiver, process.sentinel), timeout=budget)
            # A very short-lived child can make its sentinel ready before the
            # wait implementation reports the already-buffered pipe message.
            if receiver in ready or receiver.poll():
                try:
                    envelope = receiver.recv()
                except (EOFError, OSError):
                    envelope = None
                if envelope is not None:
                    process.join(self._termination_grace)
                    if process.is_alive():
                        self._stop_process(process)
                    return self._unwrap(envelope, operation, request_id, process.pid, mutating)

            if process.sentinel in ready or not process.is_alive():
                process.join(self._termination_grace)
                quarantine = self._mark_quarantine(operation, request_id)
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Resolve supervisor child exited without a result",
                    {
                        "operation": operation,
                        "request_id": request_id,
                        "unknown_state": mutating,
                        "exitcode": process.exitcode,
                        **quarantine,
                    },
                )

            stop = self._stop_process(process)
            quarantine = self._mark_quarantine(operation, request_id)
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Resolve operation exceeded its {budget} second process timeout",
                {
                    "operation": operation,
                    "request_id": request_id,
                    "unknown_state": mutating,
                    "timeout_seconds": budget,
                    **quarantine,
                    **stop,
                },
            )
        finally:
            receiver.close()
            if process.is_alive():
                self._stop_process(process)
            if not process.is_alive():
                process.close()

    def _normalize_payload(
        self,
        operation: str,
        payload: Mapping[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("payload must be a mapping")
        if any(not isinstance(key, str) for key in payload):
            raise ValueError("payload keys must be strings")
        unknown = sorted(set(payload) - _OPERATION_FIELDS[operation])
        if unknown:
            raise ValueError(f"Unsupported payload fields for {operation}: {', '.join(unknown)}")
        if operation in {
            "fusion_motion.provision_batch",
            "fusion_motion.apply_batch",
            "fusion_motion.import_batch",
            "fusion_motion.gate0",
            "fusion_motion.gate0_preflight",
        }:
            if (
                "manifest_path" not in payload
                or not isinstance(payload["manifest_path"], str)
                or not payload["manifest_path"].strip()
            ):
                raise ValueError("payload.manifest_path must be a non-empty string")
        elif operation not in {
            "fusion_motion.inspect",
            "fusion_motion.acceptance",
            "fusion_motion.acceptance_preflight",
            "fusion.capabilities",
            "fusion.probe.preflight",
            "fusion.probe.run",
        }:
            if "spec_path" not in payload or not isinstance(payload["spec_path"], str) or not payload["spec_path"].strip():
                raise ValueError("payload.spec_path must be a non-empty string")
        supplied_request = payload.get("request_id")
        if supplied_request is not None and supplied_request != request_id:
            raise ValueError("payload.request_id must match the supervisor request_id")
        values = dict(payload)
        values["request_id"] = request_id
        return _json_value(values, "payload")

    def _validate_operation(self, operation: str) -> str:
        if operation not in _PRODUCTION_HANDLERS:
            raise ValueError(f"Unsupported supervised operation: {operation}")
        return operation

    def _validate_request_id(self, request_id: str) -> str:
        if not isinstance(request_id, str) or _REQUEST_ID_RE.fullmatch(request_id) is None:
            raise ValueError("request_id must be 1-64 ASCII letters, digits, dot, underscore or hyphen")
        return request_id

    def _stop_process(self, process: Any) -> dict[str, bool]:
        terminated = False
        killed = False
        if process.is_alive():
            terminated = True
            try:
                process.terminate()
            except OSError:
                pass
            process.join(self._termination_grace)
        if process.is_alive():
            killed = True
            try:
                process.kill()
            except OSError:
                pass
            process.join(self._termination_grace)
        return {
            "terminated": terminated,
            "killed": killed,
            "alive_after_kill": process.is_alive(),
        }

    def _assert_not_quarantined(self) -> None:
        if self._test_handler is not None:
            return
        try:
            payload = json.loads(self._quarantine_path.read_text(encoding="utf-8"))
            until = float(payload.get("until_epoch", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return
        remaining = until - time.time()
        if remaining <= 0:
            try:
                self._quarantine_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Resolve connection is cooling down after an abnormal supervised operation",
            {
                "resolve_quarantined": True,
                "retry_after_seconds": round(remaining, 3),
                "previous_operation": payload.get("operation"),
                "previous_request_id": payload.get("request_id"),
                "unknown_state": False,
                "resolution": "Wait for the cooldown, then run a read-only dry-run before another write",
            },
        )

    def _mark_quarantine(self, operation: str, request_id: str) -> dict[str, Any]:
        if self._test_handler is not None:
            return {}
        cooldown = 10.0
        until = time.time() + cooldown
        payload = {
            "until_epoch": until,
            "operation": operation,
            "request_id": request_id,
        }
        temporary = self._quarantine_path.with_suffix(f".{os.getpid()}.tmp")
        try:
            temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
            temporary.replace(self._quarantine_path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return {"resolve_quarantined": True, "cooldown_seconds": cooldown, "quarantine_until_epoch": until}

    def _unwrap(
        self,
        envelope: Any,
        operation: str,
        request_id: str,
        child_pid: int | None,
        mutating: bool,
    ) -> Any:
        if not isinstance(envelope, dict) or envelope.get("status") not in {"ok", "error"}:
            raise DavinciError(
                ErrorCode.UNKNOWN_ERROR,
                "Resolve supervisor received an invalid child response",
                {
                    "operation": operation,
                    "request_id": request_id,
                    "child_pid": child_pid,
                    "unknown_state": mutating,
                },
            )
        if envelope["status"] == "ok":
            return envelope.get("data")
        raw_error = envelope.get("error")
        if not isinstance(raw_error, dict):
            raw_error = {}
        try:
            code = ErrorCode(raw_error.get("code"))
        except ValueError:
            code = ErrorCode.UNKNOWN_ERROR
        message = raw_error.get("message")
        if not isinstance(message, str) or not message:
            message = "Resolve supervisor child operation failed"
        details = raw_error.get("details")
        if not isinstance(details, dict):
            details = {}
        if raw_error.get("kind") == "unknown":
            details.setdefault("unknown_state", mutating)
        details = {**details, "operation": operation, "request_id": request_id, "child_pid": child_pid}
        raise DavinciError(code, message, details)


def _operation_mutates(operation: str, payload: Mapping[str, Any]) -> bool:
    if operation == "fusion.probe.run":
        return bool(payload.get("allow_mutation"))
    if operation == "fusion_motion.render":
        return bool(payload.get("allow_render"))
    if operation == "fusion_motion.acceptance":
        return bool(payload.get("allow_mutation"))
    if operation == "fusion_motion.gate0":
        return bool(payload.get("allow_mutation"))
    return operation in {
        "fusion_motion.apply",
        "fusion_motion.apply_batch",
        "fusion_motion.import_batch",
        "fusion_motion.provision",
        "fusion_motion.provision_batch",
    } and not bool(
        payload.get("dry_run")
    )


def _json_value(value: Any, label: str) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be finite JSON data") from exc


def _positive_seconds(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number greater than zero")
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number greater than zero") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{label} must be a finite number greater than zero")
    return seconds


def _safe_details(details: Any) -> dict[str, Any]:
    try:
        normalized = _json_value(details, "error details")
    except ValueError:
        return {"serialization_error": "Child error details were not JSON serializable"}
    return normalized if isinstance(normalized, dict) else {}


def _safe_exception_message(exc: BaseException) -> str:
    try:
        message = str(exc)
    except BaseException:
        message = "Child raised an exception with an unreadable message"
    return message or type(exc).__name__
