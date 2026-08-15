import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows uses Resolve's own single-client behavior
    fcntl = None

from .errors import DavinciError, ErrorCode
from .paths import ResolvePaths, default_resolve_paths


class ResolveAdapter:
    """Single connection boundary for the DaVinci Resolve scripting API."""

    CONNECTION_LOCK_PATH = Path("/tmp/freeland-davinci-resolve-api.lock")

    def __init__(self, resolve: Any | None = None, paths: ResolvePaths | None = None):
        self.paths = paths or default_resolve_paths()
        self._resolve = resolve
        self._connection_lock_file = None
        self._closed = False

    @property
    def resolve(self) -> Any:
        if self._closed:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Resolve adapter is closed")
        if self._resolve is None:
            self._resolve = self._connect()
        return self._resolve

    def _connect(self) -> Any:
        self._acquire_connection_lock()
        try:
            for key, value in self.paths.as_environment().items():
                os.environ[key] = value

            modules_path = str(self.paths.modules_path)
            if modules_path not in sys.path:
                sys.path.insert(0, modules_path)

            try:
                import DaVinciResolveScript as dvr_script
            except ImportError as exc:
                raise DavinciError(
                    ErrorCode.RESOLVE_NOT_INSTALLED,
                    "DaVinciResolveScript could not be imported",
                    {
                        "api_path": str(self.paths.api_path),
                        "modules_path": str(self.paths.modules_path),
                        "hint": "Check Resolve scripting paths and PYTHONPATH.",
                    },
                ) from exc

            resolve = dvr_script.scriptapp("Resolve")
            if resolve is None:
                process = self._resolve_process_diagnostics()
                possible_causes = (
                    [
                        "Resolve is still starting or is blocked by a modal dialog",
                        "external scripting access is disabled or its preference change has not taken effect",
                        "the Resolve scripting bridge is unresponsive",
                    ]
                    if process["process_state"] == "running"
                    else [
                        "Resolve is not running",
                        "Resolve is still starting or is blocked by a modal dialog",
                        "external scripting access is disabled or its preference change has not taken effect",
                        "the Resolve scripting bridge is unresponsive",
                    ]
                )
                raise DavinciError(
                    ErrorCode.RESOLVE_NOT_RUNNING,
                    "DaVinci Resolve scripting bridge is unavailable",
                    {
                        **process,
                        "bridge_state": "unavailable",
                        "official_requirement": (
                            "Resolve Preferences > System > General > External scripting using "
                            "must allow command-line access (Local or Network)"
                        ),
                        "possible_causes": possible_causes,
                        "hint": (
                            "Wait for Resolve and a project to finish opening; verify External scripting using, "
                            "then restart Resolve if that preference was changed."
                        ),
                    },
                )
            return resolve
        except BaseException:
            # The lock belongs to a usable connection, not a failed attempt.
            # BaseException is deliberate so interrupts cannot strand the lock.
            self._release_connection_lock()
            raise

    @staticmethod
    def _resolve_process_diagnostics() -> dict[str, Any]:
        """Best-effort read-only process check; never substitutes for scriptapp()."""

        executable = shutil.which("pgrep")
        if executable is None:
            return {
                "process_state": "unknown",
                "process_check_performed": False,
                "process_check_tool": None,
                "process_ids": [],
                "process_check_error": "pgrep is unavailable",
            }
        try:
            completed = subprocess.run(
                [executable, "-x", "Resolve"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {
                "process_state": "unknown",
                "process_check_performed": False,
                "process_check_tool": executable,
                "process_ids": [],
                "process_check_error": f"{type(exc).__name__}: {exc}",
            }
        pids = [
            int(value)
            for value in completed.stdout.splitlines()
            if value.strip().isdigit()
        ]
        if completed.returncode == 0 and pids:
            state = "running"
            error = None
        elif completed.returncode == 1:
            state = "not_running"
            error = None
        else:
            state = "unknown"
            error = completed.stderr.strip() or f"pgrep exited {completed.returncode}"
        return {
            "process_state": state,
            "process_check_performed": state != "unknown",
            "process_check_tool": executable,
            "process_ids": pids,
            "process_check_error": error,
        }

    def _acquire_connection_lock(self) -> None:
        if fcntl is None or self._connection_lock_file is not None:
            return
        lock_file = self.CONNECTION_LOCK_PATH.open("a+", encoding="utf-8")
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            lock_file.close()
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Another davinci CLI process already owns the Resolve scripting connection",
                {
                    "lock_path": str(self.CONNECTION_LOCK_PATH),
                    "hint": "Wait for the active command to finish; do not start parallel Fusion commands.",
                },
            ) from exc
        try:
            lock_file.seek(0)
            lock_file.truncate()
            lock_file.write(str(os.getpid()))
            lock_file.flush()
            self._connection_lock_file = lock_file
        except BaseException:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                lock_file.close()
            raise

    def _release_connection_lock(self) -> None:
        lock_file = self._connection_lock_file
        if lock_file is None:
            return
        self._connection_lock_file = None
        try:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            lock_file.close()

    def close(self) -> None:
        """Close this adapter and release its process-wide connection lock."""

        if self._closed:
            return
        self._closed = True
        try:
            self._release_connection_lock()
        finally:
            # Resolve does not expose a connection close call.  Dropping the
            # proxy is the only explicit way to release this adapter's handle.
            self._resolve = None

    def __enter__(self) -> "ResolveAdapter":
        if self._closed:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Resolve adapter is closed")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def is_connected(self) -> bool:
        try:
            return self.resolve is not None
        except DavinciError:
            return False

    def connection_diagnostics(self) -> dict[str, Any]:
        """Return a read-only process diagnostic without opening the scripting bridge."""
        return self._resolve_process_diagnostics()

    def product(self) -> dict:
        resolve = self.resolve
        return {
            "name": resolve.GetProductName(),
            "version": resolve.GetVersionString(),
            "version_fields": resolve.GetVersion(),
        }

    def current_page(self) -> str | None:
        return self.resolve.GetCurrentPage()

    def open_page(self, page: str) -> bool:
        valid_pages = {"media", "cut", "edit", "fusion", "color", "fairlight", "deliver"}
        page = page.lower()
        if page not in valid_pages:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Invalid page: {page}",
                {"valid_pages": sorted(valid_pages)},
            )
        return bool(self.resolve.OpenPage(page))

    def project_manager(self) -> Any:
        manager = self.resolve.GetProjectManager()
        if manager is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Could not get project manager")
        return manager

    def current_project(self) -> Any:
        project = self.project_manager().GetCurrentProject()
        if project is None:
            raise DavinciError(ErrorCode.PROJECT_NOT_OPEN, "No current Resolve project is open")
        return project

    def media_pool(self) -> Any:
        media_pool = self.current_project().GetMediaPool()
        if media_pool is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Could not get media pool")
        return media_pool

    def media_storage(self) -> Any:
        media_storage = self.resolve.GetMediaStorage()
        if media_storage is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Could not get media storage")
        return media_storage

    def current_timeline(self) -> Any:
        timeline = self.current_project().GetCurrentTimeline()
        if timeline is None:
            raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, "No current Resolve timeline is open")
        return timeline
