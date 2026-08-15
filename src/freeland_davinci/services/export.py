from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class ExportService:
    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def project(
        self,
        file_path: str,
        project_name: str | None = None,
        with_stills_and_luts: bool = True,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        project = self.adapter.current_project()
        project_name = self._validate_text(project_name, "project_name") if project_name else project.GetName()

        if dry_run:
            return {
                "project": project_name,
                "path": str(output),
                "with_stills_and_luts": with_stills_and_luts,
                "overwrite": overwrite,
                "would_export": True,
                "dry_run": True,
            }

        if not self.adapter.project_manager().ExportProject(project_name, str(output), with_stills_and_luts):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export project: {project_name}")
        return {
            "project": project_name,
            "path": str(output),
            "with_stills_and_luts": with_stills_and_luts,
            "exported": True,
            "dry_run": False,
        }

    def timeline(
        self,
        file_path: str,
        export_type: str | int,
        export_subtype: str | int | None = None,
        timeline_name: str | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        timeline = self._resolve_timeline(timeline_name)
        export_type_value = self._resolve_constant(export_type, "export_type")
        export_subtype_value = self._resolve_constant(export_subtype or "EXPORT_NONE", "export_subtype")

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "path": str(output),
                "export_type": export_type,
                "export_type_value": export_type_value,
                "export_subtype": export_subtype or "EXPORT_NONE",
                "export_subtype_value": export_subtype_value,
                "overwrite": overwrite,
                "would_export": True,
                "dry_run": True,
            }

        if not timeline.Export(str(output), export_type_value, export_subtype_value):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export timeline: {timeline.GetName()}")
        return {
            "timeline": self._timeline_summary(timeline),
            "path": str(output),
            "export_type_value": export_type_value,
            "export_subtype_value": export_subtype_value,
            "exported": True,
            "dry_run": False,
        }

    def still(self, file_path: str, overwrite: bool = False, dry_run: bool = False) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        project = self.adapter.current_project()
        if dry_run:
            return {"project": project.GetName(), "path": str(output), "overwrite": overwrite, "would_export": True, "dry_run": True}
        if not project.ExportCurrentFrameAsStill(str(output)):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export current frame still: {output}")
        return {"project": project.GetName(), "path": str(output), "exported": True, "dry_run": False}

    def _validate_output_path(self, file_path: str, overwrite: bool) -> Path:
        value = self._validate_text(file_path, "file_path")
        output = Path(value).expanduser().resolve()
        if not output.parent.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Output directory does not exist: {output.parent}")
        if output.exists() and not overwrite:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Output file already exists: {output}",
                {"hint": "Pass --overwrite to allow replacing it."},
            )
        return output

    def _resolve_timeline(self, timeline_name: str | None = None) -> Any:
        if timeline_name:
            project = self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_text(timeline_name, "timeline_name"))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        for index in range(1, int(project.GetTimelineCount()) + 1):
            timeline = project.GetTimelineByIndex(index)
            if timeline is not None and timeline.GetName() == name:
                return timeline
        return None

    def _timeline_summary(self, timeline: Any) -> dict:
        return {
            "name": timeline.GetName(),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }

    def _resolve_constant(self, value: str | int, field: str) -> int:
        if isinstance(value, int):
            return value
        text = self._validate_text(str(value), field)
        if text.lstrip("-").isdigit():
            return int(text)
        constant = getattr(self.adapter.resolve, text, None)
        if constant is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unknown Resolve export constant: {text}")
        return int(constant)

    def _validate_text(self, value: str, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)
