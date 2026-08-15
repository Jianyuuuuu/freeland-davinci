from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class DeliverService:
    """Primitive Deliver-page operations."""

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def quick_export_presets(self) -> dict:
        presets = self.adapter.current_project().GetQuickExportRenderPresets() or []
        return {"presets": list(presets), "count": len(presets)}

    def quick_export(
        self,
        preset_name: str,
        target_dir: str | None = None,
        custom_name: str | None = None,
        video_quality: str | int | None = None,
        enable_upload: bool | None = None,
        dry_run: bool = False,
    ) -> dict:
        preset_name = self._validate_text(preset_name, "preset_name")
        params = self._quick_export_params(target_dir, custom_name, video_quality, enable_upload)
        presets = self.adapter.current_project().GetQuickExportRenderPresets() or []
        exists = preset_name in presets

        if dry_run:
            return {
                "preset": preset_name,
                "exists": exists,
                "params": params,
                "would_render": exists,
                "dry_run": True,
            }
        if not exists:
            raise DavinciError(ErrorCode.RENDER_PRESET_NOT_FOUND, f"Quick Export preset not found: {preset_name}")

        status = self.adapter.current_project().RenderWithQuickExport(preset_name, params)
        if isinstance(status, str):
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Quick Export render failed", {"error": status})
        if not status:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Quick Export render did not start: {preset_name}")
        return {"preset": preset_name, "params": params, "status": status, "rendered": True, "dry_run": False}

    def burn_in_load(self, preset_name: str, dry_run: bool = False) -> dict:
        preset_name = self._validate_text(preset_name, "preset_name")
        if dry_run:
            return {"preset": preset_name, "would_load": True, "dry_run": True}
        if not self.adapter.current_project().LoadBurnInPreset(preset_name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to load burn-in preset: {preset_name}")
        return {"preset": preset_name, "loaded": True, "dry_run": False}

    def burn_in_import(self, preset_path: str, dry_run: bool = False) -> dict:
        source = self._validate_existing_file(preset_path, "preset_path")
        if dry_run:
            return {"path": str(source), "would_import": True, "dry_run": True}
        if not self.adapter.resolve.ImportBurnInPreset(str(source)):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to import burn-in preset: {source}")
        return {"path": str(source), "imported": True, "dry_run": False}

    def burn_in_export(
        self,
        preset_name: str,
        export_path: str,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        preset_name = self._validate_text(preset_name, "preset_name")
        output = self._validate_output_path(export_path, overwrite=overwrite)
        if dry_run:
            return {
                "preset": preset_name,
                "path": str(output),
                "overwrite": overwrite,
                "would_export": True,
                "dry_run": True,
            }
        if not self.adapter.resolve.ExportBurnInPreset(preset_name, str(output)):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export burn-in preset: {preset_name}")
        return {"preset": preset_name, "path": str(output), "exported": True, "dry_run": False}

    def render_presets(self) -> dict:
        project = self.adapter.current_project()
        presets = self._call_optional(project, "GetRenderPresets", "GetRenderPresetList") or {}
        return {"presets": presets, "count": self._count_collection(presets)}

    def render_jobs(self) -> dict:
        project = self.adapter.current_project()
        jobs = self._call_optional(project, "GetRenderJobs", "GetRenderJobList") or {}
        return {"jobs": jobs, "count": self._count_collection(jobs)}

    def _quick_export_params(
        self,
        target_dir: str | None,
        custom_name: str | None,
        video_quality: str | int | None,
        enable_upload: bool | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if target_dir is not None:
            params["TargetDir"] = str(self._validate_existing_dir(target_dir, "target_dir"))
        if custom_name is not None:
            params["CustomName"] = self._validate_text(custom_name, "custom_name")
        if video_quality is not None:
            params["VideoQuality"] = self._parse_video_quality(video_quality)
        if enable_upload is not None:
            params["EnableUpload"] = bool(enable_upload)
        return params

    def _parse_video_quality(self, value: str | int) -> str | int:
        if isinstance(value, int):
            return value
        text = self._validate_text(value, "video_quality")
        if text.lstrip("-").isdigit():
            return int(text)
        return text

    def _validate_output_path(self, file_path: str, overwrite: bool) -> Path:
        value = self._validate_text(file_path, "export_path")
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

    def _validate_existing_file(self, file_path: str, field: str) -> Path:
        value = self._validate_text(file_path, field)
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} does not exist or is not a file: {path}")
        return path

    def _validate_existing_dir(self, dir_path: str, field: str) -> Path:
        value = self._validate_text(dir_path, field)
        path = Path(value).expanduser().resolve()
        if not path.is_dir():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} does not exist or is not a directory: {path}")
        return path

    def _validate_text(self, value: str, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _call_optional(self, obj: Any, preferred: str, fallback: str) -> Any:
        method = getattr(obj, preferred, None)
        if method is not None:
            return method()
        method = getattr(obj, fallback, None)
        if method is not None:
            return method()
        return None

    def _count_collection(self, value: Any) -> int:
        try:
            return len(value)
        except TypeError:
            return 0
