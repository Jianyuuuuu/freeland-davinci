from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Mapping, Sequence

from freeland_davinci.motion_snapshot import plan_hero_frames
from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.fusion import ShadowMotionTarget


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FRAME_METRIC_CHECKS = ("bbox", "safe_area", "ocr", "contrast")
VISUAL_REVIEW_DIMENSIONS = (
    "brief_fidelity",
    "information_hierarchy",
    "composition",
    "color",
    "typography",
    "motion_semantics",
    "rhythm",
    "transition_meaning",
    "system_consistency",
    "technical_reliability",
)


def build_frame_metrics_contract(
    file_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build pixel-analysis placeholders without claiming that capture proves readability."""

    artifact = {
        "status": "captured" if file_info is not None else "planned",
        "sha256": file_info.get("sha256") if file_info is not None else None,
        "width": file_info.get("width") if file_info is not None else None,
        "height": file_info.get("height") if file_info is not None else None,
    }
    return {
        "contract_version": 1,
        "artifact": artifact,
        "checks": {
            check: {
                "status": "not_run",
                "reason": "not_evaluated_by_hero_frame_renderer",
            }
            for check in FRAME_METRIC_CHECKS
        },
        "pixel_readability_review": {
            "status": "not_run",
            "reason": "requires_separate_pixel_or_human_review",
        },
        "overall_status": "not_run",
    }


def calculate_visual_review_total(scores: Mapping[str, Any]) -> int:
    """Calculate the exact 10-dimension, 0-2 visual-review score."""

    missing = sorted(set(VISUAL_REVIEW_DIMENSIONS) - set(scores))
    unknown = sorted(set(scores) - set(VISUAL_REVIEW_DIMENSIONS))
    if missing or unknown:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Visual review scores must contain exactly the ten contract dimensions",
            {"missing": missing, "unknown": unknown},
        )
    normalized: list[int] = []
    for dimension in VISUAL_REVIEW_DIMENSIONS:
        value = scores[dimension]
        if isinstance(value, bool) or not isinstance(value, int) or value not in {0, 1, 2}:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Visual review dimension scores must be integers from 0 to 2",
                {"dimension": dimension, "value": value},
            )
        normalized.append(value)
    return sum(normalized)


def calculate_technical_critical_gate(
    checks: Mapping[str, Any],
    *,
    required_checks: Sequence[str],
) -> dict[str, Any]:
    """Calculate a blocking gate without treating missing checks as successful."""

    required = [str(check).strip() for check in required_checks]
    if not required or any(not check for check in required) or len(required) != len(set(required)):
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Technical critical gate requires unique, non-empty check names",
        )
    failed: list[str] = []
    pending: list[str] = []
    for check in required:
        raw = checks.get(check)
        status = raw.get("status") if isinstance(raw, Mapping) else raw
        if status == "failed":
            failed.append(check)
        elif status != "pass":
            pending.append(check)
    status = "failed" if failed else "not_run" if pending else "pass"
    return {
        "status": status,
        "blocking": True,
        "required_checks": required,
        "failed_checks": failed,
        "pending_checks": pending,
        "artifact_hashes": [],
    }


def inspect_png_average_rgb(path: str | Path) -> dict[str, Any]:
    """Decode one PNG to a 1x1 RGB sample through the installed ffmpeg binary."""

    image = Path(path).expanduser().resolve()
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise DavinciError(
            ErrorCode.UNSUPPORTED_OPERATION,
            "ffmpeg is required for Hero Frame pixel evidence",
            {"path": str(image)},
        )
    try:
        completed = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(image),
                "-vf",
                "scale=1:1:flags=area",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            capture_output=True,
            check=False,
            timeout=15,
        )
    except subprocess.TimeoutExpired as exc:
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Hero Frame pixel decoder timed out",
            {"path": str(image)},
        ) from exc
    if completed.returncode != 0 or len(completed.stdout) != 3:
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Hero Frame pixel decoder did not return one RGB sample",
            {
                "path": str(image),
                "returncode": completed.returncode,
                "stdout_bytes": len(completed.stdout),
                "stderr": completed.stderr.decode("utf-8", errors="replace")[-1000:],
            },
        )
    red, green, blue = completed.stdout
    return {
        "rgb8": [red, green, blue],
        "rgb_normalized": [round(red / 255, 6), round(green / 255, 6), round(blue / 255, 6)],
        "decoder": "ffmpeg-scale-1x1-area-rgb24",
    }


class HeroFrameRenderer:
    """Export deterministic current-frame stills and restore Resolve UI state."""

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def render(
        self,
        plan: Mapping[str, Any],
        resolved: ShadowMotionTarget,
        *,
        project_name: str,
        output_dir: str,
        request_id: str,
        allow_render: bool,
        supervised: bool,
        settle_seconds: float = 0.25,
        active_comp_name: str | None = None,
    ) -> dict[str, Any]:
        project = self.adapter.current_project()
        actual_project = self._call(project, "GetName")
        if actual_project != project_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "The open Resolve project does not match the explicit render project",
                {"expected": project_name, "actual": actual_project},
            )
        directory = self._output_directory(output_dir)
        snapshot_plan = plan_hero_frames(plan)
        outputs = self._output_plan(snapshot_plan, directory, request_id)
        self.bind_timeline_frames(outputs, resolved)
        result = {
            "status": "ready",
            "request_id": request_id,
            "supervised": supervised,
            "mutation_performed": False,
            "rendered": False,
            "project_name": project_name,
            "timeline": resolved.environment["timeline"],
            "item": resolved.environment["item"],
            "comp": resolved.environment["comp"],
            "snapshot_plan": snapshot_plan,
            "outputs": outputs,
            "backend": "project.ExportCurrentFrameAsStill",
            "api_evidence": "Resolve Scripting README:198",
            "active_comp": {
                "requested": active_comp_name,
                "loaded": False,
                "api_evidence": (
                    "Resolve Scripting README:493" if active_comp_name is not None else None
                ),
            },
        }
        if not allow_render:
            return result
        if not supervised:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Hero Frame pixel export must run inside ResolveSupervisor",
                {"request_id": request_id},
            )

        timeline = resolved.timeline
        item = resolved.item
        previous_timeline = self._call(project, "GetCurrentTimeline")
        previous_timecode = self._call(previous_timeline, "GetCurrentTimecode")
        target_timecode = self._call(timeline, "GetCurrentTimecode")
        temporary_paths = [Path(entry["temporary_path"]) for entry in outputs]
        promoted_paths: list[Path] = []
        restored = False
        try:
            if self._call(project, "SetCurrentTimeline", timeline) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to select the Hero Frame timeline")
            if active_comp_name is not None:
                loaded_comp = self._call(item, "LoadFusionCompByName", active_comp_name)
                if loaded_comp is None or loaded_comp is False:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Failed to load the requested active Fusion Comp before Hero Frame export",
                        {"active_comp_name": active_comp_name},
                    )
                result["active_comp"]["loaded"] = True
            for entry, temporary in zip(outputs, temporary_paths):
                timecode = self._timeline_timecode(
                    timeline,
                    int(entry["timeline_frame"]),
                )
                if self._call(timeline, "SetCurrentTimecode", timecode) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Failed to seek to a Hero Frame",
                        {"timecode": timecode, "timeline_frame": entry["timeline_frame"]},
                    )
                current_item = self._call(timeline, "GetCurrentVideoItem")
                if self._item_id(current_item) != self._item_id(item):
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Hero Frame seek resolved to a different timeline item",
                        {
                            "expected_item": self._item_id(item),
                            "actual_item": self._item_id(current_item),
                            "timecode": timecode,
                        },
                    )
                if self._call(project, "ExportCurrentFrameAsStill", str(temporary)) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Resolve failed to export a Hero Frame PNG",
                        {"path": str(temporary), "timecode": timecode},
                    )
                self._wait_for_file(temporary, settle_seconds=settle_seconds)
                entry["timecode"] = timecode
                entry["file"] = self._inspect_png(temporary)
            self._restore(project, timeline, target_timecode, previous_timeline, previous_timecode)
            restored = True
            for entry, temporary in zip(outputs, temporary_paths):
                final = Path(entry["path"])
                os.link(temporary, final)
                promoted_paths.append(final)
                entry["file"] = self._inspect_png(final)
                entry["frame_metrics"] = build_frame_metrics_contract(entry["file"])
                entry["evidence"] = {
                    **entry["evidence"],
                    "status": "captured",
                    "artifact_sha256": entry["file"]["sha256"],
                }
                temporary.unlink()
                entry.pop("temporary_path", None)
            return {
                **result,
                "status": "rendered",
                "mutation_performed": True,
                "rendered": True,
                "snapshot_count": len(outputs),
                "outputs": outputs,
                "ui_state_restored": True,
            }
        except BaseException as exc:
            restore_error = None
            if not restored:
                try:
                    self._restore(project, timeline, target_timecode, previous_timeline, previous_timecode)
                    restored = True
                except BaseException as restore_exc:
                    restore_error = str(restore_exc)
            cleanup_errors = []
            for path in [*temporary_paths, *promoted_paths]:
                try:
                    path.unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    cleanup_errors.append(str(cleanup_exc))
            if isinstance(exc, DavinciError):
                details = dict(exc.details or {})
                details.update(
                    {
                        "ui_state_restored": restored,
                        "restore_error": restore_error,
                        "output_cleanup_errors": cleanup_errors,
                    }
                )
                raise DavinciError(exc.code, exc.message, details) from exc
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Hero Frame render failed",
                {
                    "error": str(exc),
                    "ui_state_restored": restored,
                    "restore_error": restore_error,
                    "output_cleanup_errors": cleanup_errors,
                },
            ) from exc

    def _output_directory(self, output_dir: str) -> Path:
        raw = Path(output_dir).expanduser()
        if raw.is_symlink() or not raw.is_dir():
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Hero Frame output directory must exist and must not be a symlink",
                {"output_dir": str(raw)},
            )
        return raw.resolve()

    def _output_plan(
        self,
        snapshot_plan: Mapping[str, Any],
        directory: Path,
        request_id: str,
    ) -> list[dict[str, Any]]:
        outputs = []
        comp_start = int(snapshot_plan["range"]["start_frame"])
        for index, frame in enumerate(snapshot_plan["frames"], start=1):
            scene = self._slug(str(frame["scene"]))
            roles = self._slug("-".join(frame["roles"]))
            filename = f"{index:02d}-{scene}-{int(frame['frame']):06d}-{roles}.png"
            final = directory / filename
            temporary = directory / f".{final.stem}.{self._slug(request_id)}.partial.png"
            if final.exists() or final.is_symlink() or temporary.exists() or temporary.is_symlink():
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Hero Frame output already exists",
                    {"path": str(final), "temporary_path": str(temporary)},
                )
            outputs.append(
                {
                    **frame,
                    "clip_local_frame": int(frame["frame"]) - comp_start,
                    "path": str(final),
                    "temporary_path": str(temporary),
                    "frame_metrics": build_frame_metrics_contract(),
                }
            )
        return outputs

    def bind_timeline_frames(self, outputs: list[dict[str, Any]], resolved: ShadowMotionTarget) -> None:
        item_start = int(resolved.environment["item"]["start_frame"])
        for entry in outputs:
            entry["timeline_frame"] = item_start + int(entry["clip_local_frame"])

    def _timeline_timecode(self, timeline: Any, timeline_frame: int) -> str:
        raw_fps = str(self._call(timeline, "GetSetting", "timelineFrameRate") or "25")
        if ";" in str(self._call(timeline, "GetStartTimecode") or "") or "DF" in raw_fps.upper():
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Drop-frame Hero Frame timecode conversion is not verified",
                {"frame_rate": raw_fps},
            )
        try:
            fps_value = float(raw_fps.split()[0])
            fps = round(fps_value)
        except (ValueError, IndexError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid timeline frame rate") from exc
        if not math.isclose(fps_value, fps, abs_tol=1e-6) or fps not in {24, 25, 30}:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Hero Frame export currently supports integer 24/25/30fps timelines",
                {"frame_rate": raw_fps},
            )
        start_timecode = str(self._call(timeline, "GetStartTimecode") or "00:00:00:00")
        timeline_start = int(self._call(timeline, "GetStartFrame") or 0)
        absolute = self._timecode_frames(start_timecode, fps) + timeline_frame - timeline_start
        seconds, frames = divmod(absolute, fps)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"

    def _timecode_frames(self, timecode: str, fps: int) -> int:
        parts = timecode.split(":")
        if len(parts) != 4:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid timeline start timecode")
        hours, minutes, seconds, frames = (int(part) for part in parts)
        return (((hours * 60) + minutes) * 60 + seconds) * fps + frames

    def _restore(
        self,
        project: Any,
        target_timeline: Any,
        target_timecode: Any,
        previous_timeline: Any,
        previous_timecode: Any,
    ) -> None:
        if target_timecode is not None and self._call(
            target_timeline, "SetCurrentTimecode", target_timecode
        ) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore target timeline playhead")
        if previous_timeline is not None:
            if self._call(project, "SetCurrentTimeline", previous_timeline) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore current timeline")
            if previous_timecode is not None and self._call(
                previous_timeline, "SetCurrentTimecode", previous_timecode
            ) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore current playhead")
        current_timeline = self._call(project, "GetCurrentTimeline")
        if not self._same_timeline(current_timeline, previous_timeline):
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Current timeline restore did not read back")

    def _wait_for_file(self, path: Path, *, settle_seconds: float) -> None:
        if settle_seconds > 0:
            time.sleep(settle_seconds)
        deadline = time.monotonic() + 10.0
        previous = None
        while True:
            try:
                current = (path.stat().st_size, path.stat().st_mtime_ns)
            except OSError:
                current = None
            if current is not None and current[0] > 0 and current == previous:
                return
            previous = current
            if time.monotonic() >= deadline:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Hero Frame output file did not stabilize",
                    {"path": str(path)},
                )
            time.sleep(0.05)

    def _inspect_png(self, path: Path) -> dict[str, Any]:
        data = path.read_bytes()
        if len(data) < 33 or data[:8] != _PNG_SIGNATURE or data[12:16] != b"IHDR":
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Hero Frame output is not a valid PNG header",
                {"path": str(path), "bytes": len(data)},
            )
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        if width <= 0 or height <= 0 or b"IEND" not in data:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Hero Frame PNG is incomplete",
                {"path": str(path), "width": width, "height": height},
            )
        return {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "width": width,
            "height": height,
            "png_signature": True,
        }

    def _item_id(self, item: Any) -> Any:
        return self._call(item, "GetUniqueId") if item is not None else None

    def _same_timeline(self, left: Any, right: Any) -> bool:
        if left is None or right is None:
            return left is right
        left_id = self._call(left, "GetUniqueId")
        right_id = self._call(right, "GetUniqueId")
        if left_id is not None and right_id is not None:
            return left_id == right_id
        left_name = self._call(left, "GetName")
        right_name = self._call(right, "GetName")
        return left is right or (left_name is not None and left_name == right_name)

    def _slug(self, value: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-") or "frame"

    def _call(self, obj: Any, method: str, *args: Any) -> Any:
        function = getattr(obj, method, None) if obj is not None else None
        if not callable(function):
            return None
        try:
            return function(*args)
        except Exception:
            return None
