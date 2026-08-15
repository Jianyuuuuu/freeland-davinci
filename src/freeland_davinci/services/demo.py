"""Safe first-run demo project workflow."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.project import ProjectService
from freeland_davinci.services.timeline import TimelineService


DEMO_PREFIX = "freeland-davinci-demo-"
DEMO_TIMELINE = "Agent Demo Timeline"


class DemoService:
    """Create only isolated demo projects and make their cleanup explicit."""

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter
        self.projects = ProjectService(adapter)
        self.timelines = TimelineService(adapter)

    def plan(self, name: str | None = None, fps: str = "25") -> dict[str, Any]:
        project_name = self._demo_name(name)
        fps = self.timelines._validate_fps(fps)
        manager = self.adapter.project_manager()
        exists = project_name in self.projects._project_list(manager)
        return self._plan(project_name, fps, exists)

    def start(self, name: str | None = None, fps: str = "25", dry_run: bool = False) -> dict[str, Any]:
        project_name = self._demo_name(name)
        fps = self.timelines._validate_fps(fps)
        manager = self.adapter.project_manager()
        exists = project_name in self.projects._project_list(manager)
        plan = self._plan(project_name, fps, exists)
        if dry_run:
            return {**plan, "dry_run": True}
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Demo project already exists: {project_name}")

        previous_project = manager.GetCurrentProject()
        previous_name = previous_project.GetName() if previous_project else None
        created = False
        try:
            self.projects.create(project_name)
            created = True
            timeline = self.timelines.create(DEMO_TIMELINE, fps=fps)
            self.projects.save()
            return {
                **plan,
                "created": True,
                "timeline": timeline["timeline"],
                "restored_previous_project": self._restore_previous_project(manager, previous_name),
                "dry_run": False,
            }
        except Exception:
            if previous_name:
                self._restore_previous_project(manager, previous_name)
            if created:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Demo project creation did not complete. The isolated project may remain and can be removed with its exact cleanup command.",
                    {"project": project_name, "cleanup_command": self._cleanup_command(project_name)},
                )
            raise

    def cleanup(self, project_name: str, confirm: str, dry_run: bool = False) -> dict[str, Any]:
        self._validate_demo_name(project_name)
        if confirm != project_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Cleanup requires --confirm with the exact demo project name.",
                {"project": project_name, "required_confirm": project_name},
            )
        manager = self.adapter.project_manager()
        exists = project_name in self.projects._project_list(manager)
        current = manager.GetCurrentProject()
        current_name = current.GetName() if current else None
        if dry_run:
            return {"project": project_name, "exists": exists, "would_delete": exists, "dry_run": True}
        if not exists:
            raise DavinciError(ErrorCode.PROJECT_NOT_FOUND, f"Demo project not found: {project_name}")
        if current_name == project_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Open a different project before deleting this demo project.",
                {"project": project_name},
            )
        deleted = getattr(manager, "DeleteProject", None)
        if deleted is None or not deleted(project_name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete demo project: {project_name}")
        return {"project": project_name, "deleted": True, "dry_run": False}

    def _plan(self, project_name: str, fps: str, exists: bool) -> dict[str, Any]:
        return {
            "operation_id": str(uuid4()),
            "project": project_name,
            "timeline": DEMO_TIMELINE,
            "fps": fps,
            "exists": exists,
            "would_create": not exists,
            "safety": {
                "isolated_project": True,
                "does_not_import_media": True,
                "does_not_modify_the_previous_project": True,
                "cleanup_command": self._cleanup_command(project_name),
            },
        }

    def _demo_name(self, requested_name: str | None) -> str:
        if requested_name is None:
            return f"{DEMO_PREFIX}{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid4().hex[:8]}"
        requested_name = requested_name.strip()
        if not requested_name.startswith(DEMO_PREFIX):
            requested_name = f"{DEMO_PREFIX}{requested_name}"
        self._validate_demo_name(requested_name)
        return requested_name

    @staticmethod
    def _validate_demo_name(project_name: str) -> None:
        if not project_name.startswith(DEMO_PREFIX) or len(project_name) <= len(DEMO_PREFIX):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Only explicitly prefixed demo projects can be cleaned up.")

    @staticmethod
    def _restore_previous_project(manager: Any, name: str | None) -> bool:
        return bool(name and manager.LoadProject(name))

    @staticmethod
    def _cleanup_command(project_name: str) -> str:
        return f"davinci demo cleanup {project_name} --confirm {project_name} --dry-run"
