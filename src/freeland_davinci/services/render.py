from __future__ import annotations

from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class RenderService:
    RENDER_MODES = {
        "individual": 0,
        "individual_clips": 0,
        "single": 1,
        "single_clip": 1,
    }

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def preset_list(self) -> dict:
        presets = self.adapter.current_project().GetRenderPresetList() or []
        return {"presets": presets, "count": len(presets)}

    def preset_load(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        exists = name in (self.adapter.current_project().GetRenderPresetList() or [])
        if dry_run:
            return {"preset": name, "exists": exists, "would_load": exists, "dry_run": True}
        if not exists:
            raise DavinciError(ErrorCode.RENDER_PRESET_NOT_FOUND, f"Render preset not found: {name}")
        if not self.adapter.current_project().LoadRenderPreset(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to load render preset: {name}")
        return {"preset": name, "loaded": True, "dry_run": False}

    def preset_save(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        exists = name in (self.adapter.current_project().GetRenderPresetList() or [])
        if dry_run:
            return {"preset": name, "exists": exists, "would_save": not exists, "dry_run": True}
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Render preset already exists: {name}")
        if not self.adapter.current_project().SaveAsNewRenderPreset(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to save render preset: {name}")
        return {"preset": name, "saved": True, "dry_run": False}

    def preset_delete(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        exists = name in (self.adapter.current_project().GetRenderPresetList() or [])
        if dry_run:
            return {"preset": name, "exists": exists, "would_delete": exists, "dry_run": True}
        if not exists:
            raise DavinciError(ErrorCode.RENDER_PRESET_NOT_FOUND, f"Render preset not found: {name}")
        if not self.adapter.current_project().DeleteRenderPreset(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete render preset: {name}")
        return {"preset": name, "deleted": True, "dry_run": False}

    def format_list(self) -> dict:
        formats = self.adapter.current_project().GetRenderFormats() or {}
        return {"formats": formats, "count": len(formats)}

    def codec_list(self, render_format: str) -> dict:
        render_format = self._validate_text(render_format, "format")
        codecs = self.adapter.current_project().GetRenderCodecs(render_format) or {}
        return {"format": render_format, "codecs": codecs, "count": len(codecs)}

    def resolution_list(self, render_format: str | None = None, codec: str | None = None) -> dict:
        project = self.adapter.current_project()
        if render_format and codec:
            resolutions = project.GetRenderResolutions(render_format, codec) or []
            return {"format": render_format, "codec": codec, "resolutions": resolutions, "count": len(resolutions)}
        if not render_format and not codec:
            resolutions = project.GetRenderResolutions() or []
            return {"format": None, "codec": None, "resolutions": resolutions, "count": len(resolutions)}
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "format and codec must be provided together")

    def format_current(self) -> dict:
        current = self.adapter.current_project().GetCurrentRenderFormatAndCodec() or {}
        return {"current": current}

    def format_set(self, render_format: str, codec: str, dry_run: bool = False) -> dict:
        render_format = self._validate_text(render_format, "format")
        codec = self._validate_text(codec, "codec")
        current = self.adapter.current_project().GetCurrentRenderFormatAndCodec() or {}
        if dry_run:
            return {
                "format": render_format,
                "codec": codec,
                "current": current,
                "would_set": True,
                "dry_run": True,
            }
        if not self.adapter.current_project().SetCurrentRenderFormatAndCodec(render_format, codec):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to set render format and codec: {render_format}/{codec}",
            )
        return {"format": render_format, "codec": codec, "set": True, "dry_run": False}

    def mode_current(self) -> dict:
        mode = self.adapter.current_project().GetCurrentRenderMode()
        return {"mode": mode, "name": self._mode_name(mode)}

    def mode_set(self, mode: str | int, dry_run: bool = False) -> dict:
        mode_value = self._parse_mode(mode)
        current = self.adapter.current_project().GetCurrentRenderMode()
        if dry_run:
            return {
                "mode": mode_value,
                "name": self._mode_name(mode_value),
                "current": current,
                "would_set": True,
                "dry_run": True,
            }
        if not self.adapter.current_project().SetCurrentRenderMode(mode_value):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set render mode: {mode}")
        return {"mode": mode_value, "name": self._mode_name(mode_value), "set": True, "dry_run": False}

    def settings_set(self, settings: dict[str, Any], dry_run: bool = False) -> dict:
        settings = self._validate_settings(settings)
        if dry_run:
            return {"settings": settings, "would_set": True, "dry_run": True}
        if not self.adapter.current_project().SetRenderSettings(settings):
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to set render settings", {"settings": settings})
        return {"settings": settings, "set": True, "dry_run": False}

    def job_list(self) -> dict:
        jobs = self.adapter.current_project().GetRenderJobList() or []
        return {"jobs": jobs, "count": len(jobs)}

    def job_add(self, dry_run: bool = False) -> dict:
        if dry_run:
            return {"would_add": True, "dry_run": True}
        job_id = self.adapter.current_project().AddRenderJob()
        if not job_id:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to add render job")
        return {"job_id": job_id, "added": True, "dry_run": False}

    def job_status(self, job_id: str) -> dict:
        job_id = self._validate_text(job_id, "job_id")
        status = self.adapter.current_project().GetRenderJobStatus(job_id)
        if not status:
            raise DavinciError(ErrorCode.RENDER_JOB_NOT_FOUND, f"Render job not found: {job_id}")
        return {"job_id": job_id, "status": status}

    def job_delete(self, job_id: str, dry_run: bool = False) -> dict:
        job_id = self._validate_text(job_id, "job_id")
        self._require_job(job_id)
        if dry_run:
            return {"job_id": job_id, "would_delete": True, "dry_run": True}
        if not self.adapter.current_project().DeleteRenderJob(job_id):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete render job: {job_id}")
        return {"job_id": job_id, "deleted": True, "dry_run": False}

    def job_clear(self, dry_run: bool = False) -> dict:
        jobs = self.adapter.current_project().GetRenderJobList() or []
        if dry_run:
            return {"job_count": len(jobs), "would_clear": True, "dry_run": True}
        if not self.adapter.current_project().DeleteAllRenderJobs():
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to clear render jobs")
        return {"job_count": len(jobs), "cleared": True, "dry_run": False}

    def start(self, job_ids: list[str] | None = None, interactive: bool = False, dry_run: bool = False) -> dict:
        job_ids = [self._validate_text(job_id, "job_id") for job_id in (job_ids or [])]
        if dry_run:
            return {"job_ids": job_ids, "interactive": interactive, "would_start": True, "dry_run": True}
        project = self.adapter.current_project()
        if job_ids:
            started = project.StartRendering(job_ids, interactive)
        else:
            started = project.StartRendering(interactive)
        if not started:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to start rendering", {"job_ids": job_ids})
        return {"job_ids": job_ids, "interactive": interactive, "started": True, "dry_run": False}

    def stop(self, dry_run: bool = False) -> dict:
        if dry_run:
            return {"would_stop": True, "dry_run": True}
        self.adapter.current_project().StopRendering()
        return {"stopped": True, "dry_run": False}

    def status(self) -> dict:
        project = self.adapter.current_project()
        jobs = project.GetRenderJobList() or []
        return {"rendering": bool(project.IsRenderingInProgress()), "job_count": len(jobs)}

    def _validate_text(self, value: str, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _validate_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        if not settings:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one render setting is required")
        validated = {}
        for key, value in settings.items():
            validated[self._validate_text(key, "setting key")] = value
        return validated

    def _parse_mode(self, mode: str | int) -> int:
        if isinstance(mode, int):
            value = mode
        else:
            text = self._validate_text(mode, "mode").lower().replace("-", "_")
            if text.isdigit():
                value = int(text)
            elif text in self.RENDER_MODES:
                value = self.RENDER_MODES[text]
            else:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Invalid render mode: {mode}",
                    {"valid_modes": ["individual", "single", 0, 1]},
                )
        if value not in (0, 1):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Invalid render mode: {mode}",
                {"valid_modes": ["individual", "single", 0, 1]},
            )
        return value

    def _mode_name(self, mode: int) -> str:
        return "single" if mode == 1 else "individual"

    def _require_job(self, job_id: str) -> dict:
        for job in self.adapter.current_project().GetRenderJobList() or []:
            if job.get("JobId") == job_id:
                return job
        raise DavinciError(ErrorCode.RENDER_JOB_NOT_FOUND, f"Render job not found: {job_id}")
