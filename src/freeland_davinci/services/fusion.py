from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any, Mapping, Sequence
import uuid

from freeland_davinci.fusion_comp import (
    BezierHandle,
    BezierKeyframe,
    CompCandidate,
    CompFormatError,
    CompSnapshot,
    PolylinePoint,
    StaticPolyline,
    StaticInputChange,
    StaticNumberBezierChange,
    ToolPosition,
    ToolPositionChange,
    attach_number_bezier_spline,
    make_graph_candidate,
    load_resolve_default_profile,
    read_comp_graph,
    replace_bezier_spline,
    read_comp_range,
    resolve_target_source,
    set_tool_input_values,
    set_tool_positions,
    source_stable_sha256,
    verify_candidate,
)
from freeland_davinci.fusion_probe import (
    PROBE_DEFINITIONS,
    RUNNABLE_PROBES,
    build_probe_evidence_template,
    probe_motion_spec,
    probe_plan,
    probe_request_id,
    validate_probe_selection,
)
from freeland_davinci.motion import MotionCompiler, animation_map, iter_plan_inputs, point_to_fusion
from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.visual_review import (
    build_visual_review_summary,
    normalize_ocr_expectations,
)


@dataclass(frozen=True)
class ShadowMotionTarget:
    timeline: Any
    item: Any
    comp_index: int
    comp_name: str
    snapshot: CompSnapshot
    environment: dict[str, Any]


def _shadow_graph_summary(graph: Any) -> dict[str, Any]:
    return {
        "tools": [
            {
                "id": tool.name,
                "reg_id": tool.reg_id,
                "position": [tool.position.x, tool.position.y],
                "inputs": [
                    {
                        "id": graph_input.input_id,
                        "kind": graph_input.kind,
                        "value": _shadow_graph_json_value(graph_input.value),
                        "source_op": graph_input.source_op,
                        "source": graph_input.source,
                    }
                    for graph_input in tool.inputs
                ],
            }
            for tool in graph.tools
        ],
        "curves": [
            {
                "name": curve.name,
                "keys": [
                    {
                        "frame": key.frame,
                        "value": key.value,
                        "lh": (
                            None
                            if key.lh is None
                            else {"time": key.lh.time, "value": key.lh.value}
                        ),
                        "rh": (
                            None
                            if key.rh is None
                            else {"time": key.rh.time, "value": key.rh.value}
                        ),
                        "flags": dict(key.flags),
                    }
                    for key in curve.keyframes
                ],
            }
            for curve in graph.curves
        ],
        "stretchers": [stretcher.name for stretcher in graph.stretchers],
        "paths": [path.name for path in graph.paths],
    }


def _shadow_graph_json_value(value: Any) -> Any:
    if isinstance(value, StaticPolyline):
        return {
            "$fusion_type": "Polyline",
            "closed": value.closed,
            "points": [
                {
                    "x": point.x,
                    "y": point.y,
                    "lx": point.lx,
                    "ly": point.ly,
                    "rx": point.rx,
                    "ry": point.ry,
                    "linear": point.linear,
                    "lock_y": point.lock_y,
                }
                for point in value.points
            ],
        }
    if isinstance(value, tuple):
        return [_shadow_graph_json_value(item) for item in value]
    if isinstance(value, list):
        return [_shadow_graph_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {
            str(key): _shadow_graph_json_value(item)
            for key, item in value.items()
        }
    return value


def _bounded_comp_diagnostics(
    text: str,
    *,
    needles: tuple[str, ...] = ("Polyline2", "ApplyMode"),
    context_lines: int = 3,
    max_snippets: int = 6,
) -> list[dict[str, Any]]:
    """Return small line-numbered excerpts for a failed local Comp re-export."""

    lines = text.splitlines()
    snippets: list[dict[str, Any]] = []
    covered: set[tuple[int, int]] = set()
    for needle in needles:
        for index, line in enumerate(lines):
            if needle not in line:
                continue
            start = max(0, index - context_lines)
            end = min(len(lines), index + context_lines + 1)
            bounds = (start, end)
            if bounds in covered:
                continue
            covered.add(bounds)
            snippets.append(
                {
                    "needle": needle,
                    "line_start": start + 1,
                    "line_end": end,
                    "text": "\n".join(lines[start:end]),
                }
            )
            if len(snippets) >= max_snippets:
                return snippets
    return snippets


class FusionService:
    TRACK_TYPES = ("video", "audio", "subtitle")
    TEXT_PLUS_INPUTS = ("StyledText", "Font", "Style", "Size")
    UNSUPPORTED_CONTROLS = {
        "buttoncontrol",
        "gradientcontrol",
        "maskcontrol",
        "nestcontrol",
        "separatorcontrol",
    }
    UNSUPPORTED_DATA_TYPES = ("gradient", "mask")
    VERIFIED_TOOL_REG_IDS = {
        "Background",
        "TextPlus",
        "Transform",
        "Merge",
        "RectangleMask",
        "EllipseMask",
        "PolygonMask",
        "Blur",
        "Glow",
        "Loader",
        "MediaOut",
    }
    VERIFIED_MODIFIERS = {"BezierSpline", "Path"}
    EXPERIMENTAL_MODIFIERS = {"KeyStretcherMod"}
    INPLACE_CREATE_INPUT_CAPABILITIES = {
        ("Background", "UseFrameFormatSettings"): {
            "status": "unsupported",
            "reason": "not_external",
            "evidence": "Resolve Studio 21.0.0.48 live create probe 2026-07-26",
        },
        ("RectangleMask", "UseFrameFormatSettings"): {
            "status": "unsupported",
            "reason": "not_external",
            "evidence": "Resolve Studio 21.0.0.48 live create probe 2026-07-26",
        },
        ("EllipseMask", "UseFrameFormatSettings"): {
            "status": "unsupported",
            "reason": "not_external",
            "evidence": "Resolve Studio 21.0.0.48 live create probe 2026-07-26",
        },
        ("PolygonMask", "UseFrameFormatSettings"): {
            "status": "unsupported",
            "reason": "not_external",
            "evidence": "Resolve Studio 21.0.0.48 live create probe 2026-07-26",
        },
    }
    SHADOW_DRY_RUN_CAPABILITIES = frozenset(
        {
            "spline.bezier_sparse",
            "curve.point",
            "path.geometry",
            "path.progress",
            "modifier.key-stretcher",
        }
    )

    def __init__(self, adapter: ResolveAdapter, font_catalog: dict[str, set[str]] | None = None):
        self.adapter = adapter
        self._provided_font_catalog = font_catalog
        self._font_catalog_cache: dict[str, set[str]] | None = None

    def comp_list(self, **target: Any) -> dict:
        timeline, item = self._target(**target)
        names = self._comp_names(item)
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "comps": [self._comp_summary(item, index, name) for index, name in enumerate(names, start=1)],
            "count": len(names),
        }

    def comp_current(self, **target: Any) -> dict:
        timeline, item = self._target(**target)
        names = self._comp_names(item)
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "active_comp": self._comp_summary(item, 1, names[0]) if len(names) == 1 else None,
            "comps": [self._comp_summary(item, index, name) for index, name in enumerate(names, start=1)],
            "count": len(names),
            "active_comp_read_supported": False,
            "note": "Resolve exposes LoadFusionCompByName but not a read-only active-comp query.",
        }

    def comp_create(self, dry_run: bool = False, **target: Any) -> dict:
        timeline, item = self._target(**target)
        before = self._comp_names(item)
        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "current_comps": before,
                "would_create": True,
                "dry_run": True,
            }

        comp = self._safe_call(item, "AddFusionComp")
        if comp is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to add Fusion composition to timeline item")
        after = self._comp_names(item)
        deadline = time.monotonic() + 2.0
        while after == before and time.monotonic() < deadline:
            time.sleep(0.05)
            after = self._comp_names(item)
        created_comps = [name for name in after if name not in before]
        if len(created_comps) != 1:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion composition creation did not round-trip as exactly one new Comp",
                {"previous_comps": before, "comps": after, "created_comps": created_comps},
            )
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "previous_comps": before,
            "comps": after,
            "created_comps": created_comps,
            "created": True,
            "dry_run": False,
        }

    def comp_range_get(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        attrs = self._safe_call(comp, "GetAttrs") or {}
        return {
            **self._fusion_context(timeline, item, index, name),
            "global_range": {
                "start_frame": self._safe_int(attrs.get("COMPN_GlobalStart")),
                "end_frame": self._safe_int(attrs.get("COMPN_GlobalEnd")),
            },
            "render_range": {
                "start_frame": self._safe_int(attrs.get("COMPN_RenderStart")),
                "end_frame": self._safe_int(attrs.get("COMPN_RenderEnd")),
            },
        }

    def comp_range_set(
        self,
        start_frame: int,
        end_frame: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        if isinstance(start_frame, bool) or isinstance(end_frame, bool):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Composition range frames must be integers")
        start_frame = int(start_frame)
        end_frame = int(end_frame)
        if end_frame < start_frame:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "end_frame must be greater than or equal to start_frame")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        item_duration = self._safe_int(self._safe_call(item, "GetDuration"))
        requested_duration = end_frame - start_frame + 1
        if item_duration != requested_duration:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion composition range must match the TimelineItem duration",
                {
                    "timeline_item_frames": item_duration,
                    "requested_range": [start_frame, end_frame],
                    "requested_frames": requested_duration,
                },
            )
        before = self.comp_range_get(comp_index=index, **target)
        requested = {
            "COMPN_GlobalStart": start_frame,
            "COMPN_GlobalEnd": end_frame,
            "COMPN_RenderStart": start_frame,
            "COMPN_RenderEnd": end_frame,
        }
        if dry_run:
            return {
                **self._fusion_context(timeline, item, index, name),
                "previous_global_range": before["global_range"],
                "previous_render_range": before["render_range"],
                "requested_global_range": {"start_frame": start_frame, "end_frame": end_frame},
                "requested_render_range": {"start_frame": start_frame, "end_frame": end_frame},
                "would_set": True,
                "dry_run": True,
            }
        self._safe_call(comp, "SetAttrs", requested)
        after = self.comp_range_get(comp_index=index, **target)
        expected = {"start_frame": start_frame, "end_frame": end_frame}
        deadline = time.monotonic() + 2.0
        while (
            after["global_range"] != expected or after["render_range"] != expected
        ) and time.monotonic() < deadline:
            time.sleep(0.05)
            after = self.comp_range_get(comp_index=index, **target)
        if after["global_range"] != expected or after["render_range"] != expected:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion composition range write did not round-trip",
                {"requested": expected, "actual": after},
            )
        return {
            **self._fusion_context(timeline, item, index, name),
            "previous_global_range": before["global_range"],
            "previous_render_range": before["render_range"],
            "global_range": after["global_range"],
            "render_range": after["render_range"],
            "set": True,
            "dry_run": False,
        }

    def comp_batch_page_stability_verify(
        self,
        targets: list[dict[str, Any]],
        *,
        settle_seconds: float = 0.5,
    ) -> dict[str, Any]:
        """Verify exact item/Comp ranges before and after opening Fusion.

        Resolve can materialize or normalize Comp state when the Fusion page is
        first opened. Gate 0 therefore requires a real UI transition for every
        provisioned item, followed by exact TimelineItem, GlobalRange and
        RenderRange readback. The previous page, timeline and playhead are
        restored even when a target fails.
        """

        if not isinstance(targets, list) or not targets:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "targets must be a non-empty list")
        try:
            settle_seconds = float(settle_seconds)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be a number") from exc
        if settle_seconds < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be non-negative")

        normalized: list[dict[str, Any]] = []
        for index, entry in enumerate(targets, start=1):
            if not isinstance(entry, dict):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"targets[{index - 1}] must be an object")
            target = dict(entry.get("target") or {})
            expected_duration = entry.get("expected_duration_frames")
            if not target or not target.get("comp_name"):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Every page-stability target requires an exact Fusion target and comp_name",
                    {"target_index": index},
                )
            try:
                expected_duration = int(expected_duration)
            except (TypeError, ValueError) as exc:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Every page-stability target requires expected_duration_frames",
                    {"target_index": index},
                ) from exc
            if expected_duration < 1:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "expected_duration_frames must be positive")
            normalized.append(
                {
                    "index": index,
                    "target": target,
                    "expected_duration_frames": expected_duration,
                }
            )

        from freeland_davinci.services.item import ItemService

        resolve = self.adapter.resolve
        project = self.adapter.current_project()
        previous_page = self._safe_call(resolve, "GetCurrentPage")
        previous_timeline = self._safe_call(project, "GetCurrentTimeline")
        previous_timecode = (
            self._safe_call(previous_timeline, "GetCurrentTimecode")
            if previous_timeline is not None
            else None
        )
        requested_timeline_names = {
            entry["target"].get("timeline_name")
            for entry in normalized
            if entry["target"].get("timeline_name")
        }
        if len(requested_timeline_names) > 1:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion page stability targets must use one timeline",
                {"timeline_names": sorted(requested_timeline_names)},
            )
        requested_timeline_name = next(iter(requested_timeline_names), None)
        target_timeline = self._resolve_timeline(requested_timeline_name)
        before: list[dict[str, Any]] = []
        after: list[dict[str, Any]] = []
        transitions: list[dict[str, Any]] = []
        failure: BaseException | None = None
        restore_errors: list[str] = []
        try:
            if self._safe_call(project, "SetCurrentTimeline", target_timeline) is not True:
                current = self._safe_call(project, "GetCurrentTimeline")
                if self._safe_call(current, "GetName") != self._safe_call(target_timeline, "GetName"):
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Failed to select the target timeline for Fusion page stability verification",
                    )
            before = [self._page_stability_readback(entry) for entry in normalized]
            selector = ItemService(self.adapter)
            for entry in normalized:
                target = entry["target"]
                selection = selector.select(
                    timeline_name=target.get("timeline_name"),
                    track_type=target.get("track_type", "video"),
                    track_index=target.get("track_index", 1),
                    item_index=target.get("item_index"),
                    name=target.get("name"),
                    item_id=target.get("item_id"),
                )
                if self._safe_call(resolve, "OpenPage", "fusion") is not True:
                    raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to open Fusion page for batch stability verification")
                if settle_seconds:
                    time.sleep(settle_seconds)
                readback = self._page_stability_readback(entry)
                after.append(readback)
                transitions.append(
                    {
                        "index": entry["index"],
                        "item_id": readback["item_id"],
                        "comp_name": readback["comp_name"],
                        "selected_timecode": selection.get("timecode"),
                        "fusion_page_opened": True,
                    }
                )
                if self._safe_call(resolve, "OpenPage", "edit") is not True:
                    raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to leave Fusion page during batch stability verification")
        except BaseException as exc:
            failure = exc
        finally:
            restored_timeline = None
            if previous_timeline is not None:
                self._safe_call(project, "SetCurrentTimeline", previous_timeline)
                restored_timeline = self._safe_call(project, "GetCurrentTimeline")
                if self._safe_call(restored_timeline, "GetName") != self._safe_call(previous_timeline, "GetName"):
                    restore_errors.append("timeline")
            if previous_page:
                self._safe_call(resolve, "OpenPage", previous_page)
                if self._safe_call(resolve, "GetCurrentPage") != previous_page:
                    restore_errors.append("page")
            if (
                previous_timeline is not None
                and restored_timeline is not None
                and "timeline" not in restore_errors
                and previous_timecode is not None
            ):
                self._safe_call(previous_timeline, "SetCurrentTimecode", previous_timecode)
                if self._safe_call(previous_timeline, "GetCurrentTimecode") != previous_timecode:
                    restore_errors.append("playhead")

        if restore_errors:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to restore Resolve UI after Fusion page stability verification",
                {
                    "restore_errors": restore_errors,
                    "unknown_state": True,
                    "original_error": str(failure) if failure is not None else None,
                    "original_error_details": (
                        failure.details
                        if isinstance(failure, DavinciError)
                        else None
                    ),
                },
            )
        if failure is not None:
            if isinstance(failure, DavinciError):
                raise failure
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion page stability verification failed",
                {"error": str(failure) or type(failure).__name__},
            ) from failure

        comparisons = []
        for before_entry, after_entry in zip(before, after):
            stable = before_entry == after_entry
            comparisons.append(
                {
                    "index": before_entry["index"],
                    "item_id": before_entry["item_id"],
                    "comp_name": before_entry["comp_name"],
                    "stable": stable,
                    "before": before_entry,
                    "after": after_entry,
                }
            )
        passed = len(after) == len(before) and all(entry["stable"] for entry in comparisons)
        result = {
            "verification": "fusion-page-batch-range-stability",
            "target_count": len(normalized),
            "transition_count": len(transitions),
            "transitions": transitions,
            "comparisons": comparisons,
            "context_restored": True,
            "passed": passed,
        }
        if not passed:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion page changed one or more provisioned item/Comp ranges",
                {"page_stability": result},
            )
        return result

    def comp_page_materialize(
        self,
        *,
        comp_name: str,
        settle_seconds: float = 0.5,
        **target: Any,
    ) -> dict[str, Any]:
        """Open a fresh media-backed Comp once before its final range write.

        Resolve 21 can replace a freshly written GlobalRange with the full
        carrier range the first time the Fusion page materializes the Comp.
        Provisioning therefore performs that one-time UI initialization first,
        then writes the exact item-matched range, and only afterwards runs the
        read-only page-stability verifier.
        """

        try:
            settle_seconds = float(settle_seconds)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be a number") from exc
        if settle_seconds < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be non-negative")

        timeline, item, index, name, _comp = self._comp_target(None, comp_name, target)
        from freeland_davinci.services.item import ItemService

        resolve = self.adapter.resolve
        project = self.adapter.current_project()
        previous_page = self._safe_call(resolve, "GetCurrentPage")
        previous_timeline = self._safe_call(project, "GetCurrentTimeline")
        previous_timecode = (
            self._safe_call(previous_timeline, "GetCurrentTimecode")
            if previous_timeline is not None
            else None
        )
        selection: dict[str, Any] | None = None
        materialized_range: dict[str, Any] | None = None
        failure: BaseException | None = None
        restore_errors: list[str] = []
        try:
            if self._safe_call(project, "SetCurrentTimeline", timeline) is not True:
                current = self._safe_call(project, "GetCurrentTimeline")
                if self._safe_call(current, "GetName") != self._safe_call(timeline, "GetName"):
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Failed to select the target timeline before Fusion page materialization",
                    )
            selector = ItemService(self.adapter)
            selection = selector.select(
                timeline_name=target.get("timeline_name"),
                track_type=target.get("track_type", "video"),
                track_index=target.get("track_index", 1),
                item_index=target.get("item_index"),
                name=target.get("name"),
                item_id=target.get("item_id"),
            )
            if self._safe_call(resolve, "OpenPage", "fusion") is not True:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Failed to open Fusion page for Comp materialization",
                )
            if settle_seconds:
                time.sleep(settle_seconds)
            materialized_range = self.comp_range_get(comp_name=name, **target)
        except BaseException as exc:
            failure = exc
        finally:
            restored_timeline = None
            if previous_timeline is not None:
                self._safe_call(project, "SetCurrentTimeline", previous_timeline)
                restored_timeline = self._safe_call(project, "GetCurrentTimeline")
                if self._safe_call(restored_timeline, "GetName") != self._safe_call(previous_timeline, "GetName"):
                    restore_errors.append("timeline")
            if previous_page:
                self._safe_call(resolve, "OpenPage", previous_page)
                if self._safe_call(resolve, "GetCurrentPage") != previous_page:
                    restore_errors.append("page")
            if (
                previous_timeline is not None
                and restored_timeline is not None
                and "timeline" not in restore_errors
                and previous_timecode is not None
            ):
                self._safe_call(previous_timeline, "SetCurrentTimecode", previous_timecode)
                if self._safe_call(previous_timeline, "GetCurrentTimecode") != previous_timecode:
                    restore_errors.append("playhead")

        if restore_errors:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to restore Resolve UI after Fusion Comp materialization",
                {
                    "restore_errors": restore_errors,
                    "unknown_state": True,
                    "original_error": str(failure) if failure is not None else None,
                },
            )
        if failure is not None:
            if isinstance(failure, DavinciError):
                raise failure
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion Comp materialization failed",
                {"error": str(failure) or type(failure).__name__},
            ) from failure
        assert selection is not None and materialized_range is not None
        return {
            **self._fusion_context(timeline, item, index, name),
            "selection": selection,
            "materialized_global_range": materialized_range["global_range"],
            "materialized_render_range": materialized_range["render_range"],
            "context_restored": True,
            "materialized": True,
        }

    def _page_stability_readback(self, entry: dict[str, Any]) -> dict[str, Any]:
        target = entry["target"]
        expected_duration = int(entry["expected_duration_frames"])
        result = self.comp_range_get(**target)
        item = result.get("item") or {}
        duration = self._safe_int(item.get("duration"))
        global_range = result.get("global_range") or {}
        render_range = result.get("render_range") or {}
        global_duration = self._safe_int(global_range.get("end_frame")) - self._safe_int(
            global_range.get("start_frame")
        ) + 1
        render_duration = self._safe_int(render_range.get("end_frame")) - self._safe_int(
            render_range.get("start_frame")
        ) + 1
        exact = duration == global_duration == render_duration == expected_duration
        if not exact:
            media_backed_global_range_gap = (
                duration == render_duration == expected_duration
                and global_duration != expected_duration
            )
            raise DavinciError(
                (
                    ErrorCode.UNSUPPORTED_OPERATION
                    if media_backed_global_range_gap
                    else ErrorCode.OPERATION_FAILED
                ),
                (
                    "Media-backed Fusion GlobalRange is not stable across Fusion page materialization"
                    if media_backed_global_range_gap
                    else "Provisioned item/Comp range is not exact during Fusion page stability verification"
                ),
                {
                    "target": target,
                    "expected_duration_frames": expected_duration,
                    "timeline_item_duration": duration,
                    "global_range": global_range,
                    "render_range": render_range,
                    "capability_gap": (
                        {
                            "capability": "media_backed_comp.global_range_lifecycle",
                            "status": "unsupported",
                            "reason": "GLOBAL_RANGE_REBOUND_TO_CARRIER",
                            "safe_alternative": (
                                "Keep the TimelineItem and RenderRange exact, but do not report "
                                "GlobalRange stability until Resolve exposes a documented persistent control."
                            ),
                        }
                        if media_backed_global_range_gap
                        else None
                    ),
                },
            )
        return {
            "index": entry["index"],
            "item_id": item.get("id") or target.get("item_id"),
            "comp_name": result.get("comp", {}).get("name") or target.get("comp_name"),
            "timeline_item_duration": duration,
            "global_range": global_range,
            "render_range": render_range,
            "expected_duration_frames": expected_duration,
            "exact": True,
        }

    def comp_frame_format_set(
        self,
        width: int,
        height: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        """Set the explicit raster domain for promoted image generators/masks.

        Production carriers must match the timeline raster.  This operation is
        still required because imported or historical tools can retain their
        own image-domain inputs; it writes and reads those inputs back in one
        Comp undo transaction.
        """

        if (
            isinstance(width, bool)
            or isinstance(height, bool)
            or int(width) <= 0
            or int(height) <= 0
        ):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "width and height must be positive integers")
        width = int(width)
        height = int(height)
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        changes: list[dict[str, Any]] = []
        for tool_summary, tool in self._tool_records(comp):
            reg_id = tool_summary.get("reg_id")
            fields = (
                (("Width", width), ("Height", height), ("UseFrameFormatSettings", 1))
                if reg_id in {"Background", "TextPlus"}
                else (
                    (("MaskWidth", width), ("MaskHeight", height), ("UseFrameFormatSettings", 1))
                    if reg_id in {"RectangleMask", "EllipseMask", "PolygonMask"}
                    else ()
                )
            )
            for input_id, value in fields:
                before = self._safe_call(tool, "GetInput", input_id)
                changes.append(
                    {
                        "tool": tool_summary["name"],
                        "reg_id": reg_id,
                        "input": input_id,
                        "before": self._json_optional(before),
                        "after": value,
                        "_tool": tool,
                    }
                )
        if not changes:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Fusion Comp has no promoted image-domain raster inputs",
            )
        public_changes = [{key: value for key, value in change.items() if key != "_tool"} for change in changes]
        context = {
            **self._fusion_context(timeline, item, index, name),
            "frame_format": {"width": width, "height": height, "pixel_aspect": [1, 1]},
            "changes": public_changes,
            "change_count": len(public_changes),
        }
        if dry_run:
            return {**context, "would_set": True, "dry_run": True}

        locked = False
        undo_started = False
        try:
            self._safe_call(comp, "Lock")
            locked = True
            self._safe_call(comp, "StartUndo", "Freeland Fusion Frame Format")
            undo_started = True
            for change in changes:
                if self._safe_call(change["_tool"], "SetInput", change["input"], change["after"]) is False:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Failed to set {change['tool']}.{change['input']}",
                    )
                actual = self._safe_call(change["_tool"], "GetInput", change["input"])
                try:
                    matches = float(actual) == float(change["after"])
                except (TypeError, ValueError):
                    matches = False
                if not matches:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Frame-format input did not read back: {change['tool']}.{change['input']}",
                        {"expected": change["after"], "actual": self._json_optional(actual)},
                    )
            self._safe_call(comp, "EndUndo", True)
            undo_started = False
        except BaseException:
            if undo_started:
                self._safe_call(comp, "EndUndo", True)
                undo_started = False
                self._safe_call(comp, "Undo")
            raise
        finally:
            if locked:
                self._safe_call(comp, "Unlock")
        return {**context, "set": True, "verified": True, "dry_run": False}

    def comp_frame_format_verify(
        self,
        width: int,
        height: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict[str, Any]:
        """Read every promoted image-domain input without mutating the Comp."""

        if (
            isinstance(width, bool)
            or isinstance(height, bool)
            or int(width) <= 0
            or int(height) <= 0
        ):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "width and height must be positive integers")
        width = int(width)
        height = int(height)
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tools: list[dict[str, Any]] = []
        for tool_summary, tool in self._tool_records(comp):
            reg_id = tool_summary.get("reg_id")
            field_ids = (
                ("Width", "Height", "UseFrameFormatSettings")
                if reg_id in {"Background", "TextPlus"}
                else (
                    ("MaskWidth", "MaskHeight", "UseFrameFormatSettings")
                    if reg_id in {"RectangleMask", "EllipseMask", "PolygonMask"}
                    else ()
                )
            )
            if not field_ids:
                continue
            values = {
                input_id: self._json_optional(self._safe_call(tool, "GetInput", input_id))
                for input_id in field_ids
            }
            expected = dict(zip(field_ids, (width, height, 1)))
            exact = all(
                self._numeric_equal(values[input_id], expected[input_id])
                for input_id in field_ids
            )
            tools.append(
                {
                    "tool": tool_summary["name"],
                    "reg_id": reg_id,
                    "inputs": values,
                    "expected": expected,
                    "exact": exact,
                }
            )
        if not tools:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Fusion Comp has no promoted image-domain raster inputs",
            )
        passed = all(entry["exact"] for entry in tools)
        result = {
            **self._fusion_context(timeline, item, index, name),
            "frame_format": {"width": width, "height": height, "pixel_aspect": [1, 1]},
            "tools": tools,
            "image_domain_node_count": len(tools),
            "verified_image_domain_node_count": sum(1 for entry in tools if entry["exact"]),
            "passed": passed,
            "mutation_performed": False,
        }
        if not passed:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "One or more Fusion image-domain nodes do not match the target raster",
                {"frame_format_verification": result},
            )
        return result

    def comp_rename(self, old_name: str, new_name: str, dry_run: bool = False, **target: Any) -> dict:
        old_name = self._validate_text(old_name, "old_name")
        new_name = self._validate_text(new_name, "new_name")
        timeline, item = self._target(**target)
        names = self._comp_names(item)
        if old_name not in names:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion composition not found: {old_name}", {"comps": names})
        if new_name in names and new_name != old_name:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion composition already exists: {new_name}")

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "old_name": old_name,
                "new_name": new_name,
                "would_rename": True,
                "dry_run": True,
            }

        if self._safe_call(item, "RenameFusionCompByName", old_name, new_name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename Fusion composition: {old_name}")
        after = self._comp_names(item)
        deadline = time.monotonic() + 2.0
        while (new_name not in after or old_name in after) and time.monotonic() < deadline:
            time.sleep(0.05)
            after = self._comp_names(item)
        if new_name not in after or old_name in after:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion composition rename did not round-trip",
                {"old_name": old_name, "new_name": new_name, "comps": after},
            )
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "old_name": old_name,
            "new_name": new_name,
            "renamed": True,
            "dry_run": False,
        }

    def comp_delete(self, comp_name: str, dry_run: bool = False, **target: Any) -> dict:
        name = self._validate_text(comp_name, "comp_name")
        timeline, item = self._target(**target)
        names = self._comp_names(item)
        if name not in names:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion composition not found: {name}", {"comps": names})

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "name": name,
                "would_delete": True,
                "dry_run": True,
            }

        if self._safe_call(item, "DeleteFusionCompByName", name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete Fusion composition: {name}")
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "name": name,
            "deleted": True,
            "dry_run": False,
        }

    def comp_load(self, comp_name: str, dry_run: bool = False, **target: Any) -> dict:
        """Load an exact named Fusion Comp using the documented TimelineItem API."""
        name = self._validate_text(comp_name, "comp_name")
        timeline, item = self._target(**target)
        names = self._comp_names(item)
        if name not in names:
            raise DavinciError(
                ErrorCode.ITEM_NOT_FOUND,
                f"Fusion composition not found: {name}",
                {"comps": names},
            )
        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "name": name,
                "would_load": True,
                "dry_run": True,
            }

        comp = self._safe_call(item, "LoadFusionCompByName", name)
        if comp is None and self._safe_call(item, "GetFusionCompByName", name) is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to load Fusion composition: {name}")
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "name": name,
            "loaded": True,
            "dry_run": False,
        }

    def comp_import(self, file_path: str, dry_run: bool = False, **target: Any) -> dict:
        source = self._validate_input_path(file_path, "file_path")
        timeline, item = self._target(**target)
        before = self._comp_names(item)
        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "path": str(source),
                "current_comps": before,
                "would_import": True,
                "dry_run": True,
            }

        comp = self._safe_call(item, "ImportFusionComp", str(source))
        # The documented success value is a fusionComp object. Resolve may
        # return the boolean False when the import is rejected; treating only
        # None as failure produces a false-positive "imported" result.
        if comp is None or comp is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to import Fusion composition: {source}")
        after = self._comp_names(item)
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "path": str(source),
            "previous_comps": before,
            "comps": after,
            "imported_comps": [name for name in after if name not in before],
            "imported": True,
            "dry_run": False,
        }

    def comp_export(
        self,
        file_path: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "comp": self._comp_summary(item, index, name),
                "path": str(output),
                "overwrite": overwrite,
                "would_export": True,
                "dry_run": True,
            }

        if self._safe_call(item, "ExportFusionComp", str(output), index) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export Fusion composition: {name}")
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "comp": self._comp_summary(item, index, name),
            "path": str(output),
            "exported": True,
            "dry_run": False,
        }

    def comp_quick_look(
        self,
        output_dir: str,
        frames: Sequence[int],
        prefix: str = "quick-look",
        settle_seconds: float = 0.25,
        ocr_expectations: Sequence[Mapping[str, Any]] = (),
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        """Export exact clip-local Fusion review frames without parsing the Comp.

        Resolve's official current-frame still API only works reliably on the
        Edit page. This primitive owns the temporary page/timeline/playhead
        changes and restores them after PNG signature and raster validation.
        """

        directory = Path(self._validate_text(output_dir, "output_dir")).expanduser().resolve()
        if directory.is_symlink() or not directory.is_dir():
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Quick-look output directory must exist and must not be a symlink",
                {"output_dir": str(directory)},
            )
        prefix = self._validate_text(prefix, "prefix")
        if Path(prefix).name != prefix or prefix in {".", ".."}:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "prefix must be a plain filename prefix")
        try:
            settle_seconds = float(settle_seconds)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be a number") from exc
        if settle_seconds < 0 or settle_seconds > 10:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be between 0 and 10")
        normalized_ocr_expectations = normalize_ocr_expectations(ocr_expectations)

        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        item_summary = self._item_summary(item)
        duration = self._safe_int(item_summary["duration"])
        resolved_frames: list[int] = []
        for raw_frame in frames:
            if isinstance(raw_frame, bool):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Quick-look frames must be integers")
            try:
                frame = int(raw_frame)
            except (TypeError, ValueError) as exc:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Quick-look frames must be integers") from exc
            if frame < 0 or frame >= duration:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Quick-look frame is outside the TimelineItem",
                    {"frame": frame, "valid_range": [0, max(0, duration - 1)]},
                )
            if frame not in resolved_frames:
                resolved_frames.append(frame)
        if not resolved_frames:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Provide at least one --frame")

        outputs = [
            {
                "clip_local_frame": frame,
                "timeline_frame": self._safe_int(item_summary["start_frame"]) + frame,
                "path": str(directory / f"{prefix}-f{frame:06d}.png"),
            }
            for frame in resolved_frames
        ]
        collisions = [entry["path"] for entry in outputs if Path(entry["path"]).exists() or Path(entry["path"]).is_symlink()]
        if collisions:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Quick-look output already exists",
                {"paths": collisions},
            )
        context = {
            **self._fusion_context(timeline, item, index, name),
            "backend": "project.ExportCurrentFrameAsStill",
            "api_evidence": "Resolve Scripting README:198",
            "frames": outputs,
        }
        if dry_run:
            return {
                **context,
                "would_export": True,
                "ocr_expectations": normalized_ocr_expectations,
                "ocr_optional": True,
                "dry_run": True,
            }

        resolve = self.adapter.resolve
        project = self.adapter.current_project()
        previous_page = self._safe_call(resolve, "GetCurrentPage")
        previous_timeline = self._safe_call(project, "GetCurrentTimeline")
        previous_timecode = None
        target_timecode = None
        created: list[Path] = []
        restored = False
        try:
            if self._safe_call(item, "LoadFusionCompByName", name) in (None, False):
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to load Fusion composition: {name}")
            if self._safe_call(resolve, "OpenPage", "edit") is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to open the Edit page for quick-look export")
            previous_timecode = self._safe_call(previous_timeline, "GetCurrentTimecode")
            if self._safe_call(project, "SetCurrentTimeline", timeline) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to select the quick-look timeline")
            target_timecode = self._safe_call(timeline, "GetCurrentTimecode")
            for entry in outputs:
                timecode = self._fusion_quick_look_timecode(timeline, entry["timeline_frame"])
                if self._safe_call(timeline, "SetCurrentTimecode", timecode) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Failed to seek to a quick-look frame",
                        {"timecode": timecode, "clip_local_frame": entry["clip_local_frame"]},
                    )
                current_item = self._safe_call(timeline, "GetCurrentVideoItem")
                if self._item_id(current_item) != self._item_id(item):
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Quick-look seek resolved to a different TimelineItem",
                        {
                            "expected_item": self._item_id(item),
                            "actual_item": self._item_id(current_item),
                            "clip_local_frame": entry["clip_local_frame"],
                        },
                    )
                path = Path(entry["path"])
                if self._safe_call(project, "ExportCurrentFrameAsStill", str(path)) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Resolve failed to export a quick-look PNG",
                        {"path": str(path), "timecode": timecode},
                    )
                created.append(path)
                self._wait_for_quick_look_png(path, settle_seconds)
                entry["timecode"] = timecode
                entry["file"] = self._inspect_quick_look_png(path)
            self._restore_quick_look_state(
                resolve,
                project,
                timeline,
                target_timecode,
                previous_timeline,
                previous_timecode,
                previous_page,
            )
            restored = True
        except BaseException as exc:
            restore_error = None
            if not restored:
                try:
                    self._restore_quick_look_state(
                        resolve,
                        project,
                        timeline,
                        target_timecode,
                        previous_timeline,
                        previous_timecode,
                        previous_page,
                    )
                    restored = True
                except BaseException as restore_exc:
                    restore_error = str(restore_exc)
            for path in created:
                path.unlink(missing_ok=True)
            if isinstance(exc, DavinciError):
                details = dict(exc.details or {})
                details.update({"ui_state_restored": restored, "restore_error": restore_error})
                raise DavinciError(exc.code, exc.message, details) from exc
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion quick-look export failed",
                {"error": str(exc), "ui_state_restored": restored, "restore_error": restore_error},
            ) from exc
        result = {
            **context,
            "frames": outputs,
            "exported": True,
            "verified": True,
            "ui_state_restored": True,
            "dry_run": False,
        }
        result["visual_review"] = build_visual_review_summary(
            result,
            ocr_expectations=normalized_ocr_expectations,
        )
        return result

    def tool_list(self, comp_index: int | None = None, comp_name: str | None = None, **target: Any) -> dict:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        comp = self._fusion_comp(item, index, name)
        tools = []
        for summary, tool in self._tool_records(comp):
            position = self._flow_position(comp, tool)
            tools.append({**summary, **({"position": position} if position is not None else {})})
        return {
            **self._fusion_context(timeline, item, index, name),
            "tools": tools,
            "count": len(tools),
            "position_read_supported": any("position" in tool for tool in tools),
        }

    def _flow_position(self, comp: Any, tool: Any) -> list[float] | None:
        try:
            frame = getattr(comp, "CurrentFrame", None)
            flow_view = getattr(frame, "FlowView", None) if frame is not None else None
            getter = getattr(flow_view, "GetPos", None) if flow_view is not None else None
            if not callable(getter):
                return None
            raw = getter(tool)
            if isinstance(raw, dict):
                values = [raw.get(1, raw.get("1")), raw.get(2, raw.get("2"))]
            elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
                values = [raw[0], raw[1]]
            else:
                return None
            if not all(isinstance(value, (int, float)) and math.isfinite(float(value)) for value in values):
                return None
            return [float(values[0]), float(values[1])]
        except Exception:
            return None

    def capabilities(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        """Report documented and runtime-observed capabilities without mutation.

        A method exposed by Fusion's remote proxy is not evidence that its data
        contract, replacement semantics, or rollback behavior are supported.
        Only APIs explicitly listed in Resolve's bundled Scripting README are
        reported as ``documented`` here. Runtime Fusion methods remain
        ``method_present_unverified`` until a versioned isolation probe passes.
        """
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        comp = self._fusion_comp(item, index, name)
        tools = self._tool_records(comp)
        sample_tool = tools[0][1] if tools else None
        sample_input = None
        if sample_tool is not None:
            inputs = self._input_records(sample_tool)
            sample_input = inputs[0][1] if inputs else None

        checks = {
            "comp.query": (item, "GetFusionCompByIndex", "documented", "Resolve Scripting README:460-463"),
            "comp.add": (item, "AddFusionComp", "documented", "Resolve Scripting README:489"),
            "comp.import": (item, "ImportFusionComp", "documented", "Resolve Scripting README:490"),
            "comp.export": (item, "ExportFusionComp", "documented", "Resolve Scripting README:491"),
            "comp.delete": (item, "DeleteFusionCompByName", "documented", "Resolve Scripting README:492"),
            "comp.load": (item, "LoadFusionCompByName", "documented", "Resolve Scripting README:493"),
            "comp.rename": (item, "RenameFusionCompByName", "documented", "Resolve Scripting README:494"),
            "tool.add": (comp, "AddTool", "method_present_unverified", None),
            "tool.remove": (comp, "DeleteTool", "method_present_unverified", None),
            "tool.rename": (sample_tool, "SetAttrs", "method_present_unverified", None),
            "output.list": (sample_tool, "GetOutputList", "method_present_unverified", None),
            "link.connect": (sample_tool, "ConnectInput", "method_present_unverified", None),
            "link.disconnect": (sample_tool, "DisconnectInput", "method_present_unverified", None),
            "modifier.add": (sample_tool, "AddModifier", "method_present_unverified", None),
            "modifier.remove": (sample_tool, "RemoveModifier", "method_present_unverified", None),
            "keyframe.read": (sample_input, "GetKeyFrames", "method_present_unverified", None),
            "keyframe.write": (sample_input, "__setitem__", "method_present_unverified", None),
            "spline.handles": (sample_input, "GetConnectedOutput", "method_present_unverified", None),
            "undo.transaction": (comp, "StartUndo", "method_present_unverified", None),
            "comp.lock": (comp, "Lock", "method_present_unverified", None),
        }
        capabilities = []
        for capability, (obj, method, evidence, source) in checks.items():
            available = obj is not None and (
                capability == "keyframe.write" or callable(getattr(obj, method, None))
            )
            capabilities.append(
                {
                    "capability": capability,
                    "status": evidence if available else "unsupported",
                    "method": method,
                    "available": available,
                    "evidence": {
                        "kind": evidence if available else "unsupported",
                        "source": source,
                        "probe": None,
                    },
                }
            )
        resolve = getattr(self.adapter, "resolve", None)
        version = self._safe_call(resolve, "GetVersionString") or self._safe_call(resolve, "GetVersion")
        inspected_at = datetime.now(timezone.utc).isoformat()
        return {
            **self._fusion_context(timeline, item, index, name),
            "resolve_version": version,
            "capabilities": capabilities,
            "verified_tool_reg_ids": sorted(self.VERIFIED_TOOL_REG_IDS),
            "verified_modifiers": sorted(self.VERIFIED_MODIFIERS),
            "experimental_modifiers": sorted(self.EXPERIMENTAL_MODIFIERS),
            "profile": {
                "resolve_version": version,
                "runtime_mode": "remote_python_read_only",
                "inspected_at": inspected_at,
                "mutation_performed": False,
                "data_types": {
                    "Number": "offline_shadow_passed_live_probe_pending",
                    "Point": "open_path_shadow_passed_live_probe_pending",
                    "Path": "open_geometry_progress_shadow_passed_live_probe_pending",
                    "KeyStretcherMod": "offline_shadow_passed_live_probe_pending",
                    "AnimCurves": "unsupported_named_easing_serializer",
                },
                "probe_results": [],
                "allowed_backends": ["shadow"],
            },
            "policy": {
                "dense_keyframe_fallback": False,
                "unsupported_is_error": True,
                "live_probe_required_for_promotion": True,
                "production_inplace_write": False,
                "default_apply_backend": "shadow",
                "allowed_evidence_states": [
                    "documented",
                    "probe_passed",
                    "method_present_unverified",
                    "unsupported",
                ],
            },
        }

    def anim_curves_capability(self) -> dict[str, Any]:
        official_example = Path(
            "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/"
            "Fusion Templates/Transitions/Noise Dissolve.setting"
        )
        return {
            "capability": "modifier.anim_curves",
            "status": "unsupported",
            "production_supported": False,
            "documented_structure": "AnimCurves1 = LUTLookup { Inputs = {} }",
            "official_example": str(official_example),
            "official_example_present": official_example.is_file(),
            "evidence": {
                "kind": "document_example_only",
                "proves": ["LUTLookup constructor exists", "Value output can drive Dissolve.Mix"],
                "does_not_prove": [
                    "general Tool Input timing",
                    "named easing parameter serialization",
                    "duration mapping",
                    "runtime add/get/set/remove",
                ],
            },
            "discovery_probe": {
                "id": "anim-curves",
                "status": "available_in_isolated_probe_only",
                "proves_if_passed": [
                    "LUTLookup can be attached to a Number input",
                    "runtime TOOLS_RegID can be read back",
                    "stable runtime INPS_ID values can be enumerated",
                ],
                "does_not_promote": [
                    "named easing serialization",
                    "duration mapping",
                    "production apply backend",
                ],
            },
            "allowed_backend": None,
            "fallback": {
                "status": "translated_explicit_fallback",
                "backend": "BezierSpline",
                "condition": "The easing has an exact declared sparse cubic-Bezier or finite semantic-key route.",
                "reporting": "Every Shadow plan/apply result includes backend_resolutions and capability_gaps.",
                "unsupported_without_sampling": ["bounce", "elastic"],
            },
            "dense_sampling_allowed": False,
        }

    def tool_get(
        self,
        tool_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        summary, _ = self._resolve_tool(comp, tool_name)
        return {**self._fusion_context(timeline, item, index, name), "tool": summary}

    def tool_add(
        self,
        reg_id: str,
        tool_name: str,
        x: float = 0,
        y: float = 0,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        reg_id = self._validate_text(reg_id, "reg_id")
        tool_name = self._validate_text(tool_name, "tool_name")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        existing = [summary["name"] for summary, _ in self._tool_records(comp)]
        if tool_name in existing:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion tool already exists: {tool_name}")
        preview = {
            **self._fusion_context(timeline, item, index, name),
            "tool": {"name": tool_name, "reg_id": reg_id, "position": [x, y]},
            "capability": "supported" if reg_id in self.VERIFIED_TOOL_REG_IDS else "experimental",
        }
        if dry_run:
            return {**preview, "would_add": True, "dry_run": True}
        tool = self._safe_call(comp, "AddTool", reg_id, float(x), float(y))
        if tool is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add Fusion tool: {reg_id}")
        if self._safe_call(tool, "SetAttrs", {"TOOLS_Name": tool_name}) is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to name Fusion tool: {tool_name}")
        summary, _ = self._resolve_tool(comp, tool_name)
        if summary.get("reg_id") != reg_id:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Fusion tool read-back mismatch: {tool_name}")
        return {**preview, "tool": summary, "added": True, "dry_run": False}

    def tool_remove(
        self,
        tool_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        summary, tool = self._resolve_tool(comp, tool_name)
        context = {**self._fusion_context(timeline, item, index, name), "tool": summary}
        if dry_run:
            return {**context, "would_remove": True, "dry_run": True}
        if not callable(getattr(comp, "DeleteTool", None)):
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "This Resolve build does not expose Comp.DeleteTool; no alternate destructive fallback is used",
            )
        if self._safe_call(comp, "DeleteTool", tool) is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to remove Fusion tool: {tool_name}")
        if any(record["name"] == tool_name for record, _ in self._tool_records(comp)):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Fusion tool remained after delete: {tool_name}")
        return {**context, "removed": True, "dry_run": False}

    def tool_rename(
        self,
        tool_name: str,
        new_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        new_name = self._validate_text(new_name, "new_name")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        summary, tool = self._resolve_tool(comp, tool_name)
        existing = [record["name"] for record, _ in self._tool_records(comp)]
        if new_name in existing and new_name != tool_name:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion tool already exists: {new_name}")
        context = {**self._fusion_context(timeline, item, index, name), "before": summary, "new_name": new_name}
        if dry_run:
            return {**context, "would_rename": True, "dry_run": True}
        if self._safe_call(tool, "SetAttrs", {"TOOLS_Name": new_name}) is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename Fusion tool: {tool_name}")
        after, _ = self._resolve_tool(comp, new_name)
        return {**context, "after": after, "renamed": True, "dry_run": False}

    def tool_layout_set(
        self,
        positions: Mapping[str, Sequence[float]],
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        """Set exact FlowView positions for existing Tools in one Undo group.

        Fusion's serialized ``ViewInfo.Pos`` and runtime ``FlowView.SetPos``
        use different coordinate scales. This primitive deliberately accepts
        runtime FlowView grid coordinates and never imports a Comp or creates
        a timeline item as a side effect.
        """

        if not isinstance(positions, Mapping) or not positions:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "positions must be a non-empty Tool-name mapping",
            )
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        records = {summary["name"]: tool for summary, tool in self._tool_records(comp)}
        normalized: dict[str, list[float]] = {}
        for tool_name, raw in positions.items():
            exact_name = self._validate_text(tool_name, "tool_name")
            if exact_name not in records:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Fusion tool not found: {exact_name}",
                )
            if (
                isinstance(raw, (str, bytes))
                or not isinstance(raw, Sequence)
                or len(raw) != 2
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                    for value in raw
                )
            ):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"FlowView position for {exact_name} must be two finite numbers",
                )
            normalized[exact_name] = [float(raw[0]), float(raw[1])]

        frame = getattr(comp, "CurrentFrame", None)
        flow_view = getattr(frame, "FlowView", None) if frame is not None else None
        setter = getattr(flow_view, "SetPos", None) if flow_view is not None else None
        if not callable(setter):
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "This Resolve session does not expose CurrentFrame.FlowView.SetPos",
            )
        context = {
            **self._fusion_context(timeline, item, index, name),
            "positions": {key: normalized[key] for key in sorted(normalized)},
            "count": len(normalized),
            "coordinate_space": "flow_view_grid",
            "timeline_items_touched": False,
        }
        if dry_run:
            return {**context, "would_set": True, "dry_run": True}

        locked = False
        undo_started = False
        try:
            if callable(getattr(comp, "Lock", None)):
                comp.Lock()
                locked = True
            if callable(getattr(comp, "StartUndo", None)):
                comp.StartUndo("Freeland Fusion Layout Set")
                undo_started = True
            for tool_name in sorted(normalized):
                x, y = normalized[tool_name]
                result = setter(records[tool_name], x, y)
                if result is False:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Failed to set Fusion FlowView position: {tool_name}",
                    )
            if undo_started:
                comp.EndUndo(True)
                undo_started = False
        finally:
            if undo_started:
                comp.EndUndo(True)
            if locked:
                comp.Unlock()
        return {**context, "set": True, "dry_run": False}

    def output_list(
        self,
        tool_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        outputs = [summary for summary, _ in self._output_records(tool)]
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "outputs": outputs,
            "count": len(outputs),
        }

    def link_list(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        links = []
        for target_summary, target_tool in self._tool_records(comp):
            raw_inputs = self._safe_call(target_tool, "GetInputList")
            if not isinstance(raw_inputs, dict):
                continue
            for input_object in raw_inputs.values():
                if input_object is None or not self._attr_flag(input_object, "INPB_Connected"):
                    continue
                input_id = self._get_attr(input_object, "INPS_ID")
                if input_id in (None, ""):
                    continue
                output = self._safe_call(input_object, "GetConnectedOutput")
                if output is None:
                    continue
                output_summary = self._output_summary(output)
                source_tool = self._safe_call(output, "GetTool")
                source_name = self._get_attr(source_tool, "TOOLS_Name") if source_tool is not None else None
                source_reg_id = self._get_attr(source_tool, "TOOLS_RegID") if source_tool is not None else None
                if source_reg_id in self.VERIFIED_MODIFIERS | self.EXPERIMENTAL_MODIFIERS:
                    continue
                links.append(
                    {
                        "from": f"{source_name}.{output_summary['id']}" if source_name else None,
                        "to": f"{target_summary['name']}.{input_id}",
                        "source": {"tool": source_name, "output": output_summary},
                        "target": {"tool": target_summary["name"], "input": str(input_id)},
                    }
                )
        return {**self._fusion_context(timeline, item, index, name), "links": links, "count": len(links)}

    def link_connect(
        self,
        source: str,
        target_port: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        source_tool_name, source_output_id = self._split_port(source, "source")
        target_tool_name, target_input_id = self._split_port(target_port, "target")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        _, source_tool = self._resolve_tool(comp, source_tool_name)
        _, target_tool = self._resolve_tool(comp, target_tool_name)
        output_summary, output = self._resolve_output(source_tool, source_output_id)
        input_summary, input_object = self._resolve_input(target_tool, target_input_id)
        context = {
            **self._fusion_context(timeline, item, index, name),
            "from": f"{source_tool_name}.{output_summary['id']}",
            "to": f"{target_tool_name}.{input_summary['id']}",
        }
        if dry_run:
            return {**context, "would_connect": True, "dry_run": True}
        result = self._safe_call(target_tool, "ConnectInput", target_input_id, output)
        if result is False:
            # Some Resolve builds accept the source Tool for its main output.
            if output_summary.get("main") and self._safe_call(target_tool, "ConnectInput", target_input_id, source_tool) is not False:
                result = True
        if result is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to connect Fusion link: {source} -> {target_port}")
        read_back = self._safe_call(input_object, "GetConnectedOutput")
        if read_back is None and not self._attr_flag(input_object, "INPB_Connected"):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Fusion link did not read back: {target_port}")
        return {**context, "connected": True, "dry_run": False}

    def link_disconnect(
        self,
        target_port: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        target_tool_name, target_input_id = self._split_port(target_port, "target")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        _, target_tool = self._resolve_tool(comp, target_tool_name)
        input_summary, input_object = self._resolve_input(target_tool, target_input_id)
        if not input_summary["connected"] and self._safe_call(input_object, "GetConnectedOutput") is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion input is not connected: {target_port}")
        context = {**self._fusion_context(timeline, item, index, name), "target": target_port}
        if dry_run:
            return {**context, "would_disconnect": True, "dry_run": True}
        method = getattr(target_tool, "DisconnectInput", None)
        result = method(target_input_id) if callable(method) else self._safe_call(target_tool, "ConnectInput", target_input_id, None)
        if result is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to disconnect Fusion input: {target_port}")
        if self._safe_call(input_object, "GetConnectedOutput") is not None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Fusion input remained connected: {target_port}")
        return {**context, "disconnected": True, "dry_run": False}

    def input_list(
        self,
        tool_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        tool_summary, tool = self._resolve_tool(self._fusion_comp(item, index, name), tool_name)
        inputs = [record[0] for record in self._input_records(tool)]
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "inputs": inputs,
            "count": len(inputs),
        }

    def input_get(
        self,
        tool_name: str,
        input_id: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        tool_summary, tool = self._resolve_tool(self._fusion_comp(item, index, name), tool_name)
        input_summary, _ = self._resolve_input(tool, input_id)
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "input": input_summary,
        }

    def input_set(
        self,
        tool_name: str,
        input_id: str,
        value: Any,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        comp = self._fusion_comp(item, index, name)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        write = self._set_tool_input(tool_summary, tool, input_id, value, dry_run)
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            **write,
        }

    def modifier_list(
        self,
        tool_name: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        modifiers = []
        for input_summary, input_object in self._input_records(tool):
            modifier = self._modifier_tool(input_object)
            if modifier is None:
                continue
            reg_id = self._get_attr(modifier, "TOOLS_RegID")
            modifier_name = self._get_attr(modifier, "TOOLS_Name")
            modifiers.append(
                {
                    "input": input_summary["id"],
                    "name": modifier_name,
                    "reg_id": reg_id,
                    "status": "supported" if reg_id in self.VERIFIED_MODIFIERS else "experimental",
                }
            )
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "modifiers": modifiers,
            "count": len(modifiers),
        }

    def modifier_add(
        self,
        tool_name: str,
        input_id: str,
        modifier_type: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        modifier_type = self._validate_text(modifier_type, "modifier_type")
        if modifier_type not in self.VERIFIED_MODIFIERS | self.EXPERIMENTAL_MODIFIERS:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"Fusion modifier is not verified: {modifier_type}",
                {
                    "verified": sorted(self.VERIFIED_MODIFIERS),
                    "experimental": sorted(self.EXPERIMENTAL_MODIFIERS),
                },
            )
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        input_summary, input_object = self._resolve_input(tool, input_id)
        if self._modifier_tool(input_object) is not None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion input already has a Modifier: {tool_name}.{input_id}")
        context = {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "input": input_summary["id"],
            "modifier_type": modifier_type,
        }
        if dry_run:
            return {**context, "would_add": True, "dry_run": True}
        if self._safe_call(tool, "AddModifier", input_id, modifier_type) is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add {modifier_type}: {tool_name}.{input_id}")
        _, refreshed = self._resolve_input(tool, input_id)
        modifier = self._modifier_tool(refreshed)
        if modifier is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Modifier did not read back: {tool_name}.{input_id}")
        actual = self._get_attr(modifier, "TOOLS_RegID")
        if actual not in (None, modifier_type):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Modifier type read-back mismatch: {actual}")
        return {**context, "modifier_name": self._get_attr(modifier, "TOOLS_Name"), "added": True, "dry_run": False}

    def modifier_remove(
        self,
        tool_name: str,
        input_id: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        modifier = self._modifier_tool(input_object)
        if modifier is None:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion Modifier not found: {tool_name}.{input_id}")
        context = {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "input": input_id,
            "modifier": self._get_attr(modifier, "TOOLS_RegID"),
        }
        if dry_run:
            return {**context, "would_remove": True, "dry_run": True}
        method = getattr(tool, "RemoveModifier", None)
        removal_method = "Tool.RemoveModifier" if callable(method) else "Comp.DeleteTool"
        removed = method(input_id) if callable(method) else self._safe_call(comp, "DeleteTool", modifier)

        # Resolve 21 can expose Tool.RemoveModifier and return a non-false value
        # while leaving the Modifier connected.  Re-resolve the exact candidate
        # target before deciding whether the write succeeded; a stale Tool/Input
        # proxy is not acceptable removal evidence.
        _, _, _, _, refreshed_comp = self._comp_target(comp_index, comp_name, target)
        _, refreshed_tool = self._resolve_tool(refreshed_comp, tool_name)
        _, refreshed_input = self._resolve_input(refreshed_tool, input_id)
        remaining_modifier = self._modifier_tool(refreshed_input)

        if remaining_modifier is not None and callable(method):
            # This fallback is used only after exact readback proves that the
            # candidate-local RemoveModifier call was a no-op.  Delete the same
            # Modifier object, then reacquire every proxy and verify zero residue.
            removal_method = "Tool.RemoveModifier+Comp.DeleteTool"
            deleted = self._safe_call(refreshed_comp, "DeleteTool", remaining_modifier)
            _, _, _, _, refreshed_comp = self._comp_target(comp_index, comp_name, target)
            _, refreshed_tool = self._resolve_tool(refreshed_comp, tool_name)
            _, refreshed_input = self._resolve_input(refreshed_tool, input_id)
            remaining_modifier = self._modifier_tool(refreshed_input)

        if remaining_modifier is not None:
            # Resolve 21 may also refuse DeleteTool while the exact target
            # Input is still wired to the Modifier.  DisconnectInput is the
            # same documented connection primitive used by link_disconnect;
            # it is applied only to the isolated candidate after both normal
            # removal paths have been proved no-ops.  Delete the now-detached
            # Modifier object and reacquire the target for final verification.
            removal_method = f"{removal_method}+Tool.DisconnectInput+Comp.DeleteTool"
            disconnect = getattr(refreshed_tool, "DisconnectInput", None)
            disconnected = (
                disconnect(input_id)
                if callable(disconnect)
                else self._safe_call(refreshed_tool, "ConnectInput", input_id, None)
            )
            if disconnected is False:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to disconnect Modifier: {tool_name}.{input_id}",
                )
            if self._safe_call(refreshed_input, "GetConnectedOutput") is not None:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Modifier input remained connected: {tool_name}.{input_id}",
                )
            if self._safe_call(refreshed_comp, "DeleteTool", remaining_modifier) is False:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to delete detached Modifier: {tool_name}.{input_id}",
                )
            _, _, _, _, refreshed_comp = self._comp_target(comp_index, comp_name, target)
            _, refreshed_tool = self._resolve_tool(refreshed_comp, tool_name)
            _, refreshed_input = self._resolve_input(refreshed_tool, input_id)
            remaining_modifier = self._modifier_tool(refreshed_input)

        if removed is False and remaining_modifier is not None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to remove Modifier: {tool_name}.{input_id}")
        if remaining_modifier is not None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Modifier remained after removal: {tool_name}.{input_id}")
        return {**context, "removed": True, "removal_method": removal_method, "dry_run": False}

    def keyframe_list(
        self,
        tool_name: str,
        input_id: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        input_summary, input_object = self._resolve_input(tool, input_id)
        keys = self._keyframe_records(input_object)
        return {
            **self._fusion_context(timeline, item, index, name),
            "tool": tool_summary,
            "input": input_summary,
            "keyframes": keys,
            "count": len(keys),
        }

    def keyframe_get(
        self,
        tool_name: str,
        input_id: str,
        frame: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        result = self.keyframe_list(tool_name, input_id, comp_index, comp_name, **target)
        frame = int(frame)
        for keyframe in result["keyframes"]:
            if keyframe["frame"] == frame:
                return {**{key: value for key, value in result.items() if key not in {"keyframes", "count"}}, "keyframe": keyframe}
        raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion keyframe not found: {tool_name}.{input_id}@{frame}")

    def keyframe_set(
        self,
        tool_name: str,
        input_id: str,
        keys: list[dict[str, Any]],
        modifier_type: str | None = None,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        if not isinstance(keys, list) or not keys:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "keys must be a non-empty JSON array")
        normalized = []
        frames = set()
        for index, key in enumerate(keys):
            if not isinstance(key, dict) or "frame" not in key or "value" not in key:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"keys[{index}] requires frame and value")
            frame = int(key["frame"])
            if frame in frames:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate keyframe: {frame}")
            frames.add(frame)
            normalized.append({"frame": frame, "value": self._json_value(key["value"], f"keys[{index}].value")})
        normalized.sort(key=lambda key: key["frame"])
        timeline, item, comp_index_value, comp_name_value, comp = self._comp_target(comp_index, comp_name, target)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        input_summary, input_object = self._resolve_input(tool, input_id)
        existing_modifier = self._modifier_tool(input_object)
        inferred = "Path" if isinstance(normalized[0]["value"], (dict, list)) else "BezierSpline"
        requested_modifier = modifier_type or inferred
        if requested_modifier not in {"BezierSpline", "Path"}:
            raise DavinciError(ErrorCode.UNSUPPORTED_OPERATION, f"Unsupported keyframe Modifier: {requested_modifier}")
        context = {
            **self._fusion_context(timeline, item, comp_index_value, comp_name_value),
            "tool": tool_summary,
            "input": input_summary["id"],
            "modifier_type": requested_modifier,
            "keys": normalized,
        }
        if dry_run:
            return {**context, "would_set": True, "dry_run": True}
        if existing_modifier is None:
            if self._safe_call(tool, "AddModifier", input_id, requested_modifier) is False:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add {requested_modifier}: {tool_name}.{input_id}")
            _, input_object = self._resolve_input(tool, input_id)
        for key in normalized:
            try:
                input_object[key["frame"]] = self._resolve_write_value(
                    {"data_type": "Point" if requested_modifier == "Path" else "Number"},
                    key["value"],
                )
            except Exception as exc:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to write keyframe {tool_name}.{input_id}@{key['frame']}",
                ) from exc
        read_back = self._keyframe_records(input_object)
        read_frames = {key["frame"] for key in read_back}
        missing = sorted(frames - read_frames)
        if missing:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Keyframe read-back failed", {"missing_frames": missing})
        return {**context, "keyframes": read_back, "set": True, "dry_run": False}

    def keyframe_delete(
        self,
        tool_name: str,
        input_id: str,
        frame: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        _, tool = self._resolve_tool(comp, tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        frame = int(frame)
        before = {key["frame"] for key in self._keyframe_records(input_object)}
        if frame not in before:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion keyframe not found: {tool_name}.{input_id}@{frame}")
        context = {**self._fusion_context(timeline, item, index, name), "target": f"{tool_name}.{input_id}", "frame": frame}
        if dry_run:
            return {**context, "would_delete": True, "dry_run": True}
        try:
            input_object[frame] = None
        except Exception as exc:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete keyframe at {frame}") from exc
        after = {key["frame"] for key in self._keyframe_records(input_object)}
        if frame in after:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Keyframe remained after delete: {frame}")
        return {**context, "deleted": True, "dry_run": False}

    def spline_inspect(self, tool_name: str, input_id: str, **kwargs: Any) -> dict:
        result = self.keyframe_list(tool_name, input_id, **kwargs)
        modifier = None
        timeline, item = self._target(**self._extract_target(kwargs))
        index, name = self._resolve_comp_selector(item, kwargs.get("comp_index"), kwargs.get("comp_name"))
        _, tool = self._resolve_tool(self._fusion_comp(item, index, name), tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        modifier_tool = self._modifier_tool(input_object)
        if modifier_tool is not None:
            modifier = {
                "name": self._get_attr(modifier_tool, "TOOLS_Name"),
                "reg_id": self._get_attr(modifier_tool, "TOOLS_RegID"),
                "get_keyframes_available": callable(getattr(modifier_tool, "GetKeyFrames", None)),
                "set_keyframes_available": callable(getattr(modifier_tool, "SetKeyFrames", None)),
            }
        return {**result, "modifier": modifier, "sparse": True}

    def spline_set_key(self, tool_name: str, input_id: str, frame: int, value: Any, **kwargs: Any) -> dict:
        return self.keyframe_set(tool_name, input_id, [{"frame": frame, "value": value}], **kwargs)

    def spline_set_handle(
        self,
        tool_name: str,
        input_id: str,
        frame: int,
        side: str,
        handle: dict[str, Any],
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        side = side.upper()
        if side not in {"LH", "RH"}:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "side must be LH or RH")
        if not isinstance(handle, dict) or not {"frame", "value"}.issubset(handle):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "handle requires frame and value")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        _, tool = self._resolve_tool(comp, tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        modifier = self._modifier_tool(input_object)
        if modifier is None:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion spline not found: {tool_name}.{input_id}")
        keyframes = self._safe_call(modifier, "GetKeyFrames")
        if not isinstance(keyframes, dict) or int(frame) not in {int(key) for key in keyframes}:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion keyframe not found: {tool_name}.{input_id}@{frame}")
        context = {
            **self._fusion_context(timeline, item, index, name),
            "target": f"{tool_name}.{input_id}",
            "frame": int(frame),
            "side": side,
            "handle": handle,
        }
        if dry_run:
            return {**context, "would_set": True, "dry_run": True}
        setter = getattr(modifier, "SetKeyFrames", None)
        if not callable(setter):
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "This Resolve build cannot write spline handles; dense fallback is forbidden",
            )
        actual_key = next(key for key in keyframes if int(key) == int(frame))
        record = keyframes[actual_key]
        if not isinstance(record, dict):
            record = {"Value": record}
        record[side] = {1: float(handle["frame"]), 2: point_to_fusion(handle["value"])}
        self._clear_linear_flag(record)
        keyframes[actual_key] = record
        if setter(keyframes, True) is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to write Fusion spline handles")
        read_back = self._safe_call(modifier, "GetKeyFrames")
        read_record = read_back.get(actual_key) if isinstance(read_back, dict) else None
        if not isinstance(read_record, dict) or side not in read_record:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Spline handle did not read back")
        return {**context, "set": True, "read_back": self._json_optional(read_record[side]), "dry_run": False}

    def stretcher_add(self, tool_name: str, input_id: str, **kwargs: Any) -> dict:
        return self.modifier_add(tool_name, input_id, "KeyStretcherMod", **kwargs)

    def stretcher_get(self, tool_name: str, input_id: str, **kwargs: Any) -> dict:
        result = self.modifier_list(tool_name, **kwargs)
        for modifier in result["modifiers"]:
            if modifier["input"] == input_id and modifier["reg_id"] == "KeyStretcherMod":
                return {**{key: value for key, value in result.items() if key not in {"modifiers", "count"}}, "stretcher": modifier}
        raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"KeyStretcherMod not found: {tool_name}.{input_id}")

    def stretcher_set(
        self,
        tool_name: str,
        input_id: str,
        stretch_start: int,
        stretch_end: int,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        if int(stretch_end) <= int(stretch_start):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "stretch_end must be after stretch_start")
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        _, tool = self._resolve_tool(comp, tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        modifier = self._modifier_tool(input_object)
        if modifier is None or self._get_attr(modifier, "TOOLS_RegID") != "KeyStretcherMod":
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"KeyStretcherMod not found: {tool_name}.{input_id}")
        context = {
            **self._fusion_context(timeline, item, index, name),
            "target": f"{tool_name}.{input_id}",
            "stretch_start": int(stretch_start),
            "stretch_end": int(stretch_end),
        }
        if dry_run:
            return {**context, "would_set": True, "dry_run": True}
        for key, value in (("StretchStart", int(stretch_start)), ("StretchEnd", int(stretch_end))):
            if self._safe_call(modifier, "SetInput", key, value) is False:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set KeyStretcherMod.{key}")
            if self._safe_call(modifier, "GetInput", key) != value:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"KeyStretcherMod.{key} did not read back")
        return {**context, "set": True, "dry_run": False}

    def stretcher_remove(self, tool_name: str, input_id: str, **kwargs: Any) -> dict:
        self.stretcher_get(tool_name, input_id, **{key: value for key, value in kwargs.items() if key != "dry_run"})
        return self.modifier_remove(tool_name, input_id, **kwargs)

    def animation_inspect(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        tools = []
        motions = []
        for tool_summary, tool in self._tool_records(comp):
            tools.append(tool_summary)
            raw_inputs = self._safe_call(tool, "GetInputList")
            if not isinstance(raw_inputs, dict):
                continue
            for input_object in raw_inputs.values():
                if input_object is None:
                    continue
                if not self._attr_flag(input_object, "INPB_Animated") and not self._attr_flag(input_object, "INPB_Connected"):
                    continue
                input_id = self._get_attr(input_object, "INPS_ID")
                if input_id in (None, ""):
                    continue
                modifier = self._modifier_tool(input_object)
                if modifier is None:
                    continue
                modifier_reg_id = self._get_attr(modifier, "TOOLS_RegID")
                path_geometry = None
                temporal_source = f"{tool_summary['name']}.{input_id}"
                if modifier_reg_id == "Path":
                    geometry_points = self._keyframe_records(input_object)
                    try:
                        _, displacement_input = self._resolve_input(modifier, "Displacement")
                    except DavinciError:
                        keys = []
                    else:
                        keys = self._keyframe_records(displacement_input)
                    path_geometry = {
                        "point_count": len(geometry_points),
                        "points": geometry_points,
                        "temporal": False,
                    }
                    temporal_source = f"{self._get_attr(modifier, 'TOOLS_Name')}.Displacement"
                elif modifier_reg_id == "KeyStretcherMod":
                    # Resolve exposes StretchStart/StretchEnd/key-range control
                    # records through the connected target Input.  Those are
                    # configuration values, not timeline keyframes.  The real
                    # sparse animation lives on KeyStretcherMod.Keyframes.
                    try:
                        _, keyframes_input = self._resolve_input(modifier, "Keyframes")
                    except DavinciError:
                        keys = []
                    else:
                        keys = self._keyframe_records(keyframes_input)
                    temporal_source = (
                        f"{self._get_attr(modifier, 'TOOLS_Name')}.Keyframes"
                    )
                else:
                    keys = self._keyframe_records(input_object)
                motion = {
                    "target": f"{tool_summary['name']}.{input_id}",
                    "modifier": modifier_reg_id,
                    "keyframes": keys,
                    "keyframe_count": len(keys),
                    "temporal_source": temporal_source,
                    "dense": any(
                        right["frame"] - left["frame"] <= 1
                        for left, right in zip(keys, keys[1:])
                    ),
                }
                if path_geometry is not None:
                    motion["path_geometry"] = path_geometry
                motions.append(motion)
        links = self.link_list(comp_index, comp_name, **target)["links"]
        warnings = []
        comp_attrs = self._safe_call(comp, "GetAttrs")
        if not isinstance(comp_attrs, dict):
            comp_attrs = {}
        comp_start = int(comp_attrs.get("COMPN_GlobalStart", 0) or 0)
        comp_end = int(comp_attrs.get("COMPN_GlobalEnd", 0) or 0)
        for motion in motions:
            if motion["dense"]:
                warnings.append({"code": "KEYFRAMES_TOO_DENSE", "target": motion["target"]})
            outside = [
                key["frame"]
                for key in motion["keyframes"]
                if key["frame"] < comp_start or key["frame"] > comp_end
            ]
            if outside:
                warnings.append(
                    {"code": "KEYFRAME_OUT_OF_RANGE", "target": motion["target"], "frames": outside}
                )
        linked_tools = {link["from"].split(".", 1)[0] for link in links if link.get("from")}
        for tool in tools:
            if tool["reg_id"] in self.VERIFIED_MODIFIERS | self.EXPERIMENTAL_MODIFIERS:
                continue
            if tool["reg_id"] != "MediaOut" and tool["name"] not in linked_tools:
                warnings.append({"code": "UNCONNECTED_OUTPUT", "tool": tool["name"]})
        return {
            **self._fusion_context(timeline, item, index, name),
            "tools": tools,
            "links": links,
            "motions": motions,
            "phase_timeline": {
                "unclassified": [
                    {
                        "target": motion["target"],
                        "start_frame": motion["keyframes"][0]["frame"] if motion["keyframes"] else None,
                        "end_frame": motion["keyframes"][-1]["frame"] if motion["keyframes"] else None,
                    }
                    for motion in motions
                ],
                "note": "Native Fusion curves do not persist Motion Spec phase IDs; use animation_map(plan) for build/breathe/resolve labels.",
            },
            "comp_range": {"start_frame": comp_start, "end_frame": comp_end},
            "warnings": warnings,
            "unsupported": [],
            "experimental": ["spline.handle.read-back"] if motions else [],
        }

    def motion_environment(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        timeline_summary = self._timeline_summary(timeline)
        fps_value = timeline_summary.get("frame_rate") or 25
        try:
            fps = float(fps_value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Invalid target timeline FPS: {fps_value}") from exc
        attrs = self._safe_call(comp, "GetAttrs")
        if not isinstance(attrs, dict):
            attrs = {}
        duration = self._item_summary(item).get("duration")
        comp_start = int(attrs.get("COMPN_GlobalStart", 0) or 0)
        comp_end = int(attrs.get("COMPN_GlobalEnd", (int(duration) - 1 if duration else 0)) or 0)
        return {
            **self._fusion_context(timeline, item, index, name),
            "fps": fps,
            "comp_start": comp_start,
            "comp_end": comp_end,
            "tools": None,
            "tools_deferred_to_plan": True,
            # Existing links are inspected by the explicit animation inspector.
            # Planning only needs stable Tool identities; scanning every Fusion
            # input here makes dry-run latency proportional to every hidden port.
            "links": None,
            "links_deferred_to_inspector": True,
        }

    def motion_shadow_environment(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        request_id: str | None = None,
        settle_seconds: float = 0.25,
        **target: Any,
    ) -> dict:
        """Resolve timing and an exact Comp name without opening a Fusion Comp proxy.

        This is the production environment lookup for the Shadow Comp backend.
        It deliberately stays on the documented TimelineItem surface; querying
        the live Fusion graph is both unnecessary and a known hang boundary.
        """

        return self.motion_shadow_target(
            comp_index,
            comp_name,
            request_id=request_id,
            settle_seconds=settle_seconds,
            **target,
        ).environment

    def motion_shadow_target(
        self,
        comp_index: int | None = None,
        comp_name: str | None = None,
        request_id: str | None = None,
        settle_seconds: float = 0.25,
        allow_provisioned_loader_skeleton: bool = False,
        **target: Any,
    ) -> ShadowMotionTarget:
        """Resolve one reusable Shadow target without opening the Fusion graph."""

        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        request = request_id or f"motion-{uuid.uuid4().hex[:12]}"
        if settle_seconds < 0 or settle_seconds > 10:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "settle_seconds must be between 0 and 10")
        try:
            with tempfile.TemporaryDirectory(prefix="freeland-fusion-snapshot-") as directory:
                source_path = Path(directory) / "source.comp"
                if self._safe_call(item, "ExportFusionComp", str(source_path), index) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Failed to export source Fusion composition: {name}",
                    )
                self._wait_for_export_file(source_path, settle_seconds=settle_seconds)
                snapshot = CompSnapshot.create(name, request, source_path.read_text(encoding="utf-8"))
            comp_start, comp_end = read_comp_range(snapshot.text)
        except CompFormatError as exc:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"Shadow Comp snapshot validation refused this composition: {exc}",
                {"backend": "shadow", "source_comp": name},
            ) from exc
        timeline_summary = self._timeline_summary(timeline)
        item_summary = self._item_summary(item)
        resolve = getattr(self.adapter, "resolve", None)
        resolve_version = self._safe_call(resolve, "GetVersionString") or self._safe_call(
            resolve,
            "GetVersion",
        )
        raw_item_duration = item_summary.get("duration")
        try:
            numeric_item_duration = float(raw_item_duration)
            if not math.isfinite(numeric_item_duration) or not numeric_item_duration.is_integer():
                raise ValueError("duration must be a finite integer frame count")
            item_duration = int(numeric_item_duration)
        except (TypeError, ValueError) as exc:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "TimelineItem.GetDuration did not return an integer frame duration",
                {"duration": raw_item_duration},
            ) from exc
        comp_duration = comp_end - comp_start + 1
        provisioned_range_adjusted = False
        if (
            allow_provisioned_loader_skeleton
            and comp_duration == item_duration + 1
        ):
            # Resolve 21 exports a freshly media-provisioned Comp with a
            # source-inclusive GlobalEnd, while both the Edit item and
            # RenderRange use the requested exclusive-end duration.
            comp_end = comp_start + item_duration - 1
            comp_duration = item_duration
            provisioned_range_adjusted = True
        if item_duration != comp_duration:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Timeline item duration and exported Fusion GlobalRange do not match",
                {
                    "reason": "DURATION_MISMATCH",
                    "timeline_item_frames": item_duration,
                    "fusion_global_range": [comp_start, comp_end],
                    "fusion_frames": comp_duration,
                    "resolution": "Create or trim the timeline item before generating or applying Fusion nodes",
                },
            )
        fps_value = timeline_summary.get("frame_rate") or 25
        try:
            fps = float(fps_value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Invalid target timeline FPS: {fps_value}") from exc
        environment = {
            "timeline": timeline_summary,
            "item": item_summary,
            "comp": {"index": index, "name": name},
            "fps": fps,
            "comp_start": comp_start,
            "comp_end": comp_end,
            "backend": "shadow",
            "request_id": request,
            "resolve_version": resolve_version,
            "fusion_proxy_opened": False,
            "range_source": (
                "provisioned_item.exclusive_end"
                if provisioned_range_adjusted
                else "exported_comp.GlobalRange"
            ),
            "source_content_sha256": snapshot.content_sha256,
            "source_stable_sha256": source_stable_sha256(snapshot.text),
            "duration_frames": comp_duration,
            "duration_verified": True,
        }
        return ShadowMotionTarget(timeline, item, index, name, snapshot, environment)

    def motion_check_shadow(
        self,
        plan: dict[str, Any],
        mode: str,
        *,
        request_id: str,
        settle_seconds: float = 0.25,
        resolved_target: ShadowMotionTarget | None = None,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict[str, Any]:
        """Resolve, export, and plan one Shadow candidate without mutation.

        This is the connected-check backend. It intentionally never opens the
        live Fusion Comp proxy: TimelineItem export plus the restricted local
        serializer are sufficient to validate target duration and candidate
        structure. Runtime method presence is not treated as production proof.
        """

        resolved = resolved_target or self.motion_shadow_target(
            comp_index,
            comp_name,
            request_id=request_id,
            settle_seconds=settle_seconds,
            **target,
        )
        preview = self.motion_apply_shadow(
            plan,
            mode,
            request_id=request_id,
            settle_seconds=settle_seconds,
            resolved_target=resolved,
            comp_index=comp_index,
            comp_name=comp_name,
            dry_run=True,
            **target,
        )
        if preview.get("source_write_performed"):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Read-only Shadow check unexpectedly reported a source write",
                {"request_id": request_id, "backend": "shadow"},
            )
        requirements = list(plan.get("capability_requirements", []))
        requirement_results = [
            self._shadow_requirement_result(requirement) for requirement in requirements
        ]
        resolve = getattr(self.adapter, "resolve", None)
        version = self._safe_call(resolve, "GetVersionString") or self._safe_call(
            resolve, "GetVersion"
        )
        return {
            "request_id": request_id,
            "environment": resolved.environment,
            "capability_profile": {
                "resolve_version": version,
                "runtime_mode": "remote_python_shadow_read_only",
                "inspected_at": datetime.now(timezone.utc).isoformat(),
                "mutation_performed": False,
                "fusion_proxy_opened": False,
                "source_content_sha256": resolved.snapshot.content_sha256,
                "production_evidence": "live_probe_pending",
                "allowed_backends": ["shadow"],
            },
            "requirement_results": requirement_results,
            "shadow_preview": preview,
        }

    def probe_preflight(
        self,
        *,
        project_name: str,
        timeline_name: str,
        probe_ids: list[str],
        request_id: str,
        timeout_seconds: float,
        settle_seconds: float = 0.5,
        comp_index: int | None = None,
        comp_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        item_id: str | None = None,
        render_output_dir: str | None = None,
    ) -> dict[str, Any]:
        """Fail-closed admission check for future mutating Fusion probes."""

        selected = validate_probe_selection(probe_ids)
        isolation_prefix = "Freeland Fusion Probe"
        if not project_name.startswith(isolation_prefix) or not timeline_name.startswith(
            isolation_prefix
        ):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion mutation probes require dedicated project and timeline names",
                {
                    "required_prefix": isolation_prefix,
                    "project_name": project_name,
                    "timeline_name": timeline_name,
                },
            )
        if "hero-candidate-render" in selected:
            if render_output_dir is None:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "hero-candidate-render requires an explicit render_output_dir",
                )
            render_directory = Path(render_output_dir).expanduser()
            if render_directory.is_symlink() or not render_directory.is_dir():
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Hero candidate probe output directory must exist and must not be a symlink",
                    {"render_output_dir": str(render_directory)},
                )
        if track_type != "video":
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Fusion probes require a video item")
        if (item_index is None) == (item_id is None):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion probe target requires exactly one of item_index or item_id",
            )
        if (comp_index is None) == (comp_name is None):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion probe target requires exactly one of comp_index or comp_name",
            )
        project = self.adapter.current_project()
        actual_project = self._safe_call(project, "GetName")
        if actual_project != project_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "The open Resolve project does not match the explicit probe project",
                {"expected": project_name, "actual": actual_project},
            )
        resolved = self.motion_shadow_target(
            comp_index,
            comp_name,
            request_id=request_id,
            settle_seconds=settle_seconds,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            item_id=item_id,
            current=False,
        )
        comp_names = self._comp_names(resolved.item)
        if comp_names != [resolved.comp_name]:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fusion probe item must contain exactly the selected source Comp",
                {
                    "selected": resolved.comp_name,
                    "comps": comp_names,
                    "resolution": "Use a fresh isolated probe item and remove stale candidates before running probes.",
                },
            )
        actual_timeline = resolved.environment["timeline"].get("name")
        if actual_timeline != timeline_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Resolved timeline does not match the explicit probe timeline",
                {"expected": timeline_name, "actual": actual_timeline},
            )
        resolve = getattr(self.adapter, "resolve", None)
        version = self._safe_call(resolve, "GetVersionString") or self._safe_call(
            resolve, "GetVersion"
        )
        target_summary = {
            "project_name": project_name,
            "timeline_name": timeline_name,
            "track_type": track_type,
            "track_index": track_index,
            "item": resolved.environment["item"],
            "comp": resolved.environment["comp"],
            "global_range": [
                resolved.environment["comp_start"],
                resolved.environment["comp_end"],
            ],
            "source_content_sha256": resolved.snapshot.content_sha256,
            "source_stable_sha256": source_stable_sha256(resolved.snapshot.text),
            "render_output_dir": (
                str(Path(render_output_dir).expanduser().resolve())
                if render_output_dir is not None
                else None
            ),
        }
        return {
            "operation": "fusion.probe.preflight",
            "status": "ready",
            "request_id": request_id,
            "mutation_performed": False,
            "fusion_proxy_opened": False,
            "isolation_verified": True,
            "resolve_version": version,
            "target": target_summary,
            "probes": probe_plan(selected),
            "evidence_template": build_probe_evidence_template(
                request_id=request_id,
                timeout_seconds=timeout_seconds,
                resolve_version=version,
                target=target_summary,
                probe_ids=selected,
            ),
        }

    def probe_run(
        self,
        *,
        project_name: str,
        timeline_name: str,
        probe_ids: list[str],
        request_id: str,
        timeout_seconds: float,
        allow_mutation: bool = False,
        supervised: bool = False,
        settle_seconds: float = 0.5,
        comp_index: int | None = None,
        comp_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        item_id: str | None = None,
        render_output_dir: str | None = None,
    ) -> dict[str, Any]:
        """Run allowlisted probes serially and restore the single source Comp."""

        selected = validate_probe_selection(probe_ids)
        preflight = self.probe_preflight(
            project_name=project_name,
            timeline_name=timeline_name,
            probe_ids=selected,
            request_id=request_id,
            timeout_seconds=timeout_seconds,
            settle_seconds=settle_seconds,
            comp_index=comp_index,
            comp_name=comp_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            item_id=item_id,
            render_output_dir=render_output_dir,
        )
        unsupported = [probe_id for probe_id in selected if probe_id not in RUNNABLE_PROBES]
        if unsupported:
            return {
                "operation": "fusion.probe.run",
                "status": "capability_unverified",
                "request_id": request_id,
                "supervised": supervised,
                "mutation_performed": False,
                "preflight": preflight,
                "unsupported": [
                    {
                        "probe_id": probe_id,
                        "capabilities": PROBE_DEFINITIONS[probe_id]["capabilities"],
                        "status": "capability_unverified",
                        "reason": "No deterministic serializer/readback contract exists for this probe.",
                        "fallback": None,
                    }
                    for probe_id in unsupported
                ],
                "results": [],
            }
        if not allow_mutation:
            return {
                "operation": "fusion.probe.run",
                "status": "ready",
                "request_id": request_id,
                "supervised": supervised,
                "mutation_performed": False,
                "preflight": preflight,
                "probes": probe_plan(selected),
                "results": [],
                "next_step": "Rerun through ResolveSupervisor with the explicit allow-mutation flag.",
            }
        if not supervised:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Fusion mutation probes must run inside ResolveSupervisor",
                {"request_id": request_id, "allow_mutation": True},
            )

        target = {
            "timeline_name": timeline_name,
            "track_type": track_type,
            "track_index": track_index,
            "item_index": item_index,
            "item_id": item_id,
            "current": False,
        }
        source_name = str(preflight["target"]["comp"]["name"])
        initial_sha = str(preflight["target"]["source_content_sha256"])
        initial_stable_sha = str(preflight["target"]["source_stable_sha256"])
        resolve_version = preflight.get("resolve_version")
        results: list[dict[str, Any]] = []
        promoted: list[str] = []
        mutation_performed = False
        for index, probe_id in enumerate(selected, start=1):
            probe_request = self._probe_request_id(request_id, probe_id, index)
            evidence = build_probe_evidence_template(
                request_id=probe_request,
                timeout_seconds=timeout_seconds,
                resolve_version=resolve_version,
                target=preflight["target"],
                probe_ids=[probe_id],
            )
            evidence["runtime_mode"] = "remote_python_isolated_probe"
            resolved: ShadowMotionTarget | None = None
            candidate_name: str | None = None
            attempted = False
            try:
                actual_project = self._safe_call(self.adapter.current_project(), "GetName")
                if actual_project != project_name:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Resolve project changed during the probe run",
                        {"expected": project_name, "actual": actual_project},
                    )
                resolved = self.motion_shadow_target(
                    comp_index,
                    comp_name,
                    request_id=probe_request,
                    settle_seconds=settle_seconds,
                    **target,
                )
                current_stable_sha = source_stable_sha256(resolved.snapshot.text)
                if current_stable_sha != initial_stable_sha:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Probe source Comp changed before mutation",
                        {
                            "expected_sha256": initial_sha,
                            "actual_sha256": resolved.snapshot.content_sha256,
                            "expected_stable_sha256": initial_stable_sha,
                            "actual_stable_sha256": current_stable_sha,
                        },
                    )
                current_names = self._comp_names(resolved.item)
                if current_names != [source_name]:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Probe item changed after preflight",
                        {
                            "expected_comps": [source_name],
                            "actual_comps": current_names,
                            "mutation_performed": False,
                        },
                    )
                duration_frames = int(resolved.environment["duration_frames"])
                spec = probe_motion_spec(probe_id, duration_frames=duration_frames)
                plan = MotionCompiler(
                    float(resolved.environment["fps"]),
                    comp_start=int(resolved.environment["comp_start"]),
                    comp_end=int(resolved.environment["comp_end"]),
                ).compile(
                    spec,
                    mode="create",
                    spec_path=f"<fusion-probe:{probe_id}>",
                )
                preview = self.motion_apply_shadow(
                    plan,
                    "create",
                    request_id=probe_request,
                    settle_seconds=settle_seconds,
                    resolved_target=resolved,
                    comp_index=comp_index,
                    comp_name=comp_name,
                    dry_run=True,
                    allow_provisioned_loader_skeleton=True,
                    **target,
                )
                candidate_name = str(preview["candidate"]["name"])
                hero_renderer = None
                pixel_inspector = None
                if probe_id == "hero-candidate-render":
                    from freeland_davinci.motion_render import (
                        HeroFrameRenderer,
                        inspect_png_average_rgb,
                    )

                    hero_renderer = HeroFrameRenderer(self.adapter)
                    pixel_inspector = inspect_png_average_rgb
                    hero_renderer.render(
                        plan,
                        resolved,
                        project_name=project_name,
                        output_dir=str(render_output_dir),
                        request_id=probe_request,
                        allow_render=False,
                        supervised=supervised,
                        settle_seconds=settle_seconds,
                    )
                attempted = True
                mutation_performed = True
                applied = self.motion_apply_shadow(
                    plan,
                    "create",
                    request_id=probe_request,
                    settle_seconds=settle_seconds,
                    resolved_target=resolved,
                    comp_index=comp_index,
                    comp_name=comp_name,
                    dry_run=False,
                    allow_provisioned_loader_skeleton=True,
                    **target,
                )
                candidate_name = str(applied["loaded_comp"])
                if applied.get("reused_candidate"):
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Probe candidate unexpectedly existed before this probe",
                        {"candidate": candidate_name},
                    )
                hero_render = None
                anim_curves_discovery = None
                key_stretcher_runtime = None
                if probe_id == "hero-candidate-render":
                    hero_render = hero_renderer.render(
                        plan,
                        resolved,
                        project_name=project_name,
                        output_dir=str(render_output_dir),
                        request_id=probe_request,
                        allow_render=True,
                        supervised=supervised,
                        settle_seconds=settle_seconds,
                        active_comp_name=candidate_name,
                    )
                    pixel = pixel_inspector(hero_render["outputs"][0]["path"])
                    red, green, blue = pixel["rgb_normalized"]
                    red_dominant = red >= 0.6 and red - green >= 0.3 and red - blue >= 0.3
                    pixel["expected"] = {
                        "semantic": "red-dominant candidate sentinel",
                        "minimum_red": 0.6,
                        "minimum_red_channel_margin": 0.3,
                    }
                    pixel["passed"] = red_dominant
                    hero_render["pixel_probe"] = pixel
                    if not red_dominant:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Hero candidate render did not contain the red active-Comp sentinel",
                            {
                                "candidate": candidate_name,
                                "pixel_probe": pixel,
                                "outputs": hero_render["outputs"],
                            },
                        )
                elif probe_id == "anim-curves":
                    anim_curves_discovery = self._probe_discover_anim_curves(
                        resolved.item,
                        candidate_name,
                        tool_name="Probe_AnimSource",
                        input_id="TopLeftRed",
                    )
                elif probe_id == "key-stretcher":
                    key_stretcher_runtime = self._probe_key_stretcher_runtime(
                        candidate_name=candidate_name,
                        duration_frames=duration_frames,
                        target=target,
                    )
                cleanup = self._probe_restore_source(
                    resolved,
                    candidate_name,
                    initial_sha=initial_sha,
                    initial_stable_sha=initial_stable_sha,
                    request_id=self._probe_request_id(request_id, f"{probe_id}-cleanup", index),
                    settle_seconds=settle_seconds,
                    comp_index=comp_index,
                    comp_name=comp_name,
                    target=target,
                )
                capabilities = list(PROBE_DEFINITIONS[probe_id]["capabilities"])
                readback_result = dict(applied["verification"])
                if hero_render is not None:
                    readback_result["hero_render"] = hero_render
                if anim_curves_discovery is not None:
                    readback_result["anim_curves_discovery"] = anim_curves_discovery
                if key_stretcher_runtime is not None:
                    readback_result["key_stretcher_runtime"] = key_stretcher_runtime
                evidence.update(
                    {
                        "mutation_performed": True,
                        "status": "probe_passed",
                        "write_result": {
                            "candidate": applied["candidate"],
                            "loaded_comp": candidate_name,
                            "source_write_performed": applied["source_write_performed"],
                        },
                        "readback_result": readback_result,
                        "cleanup_result": cleanup,
                        "capabilities_promoted": capabilities,
                        "next_step": "Persist and review this version-bound evidence before changing the capability inventory.",
                    }
                )
                promoted.extend(capabilities)
                results.append({"probe_id": probe_id, "status": "probe_passed", "evidence": evidence})
            except BaseException as exc:
                cleanup = self._probe_failure_cleanup(
                    resolved,
                    source_name=source_name,
                    candidate_name=candidate_name,
                    initial_sha=initial_sha,
                    initial_stable_sha=initial_stable_sha,
                    request_id=self._probe_request_id(request_id, f"{probe_id}-failure", index),
                    settle_seconds=settle_seconds,
                    comp_index=comp_index,
                    comp_name=comp_name,
                    target=target,
                )
                clean = bool(cleanup.get("verified"))
                evidence.update(
                    {
                        "mutation_performed": attempted,
                        "status": "probe_failed" if clean else "unknown_state",
                        "write_result": {"candidate": candidate_name, "attempted": attempted},
                        "readback_result": None,
                        "cleanup_result": cleanup,
                        "error": self._probe_error(exc),
                        "capabilities_promoted": [],
                        "next_step": (
                            "Fix the probe failure, then rerun explicitly; do not auto-retry."
                            if clean
                            else "Inspect and clean the isolated probe item manually before any further Resolve command."
                        ),
                    }
                )
                results.append({"probe_id": probe_id, "status": evidence["status"], "evidence": evidence})
                return {
                    "operation": "fusion.probe.run",
                    "status": evidence["status"],
                    "request_id": request_id,
                    "supervised": True,
                    "mutation_performed": mutation_performed,
                    "preflight": preflight,
                    "results": results,
                    "capabilities_promoted": sorted(set(promoted)),
                    "stopped_after": probe_id,
                    "automatic_retry": False,
                }
        return {
            "operation": "fusion.probe.run",
            "status": "probe_passed",
            "request_id": request_id,
            "supervised": True,
            "mutation_performed": mutation_performed,
            "preflight": preflight,
            "results": results,
            "capabilities_promoted": sorted(set(promoted)),
            "automatic_retry": False,
        }

    def _probe_discover_anim_curves(
        self,
        item: Any,
        candidate_name: str,
        *,
        tool_name: str,
        input_id: str,
    ) -> dict[str, Any]:
        """Discover version-bound Anim Curves IDs without promoting a serializer."""

        names = self._comp_names(item)
        if candidate_name not in names:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Anim Curves discovery candidate is missing",
                {"candidate": candidate_name, "comps": names},
            )
        comp = self._fusion_comp(item, names.index(candidate_name) + 1, candidate_name)
        tool_summary, tool = self._resolve_tool(comp, tool_name)
        _, input_object = self._resolve_input(tool, input_id)
        if self._modifier_tool(input_object) is not None:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Anim Curves discovery target already has a Modifier",
                {"target": f"{tool_name}.{input_id}"},
            )

        requested_reg_id = "LUTLookup"
        if self._safe_call(tool, "AddModifier", input_id, requested_reg_id) is False:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Resolve rejected the official LUTLookup constructor as a Modifier",
                {
                    "target": f"{tool_name}.{input_id}",
                    "requested_reg_id": requested_reg_id,
                },
            )
        # Resolve may keep the pre-AddModifier Tool/Input proxy stale. Reload
        # the exact isolated candidate and reacquire both objects before
        # deciding whether LUTLookup connected successfully.
        comp = self._fusion_comp(item, names.index(candidate_name) + 1, candidate_name)
        _, tool = self._resolve_tool(comp, tool_name)
        _, refreshed = self._resolve_input(tool, input_id)
        modifier = self._modifier_tool(refreshed)
        discovery_path = "Input.GetConnectedOutput.GetTool"
        if modifier is None and self._attr_flag(refreshed, "INPB_Connected"):
            # Resolve 21 materializes LUTLookup and its LUTBezier child in the
            # candidate Tool list, but the connected Output proxy may not lead
            # back to its owning Tool. The candidate was verified to contain no
            # LUTLookup before AddModifier, so exactly one new matching RegID is
            # an unambiguous version-bound discovery result.
            matching_tools = [
                (summary, candidate_tool)
                for summary, candidate_tool in self._tool_records(comp)
                if summary.get("reg_id") == requested_reg_id
            ]
            if len(matching_tools) == 1:
                _, modifier = matching_tools[0]
                discovery_path = "connected_input+unique_candidate_reg_id"
        if modifier is None:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "LUTLookup did not read back as the connected animated Modifier",
                {
                    "target": f"{tool_name}.{input_id}",
                    "input_attrs": self._json_optional(self._safe_call(refreshed, "GetAttrs")),
                    "candidate_tools": [
                        summary for summary, _ in self._tool_records(comp)
                    ],
                },
            )
        actual_reg_id = self._get_attr(modifier, "TOOLS_RegID")
        if actual_reg_id != requested_reg_id:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Anim Curves runtime reg_id did not match the official constructor",
                {"expected": requested_reg_id, "actual": actual_reg_id},
            )
        inputs = sorted(
            (summary for summary, _ in self._input_records(modifier)),
            key=lambda record: str(record["id"]),
        )
        input_ids = [str(record["id"]) for record in inputs]
        if not input_ids or len(input_ids) != len(set(input_ids)):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Anim Curves runtime inputs did not expose unique stable INPS_ID values",
                {"input_ids": input_ids},
            )
        return {
            "target": f"{tool_summary['name']}.{input_id}",
            "requested_reg_id": requested_reg_id,
            "actual_reg_id": actual_reg_id,
            "modifier_name": self._get_attr(modifier, "TOOLS_Name"),
            "input_ids": input_ids,
            "inputs": inputs,
            "stable_id_source": "INPS_ID",
            "discovery_path": discovery_path,
            "production_supported": False,
            "serializer_status": "capability_unverified",
        }

    def _probe_key_stretcher_runtime(
        self,
        *,
        candidate_name: str,
        duration_frames: int,
        target: dict[str, Any],
    ) -> dict[str, Any]:
        """Exercise KeyStretcher add/get/set/remove on the isolated candidate only."""

        tool_name = "Probe_Merge"
        input_id = "Blend"
        selector = {
            **target,
            "comp_name": candidate_name,
        }
        initial = self.stretcher_get(tool_name, input_id, **selector)
        if initial["stretcher"].get("reg_id") != "KeyStretcherMod":
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Serialized KeyStretcher did not read back through the runtime API",
                {"stretcher": initial.get("stretcher")},
            )
        stretch_start = max(1, duration_frames // 3)
        stretch_end = min(duration_frames - 2, max(stretch_start + 1, (duration_frames * 2) // 3))
        configured = self.stretcher_set(
            tool_name,
            input_id,
            stretch_start,
            stretch_end,
            **selector,
        )
        removed_serialized = self.stretcher_remove(tool_name, input_id, **selector)
        added = self.stretcher_add(tool_name, input_id, **selector)
        readded = self.stretcher_get(tool_name, input_id, **selector)
        removed_readded = self.stretcher_remove(tool_name, input_id, **selector)
        remaining = self.modifier_list(tool_name, **selector)
        if remaining.get("count") != 0:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "KeyStretcher runtime probe left a Modifier on the candidate",
                {"modifiers": remaining.get("modifiers")},
            )
        return {
            "target": f"{tool_name}.{input_id}",
            "initial_reg_id": initial["stretcher"].get("reg_id"),
            "set_readback": {
                "stretch_start": configured.get("stretch_start"),
                "stretch_end": configured.get("stretch_end"),
                "set": configured.get("set"),
            },
            "serialized_removed": removed_serialized.get("removed"),
            "runtime_added": added.get("added"),
            "runtime_readded_reg_id": readded["stretcher"].get("reg_id"),
            "runtime_removed": removed_readded.get("removed"),
            "remaining_modifier_count": remaining.get("count"),
            "stable_target_ids": {"tool": "TOOLS_Name", "input": "INPS_ID"},
        }

    def _probe_restore_source(
        self,
        resolved: ShadowMotionTarget,
        candidate_name: str,
        *,
        initial_sha: str,
        initial_stable_sha: str,
        request_id: str,
        settle_seconds: float,
        comp_index: int | None,
        comp_name: str | None,
        target: dict[str, Any],
    ) -> dict[str, Any]:
        if self._safe_call(resolved.item, "LoadFusionCompByName", resolved.comp_name) is None:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Probe cleanup could not restore the source Comp",
                {"source": resolved.comp_name, "candidate": candidate_name},
            )
        self._shadow_discard(resolved.item, candidate_name)
        after = self.motion_shadow_target(
            comp_index,
            comp_name,
            request_id=request_id,
            settle_seconds=settle_seconds,
            **target,
        )
        names = self._comp_names(after.item)
        after_stable_sha = source_stable_sha256(after.snapshot.text)
        verified = names == [resolved.comp_name] and after_stable_sha == initial_stable_sha
        if not verified:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Probe cleanup readback did not restore the exact source-only state",
                {
                    "expected_comps": [resolved.comp_name],
                    "actual_comps": names,
                    "expected_sha256": initial_sha,
                    "actual_sha256": after.snapshot.content_sha256,
                    "expected_stable_sha256": initial_stable_sha,
                    "actual_stable_sha256": after_stable_sha,
                },
            )
        return {
            "source_loaded": True,
            "candidate_deleted": True,
            "remaining_comps": names,
            "source_content_sha256": after.snapshot.content_sha256,
            "source_stable_sha256": after_stable_sha,
            "verified": True,
        }

    def _probe_failure_cleanup(
        self,
        resolved: ShadowMotionTarget | None,
        *,
        source_name: str,
        candidate_name: str | None,
        initial_sha: str,
        initial_stable_sha: str,
        request_id: str,
        settle_seconds: float,
        comp_index: int | None,
        comp_name: str | None,
        target: dict[str, Any],
    ) -> dict[str, Any]:
        if resolved is None:
            return {"attempted": False, "verified": False, "reason": "target_not_resolved"}
        deleted: list[str] = []
        errors: list[str] = []
        try:
            if self._safe_call(resolved.item, "LoadFusionCompByName", source_name) is None:
                errors.append("source_load_failed")
            if candidate_name is not None and candidate_name in self._comp_names(resolved.item):
                try:
                    self._shadow_discard(resolved.item, candidate_name)
                    deleted.append(candidate_name)
                except BaseException as cleanup_exc:
                    errors.append(str(cleanup_exc))
            after = self.motion_shadow_target(
                comp_index,
                comp_name,
                request_id=request_id,
                settle_seconds=settle_seconds,
                **target,
            )
            names = self._comp_names(after.item)
            after_stable_sha = source_stable_sha256(after.snapshot.text)
            verified = (
                not errors and names == [source_name] and after_stable_sha == initial_stable_sha
            )
            return {
                "attempted": True,
                "deleted_candidates": deleted,
                "remaining_comps": names,
                "source_content_sha256": after.snapshot.content_sha256,
                "source_stable_sha256": after_stable_sha,
                "errors": errors,
                "verified": verified,
            }
        except BaseException as cleanup_exc:
            errors.append(str(cleanup_exc))
            return {
                "attempted": True,
                "deleted_candidates": deleted,
                "errors": errors,
                "verified": False,
            }

    def _probe_request_id(self, request_id: str, suffix: str, index: int) -> str:
        return probe_request_id(request_id, suffix, index)

    def _probe_error(self, error: BaseException) -> dict[str, Any]:
        if isinstance(error, DavinciError):
            return {"code": error.code.value, "message": error.message, "details": error.details}
        return {
            "code": ErrorCode.UNKNOWN_ERROR.value,
            "message": str(error) or type(error).__name__,
            "details": {"exception_type": type(error).__name__},
        }

    def _shadow_requirement_result(self, requirement: dict[str, Any]) -> dict[str, Any]:
        all_of = [str(value) for value in requirement.get("all_of", [])]
        any_of = [str(value) for value in requirement.get("any_of", [])]
        available_all = all(value in self.SHADOW_DRY_RUN_CAPABILITIES for value in all_of)
        selected_any = next(
            (value for value in any_of if value in self.SHADOW_DRY_RUN_CAPABILITIES),
            None,
        )
        any_satisfied = not any_of or selected_any is not None
        available = available_all and any_satisfied
        return {
            **requirement,
            "status": "available_unpromoted" if available else "unavailable",
            "selected": selected_any,
            "available_for_shadow_dry_run": available,
            "production_evidence": "live_probe_pending" if available else "unsupported",
            "boundary": (
                "Restricted Shadow serialization passed without mutation; a version-bound import/re-export probe is still required."
                if available
                else "No verified sparse Shadow backend satisfies this capability requirement."
            ),
        }

    def motion_plan(
        self,
        plan: dict[str, Any],
        mode: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        **target: Any,
    ) -> dict:
        if mode not in {"create", "patch"}:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "mode must be create or patch")
        self._validate_declared_textplus_fonts(plan)
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        existing_records = {summary["name"]: (summary, tool) for summary, tool in self._tool_records(comp)}
        existing = {tool_name: record[0] for tool_name, record in existing_records.items()}
        creates = []
        reuses = []
        input_writes = []
        modifier_writes = []
        resolved_motion_inputs: dict[str, Any] = {}
        for tool in plan.get("tools", []):
            current = existing.get(tool["id"])
            if current is not None:
                if mode == "create":
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion tool already exists in create mode: {tool['id']}")
                if current.get("reg_id") != tool["reg_id"]:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"patch cannot change reg_id for {tool['id']}",
                        {"existing": current.get("reg_id"), "requested": tool["reg_id"]},
                    )
                reuses.append(tool["id"])
            else:
                creates.append({"id": tool["id"], "reg_id": tool["reg_id"], "position": tool.get("position", [0, 0])})
            for input_id, value in tool.get("inputs", {}).items():
                if current is not None:
                    input_summary, _ = self._resolve_input(existing_records[tool["id"]][1], input_id)
                    if not input_summary["writable"]:
                        raise DavinciError(
                            ErrorCode.UNSUPPORTED_OPERATION,
                            f"Fusion input is not writable: {tool['id']}.{input_id}",
                            {"reasons": input_summary["write_restrictions"]},
                        )
                else:
                    capability = self.INPLACE_CREATE_INPUT_CAPABILITIES.get(
                        (tool["reg_id"], input_id)
                    )
                    if capability is not None and capability["status"] == "unsupported":
                        raise DavinciError(
                            ErrorCode.UNSUPPORTED_OPERATION,
                            f"Fusion input is not writable for in-place create: {tool['id']}.{input_id}",
                            {
                                "reasons": [capability["reason"]],
                                "capability": capability,
                                "recommended_backend": "shadow",
                            },
                        )
                input_writes.append({"target": f"{tool['id']}.{input_id}", "value": value})
        for motion in plan.get("motions", []):
            tool_name, input_id = self._split_port(motion["target"], "motion.target")
            if tool_name in existing_records:
                input_object = resolved_motion_inputs.get(motion["target"])
                if input_object is None:
                    _, input_object = self._resolve_input(existing_records[tool_name][1], input_id)
                    resolved_motion_inputs[motion["target"]] = input_object
                modifier = self._modifier_tool(input_object)
                if modifier is not None:
                    modifier_reg_id = self._get_attr(modifier, "TOOLS_RegID")
                    if modifier_reg_id not in (None, motion["modifier"]):
                        raise DavinciError(
                            ErrorCode.INVALID_ARGUMENT,
                            f"Existing Modifier type conflicts at {motion['target']}",
                        )
                    if not callable(getattr(modifier, "GetKeyFrames", None)) or not callable(
                        getattr(modifier, "SetKeyFrames", None)
                    ):
                        raise DavinciError(
                            ErrorCode.UNSUPPORTED_OPERATION,
                            "This Resolve build cannot replace native spline keys; dense fallback is forbidden",
                            {"target": motion["target"]},
                        )
            modifier_writes.append(
                {
                    "target": motion["target"],
                    "modifier": motion["modifier"],
                    "keyframe_count": len(motion["keys"]),
                    "frames": [key["frame"] for key in motion["keys"]],
                    "stretch": motion.get("stretch"),
                }
            )
        for link in plan.get("links", []):
            source_tool_name, source_output_id = self._split_port(link["from"], "from")
            target_tool_name, target_input_id = self._split_port(link["to"], "to")
            if source_tool_name in existing_records:
                self._resolve_output(existing_records[source_tool_name][1], source_output_id)
            if target_tool_name in existing_records:
                self._resolve_input(existing_records[target_tool_name][1], target_input_id)
        return {
            **self._fusion_context(timeline, item, index, name),
            "mode": mode,
            "create_tools": creates,
            "reuse_tools": reuses,
            "input_writes": input_writes,
            "links": plan.get("links", []),
            "animations": modifier_writes,
            "delete_tools": [],
            "disconnect_undeclared_links": [],
            "summary": {
                "create_tool_count": len(creates),
                "reuse_tool_count": len(reuses),
                "input_write_count": len(input_writes),
                "link_count": len(plan.get("links", [])),
                "animation_count": len(modifier_writes),
            },
            "validated": True,
        }

    def motion_apply(
        self,
        plan: dict[str, Any],
        mode: str,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        **target: Any,
    ) -> dict:
        operations = self.motion_plan(plan, mode, comp_index, comp_name, **target)
        target_motions = self._combine_target_motions(plan.get("motions", []))
        stretched = [motion["target"] for motion in target_motions if motion.get("stretch")]
        if stretched:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Nested KeyStretcherMod wiring is not promoted until the live probe passes",
                {"targets": stretched},
            )
        if dry_run:
            return {**operations, "would_apply": True, "dry_run": True}
        timeline, item, index, name, comp = self._comp_target(comp_index, comp_name, target)
        locked = False
        undo_started = False
        try:
            if callable(getattr(comp, "Lock", None)):
                comp.Lock()
                locked = True
            if callable(getattr(comp, "StartUndo", None)):
                comp.StartUndo("Apply Fusion Motion Spec")
                undo_started = True

            tools: dict[str, Any] = {summary["name"]: tool for summary, tool in self._tool_records(comp)}
            for tool_spec in plan.get("tools", []):
                tool = tools.get(tool_spec["id"])
                if tool is None:
                    position = tool_spec.get("position", [0, 0])
                    tool = self._safe_call(comp, "AddTool", tool_spec["reg_id"], float(position[0]), float(position[1]))
                    if tool is None or self._safe_call(tool, "SetAttrs", {"TOOLS_Name": tool_spec["id"]}) is False:
                        raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create Fusion tool: {tool_spec['id']}")
                    tools[tool_spec["id"]] = tool

            for tool_name, input_id, value in iter_plan_inputs(plan):
                tool = tools[tool_name]
                summary = {"name": tool_name, "reg_id": self._get_attr(tool, "TOOLS_RegID"), "display_name": tool_name}
                self._set_tool_input(summary, tool, input_id, value, False)

            for link in plan.get("links", []):
                source_tool_name, source_output_id = self._split_port(link["from"], "from")
                target_tool_name, target_input_id = self._split_port(link["to"], "to")
                _, output = self._resolve_output(tools[source_tool_name], source_output_id)
                _, input_object = self._resolve_input(tools[target_tool_name], target_input_id)
                current_output = self._safe_call(input_object, "GetConnectedOutput")
                if current_output is output:
                    continue
                result = self._safe_call(tools[target_tool_name], "ConnectInput", target_input_id, output)
                if result is False:
                    raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to connect: {link['from']} -> {link['to']}")

            for motion in target_motions:
                tool_name, input_id = self._split_port(motion["target"], "motion.target")
                tool = tools[tool_name]
                _, input_object = self._resolve_input(tool, input_id)
                modifier = self._modifier_tool(input_object)
                if modifier is None:
                    if self._safe_call(tool, "AddModifier", input_id, motion["modifier"]) is False:
                        raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add {motion['modifier']}: {motion['target']}")
                    _, input_object = self._resolve_input(tool, input_id)
                    modifier = self._modifier_tool(input_object)
                elif self._get_attr(modifier, "TOOLS_RegID") not in (None, motion["modifier"]):
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Existing Modifier type conflicts at {motion['target']}",
                    )
                self._replace_motion_curve(input_object, modifier, motion)

            if undo_started:
                comp.EndUndo(True)
                undo_started = False
        except Exception:
            if undo_started:
                # EndUndo(False) only discards the Undo group in Resolve/Fusion;
                # it does not revert changes already sent to the Comp. Commit the
                # single named group, then immediately undo it for real rollback.
                comp.EndUndo(True)
                undo_started = False
                self._safe_call(comp, "Undo")
            raise
        finally:
            if locked:
                comp.Unlock()

        return {
            **operations,
            "applied": True,
            "dry_run": False,
            "verification": {
                "tool_count": len(tools),
                "motion_count": len(target_motions),
                "curve_targets": [motion["target"] for motion in target_motions],
                "exact_sparse_readback": True,
                "warnings": plan.get("warnings", []),
            },
            "animation_map": animation_map(plan),
        }

    def motion_apply_shadow(
        self,
        plan: dict[str, Any],
        mode: str,
        *,
        request_id: str | None = None,
        settle_seconds: float = 0.25,
        resolved_target: ShadowMotionTarget | None = None,
        comp_index: int | None = None,
        comp_name: str | None = None,
        dry_run: bool = False,
        allow_provisioned_loader_skeleton: bool = False,
        finalize_new_item: bool = False,
        **target: Any,
    ) -> dict:
        """Apply a verified graph create or declared static/curve/layout patch.

        The source Comp is never mutated.  A deterministic candidate Comp is
        imported, re-exported, structurally verified, and only then loaded.  A
        failed candidate is deleted by its exact generated name.
        """

        if mode not in {"create", "patch"}:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "mode must be create or patch")
        self._validate_declared_textplus_fonts(plan)
        if finalize_new_item and (mode != "create" or not allow_provisioned_loader_skeleton):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Fresh-item finalization requires create mode and a provisioned skeleton",
            )
        if settle_seconds < 0 or settle_seconds > 10:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "settle_seconds must be between 0 and 10",
            )
        graph_changes = {
            "tool_inputs": [
                f"{tool['id']}.{input_id}"
                for tool in plan.get("tools", [])
                for input_id in tool.get("inputs", {})
            ],
            "links": list(plan.get("links", [])),
        }
        declared_path_tools = {
            tool["id"]
            for tool in plan.get("tools", [])
            if tool.get("reg_id") == "Path"
        }
        declared_paths = list(plan.get("paths", []))
        path_geometry_tools = {path.get("tool") for path in declared_paths}
        missing_path_geometry = sorted(declared_path_tools - path_geometry_tools)
        if mode == "create" and missing_path_geometry:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Declared Path Tools require explicit paths geometry in create mode",
                {"tools": missing_path_geometry},
            )
        create_tool_specs = [
            tool for tool in plan.get("tools", []) if tool.get("reg_id") != "Path"
        ]
        if mode == "patch" and graph_changes["links"]:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Shadow Comp patch cannot mutate graph links",
                graph_changes,
            )
        if mode == "create":
            if plan.get("layout") is None:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Shadow graph create requires an explicit compiled layout",
                )
            unsupported_tools = sorted(
                tool["reg_id"]
                for tool in plan.get("tools", [])
                if tool.get("reg_id") != "Path"
                and tool.get("reg_id") not in self.VERIFIED_TOOL_REG_IDS
            )
            if unsupported_tools:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow graph create contains unpromoted Tool types",
                    {"reg_ids": unsupported_tools},
                )
        target_motions = self._combine_target_motions(plan.get("motions", []))
        backend_resolutions = self._shadow_backend_resolutions(target_motions)
        layout_positions: dict[str, ToolPosition] = {}
        if plan.get("layout") is not None:
            for tool in plan.get("tools", []):
                position = tool.get("position")
                if not isinstance(position, list) or len(position) != 2:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        "Compiled layout Tool is missing a two-number FlowView position",
                        {"tool": tool.get("id"), "position": position},
                    )
                layout_positions[tool["id"]] = ToolPosition(
                    tool["id"],
                    float(position[0]),
                    float(position[1]),
                )
        if (
            mode == "patch"
            and not target_motions
            and not graph_changes["tool_inputs"]
            and not layout_positions
        ):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Motion Spec contains no static Inputs, animations, or explicit layout",
            )
        stretched = [motion["target"] for motion in target_motions if motion.get("stretch")]
        if stretched and mode == "patch":
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Shadow Comp patch cannot replace KeyStretcherMod wiring",
                {"targets": stretched},
            )
        replacements: dict[str, tuple[BezierKeyframe, ...]] = {}
        static_input_values = {
            f"{tool['id']}.{input_id}": value
            for tool in plan.get("tools", [])
            for input_id, value in tool.get("inputs", {}).items()
        }
        stretcher_specs: dict[str, dict[str, Any]] = {}
        path_specs: dict[str, dict[str, Any]] = {}
        consumed_path_progress: set[str] = set()
        if mode == "create":
            motions_by_target = {motion["target"]: motion for motion in target_motions}
            for path in declared_paths:
                if path.get("geometry", {}).get("closed"):
                    raise DavinciError(
                        ErrorCode.UNSUPPORTED_OPERATION,
                        "Closed Fusion Path serialization has no isolated re-export evidence",
                        {"path": path.get("id")},
                    )
                progress_target = f"{path['tool']}.Displacement"
                progress_motion = motions_by_target.get(progress_target)
                if progress_motion is None or progress_motion.get("atom") != "path.progress":
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        "Create-mode Path geometry requires one path.progress motion",
                        {"path": path.get("id"), "target": progress_target},
                    )
                path_specs[path["target"]] = {
                    "name": path["tool"],
                    "points": self._shadow_polyline_points(
                        path["geometry"].get("fusion_points", path["geometry"]["points"]),
                        fusion_offsets="fusion_points" in path["geometry"],
                    ),
                    "keys": self._shadow_bezier_keys(progress_motion),
                }
                consumed_path_progress.add(progress_target)
        for motion in target_motions:
            atom = motion.get("atom", "number.curve")
            if motion["target"] in consumed_path_progress:
                continue
            if atom not in {"number.curve", "point.curve", "path.progress"}:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow Comp v1 supports Number, Point/Path, and Path displacement curves only",
                    {"target": motion["target"], "atom": atom},
                )
            available = {motion.get("backend_intent"), *motion.get("backend_fallbacks", [])}
            if "bezier_spline" not in available:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Animation has no sparse BezierSpline backend; sampling is forbidden",
                    {"target": motion["target"], "backends": sorted(value for value in available if value)},
                )
            if atom == "point.curve":
                if mode != "create":
                    raise DavinciError(
                        ErrorCode.UNSUPPORTED_OPERATION,
                        "Shadow Comp patch cannot replace native Path geometry",
                        {"target": motion["target"]},
                    )
                if motion.get("stretch") is not None:
                    raise DavinciError(
                        ErrorCode.UNSUPPORTED_OPERATION,
                        "Point/Path KeyStretcher wiring is not verified",
                        {"target": motion["target"]},
                    )
                if motion["target"] in path_specs:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        "A Tool Input cannot use both explicit Path geometry and point.curve",
                        {"target": motion["target"]},
                    )
                path_specs[motion["target"]] = self._shadow_point_path(motion)
                continue
            replacements[motion["target"]] = self._shadow_bezier_keys(motion)
            if motion.get("stretch") is not None:
                stretcher_specs[motion["target"]] = motion["stretch"]

        request = request_id or (
            resolved_target.snapshot.request_id
            if resolved_target is not None
            else f"motion-{uuid.uuid4().hex[:12]}"
        )
        resolved = resolved_target or self.motion_shadow_target(
            comp_index,
            comp_name,
            request_id=request,
            settle_seconds=settle_seconds,
            **target,
        )
        if resolved.snapshot.request_id != request:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Resolved Shadow target belongs to a different request_id",
                {"requested": request, "resolved": resolved.snapshot.request_id},
            )
        timeline, item, index, name = (
            resolved.timeline,
            resolved.item,
            resolved.comp_index,
            resolved.comp_name,
        )
        context = {
            "timeline": resolved.environment["timeline"],
            "item": resolved.environment["item"],
            "comp": resolved.environment["comp"],
        }
        resolve_default_profile = load_resolve_default_profile(
            resolved.environment.get("resolve_version")
        )
        created_artifact: str | None = None
        range_aligned_after_import = False
        declared_range = plan.get("range") or {}
        expected_comp_range = (
            int(declared_range.get("start_frame", resolved.environment["comp_start"])),
            int(declared_range.get("end_frame", resolved.environment["comp_end"])),
        )

        try:
            with tempfile.TemporaryDirectory(prefix="freeland-fusion-shadow-") as directory:
                workspace = Path(directory)
                snapshot = resolved.snapshot
                candidate = (
                    make_graph_candidate(
                        snapshot,
                        create_tool_specs,
                        plan.get("links", []),
                        replacements,
                        stretcher_specs,
                        path_specs,
                        allow_provisioned_loader_skeleton=(
                            allow_provisioned_loader_skeleton
                        ),
                        comp_range=expected_comp_range,
                    )
                    if mode == "create"
                    else self._shadow_make_candidate(
                        snapshot,
                        replacements,
                        static_input_values,
                        layout_positions,
                    )
                )
                base_result = {
                    **context,
                    "backend": "shadow",
                    "request_id": request,
                    "source": {
                        "name": name,
                        "content_sha256": snapshot.content_sha256,
                        "snapshot_name": snapshot.snapshot_name,
                    },
                    "candidate": {
                        "name": candidate.candidate_name,
                        "content_sha256": candidate.content_sha256,
                        "expected_curve_changes": list(candidate.expected_curve_changes),
                        "expected_structural_changes": [
                            {
                                "target": change.target,
                                "curve_name": change.curve_name,
                                "original_value": change.original_value,
                            }
                            for change in candidate.expected_structural_changes
                        ],
                        "expected_static_input_changes": [
                            {
                                "target": change.target,
                                "before_exists": change.before_exists,
                                "before_value": change.before_value,
                                "after_value": change.after_value,
                            }
                            for change in candidate.expected_static_input_changes
                        ],
                        "expected_layout_changes": [
                            {
                                "tool_name": change.tool_name,
                                "before": (
                                    None
                                    if change.before is None
                                    else [change.before.x, change.before.y]
                                ),
                                "after": [change.after.x, change.after.y],
                            }
                            for change in candidate.expected_layout_changes
                        ],
                        "expected_graph_replacement": (
                            None
                            if candidate.expected_graph_replacement is None
                            else {
                                "source_constructor_names": list(
                                    candidate.expected_graph_replacement.source_constructor_names
                                ),
                                "tool_names": [
                                    tool.name
                                    for tool in candidate.expected_graph_replacement.expected_graph.tools
                                ],
                                "curve_names": [
                                    curve.name
                                    for curve in candidate.expected_graph_replacement.expected_graph.curves
                                ],
                                "stretcher_names": [
                                    stretcher.name
                                    for stretcher in candidate.expected_graph_replacement.expected_graph.stretchers
                                ],
                                "path_names": [
                                    path.name
                                    for path in candidate.expected_graph_replacement.expected_graph.paths
                                ],
                            }
                        ),
                        "expected_comp_range": (
                            None
                            if candidate.expected_comp_range is None
                            else list(candidate.expected_comp_range)
                        ),
                    },
                    "mode": mode,
                    "curve_targets": sorted(replacements),
                    "static_input_targets": sorted(static_input_values),
                    "layout_targets": sorted(layout_positions),
                    "keyframe_counts": {
                        target_name: len(keys) for target_name, keys in sorted(replacements.items())
                    },
                    "backend_resolutions": backend_resolutions,
                    "capability_gaps": [
                        resolution["capability_gap"]
                        for resolution in backend_resolutions
                        if resolution["capability_gap"] is not None
                    ],
                    "animation_map": animation_map(plan),
                }
                candidate_has_changes = bool(
                    candidate.expected_curve_changes
                    or candidate.expected_structural_changes
                    or candidate.expected_static_input_changes
                    or candidate.expected_layout_changes
                    or candidate.expected_graph_replacement
                )
                if not candidate_has_changes:
                    return {
                        **base_result,
                        "no_op": True,
                        "would_import_candidate": False,
                        "would_verify_reexport": False,
                        "would_load_candidate": False,
                        "source_write_performed": False,
                        "applied": False,
                        "dry_run": dry_run,
                    }
                if dry_run:
                    return {
                        **base_result,
                        "would_import_candidate": True,
                        "would_verify_reexport": True,
                        "would_load_candidate": True,
                        "would_finalize_new_item": finalize_new_item,
                        "source_write_performed": False,
                        "dry_run": True,
                    }

                # Keep the physical path short and ASCII-only. The imported
                # Comp receives its deterministic logical name only after the
                # API reports the actual newly-created name.
                candidate_path = workspace / f"candidate-{candidate.content_sha256[:12]}.comp"
                candidate_path.write_text(candidate.text, encoding="utf-8")
                before = self._comp_names(item)
                if name not in before:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Source Fusion composition disappeared before apply: {name}",
                    )
                reused = candidate.candidate_name in before
                if not reused:
                    # Resolve 21.0.0.48 contradicts the scripting README here:
                    # ImportFusionComp replaces the active Comp instead of
                    # creating a new one. Create and activate an exact staging
                    # Comp first so the source is never the import target.
                    staging_comp = self._safe_call(item, "AddFusionComp")
                    if staging_comp is None:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Failed to create an isolated Shadow staging Comp",
                            {"api": "TimelineItem.AddFusionComp", "comps_before": before},
                        )
                    after_add = self._wait_for_comp_names(
                        item,
                        lambda names: len([comp for comp in names if comp not in before]) == 1,
                        settle_seconds=settle_seconds,
                    )
                    staging_names = [comp for comp in after_add if comp not in before]
                    if len(staging_names) != 1 or not set(before).issubset(after_add):
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Shadow staging creation did not preserve source Comps",
                            {"before": before, "after": after_add, "created": staging_names},
                        )
                    staging_name = staging_names[0]
                    created_artifact = staging_name
                    if self._safe_call(item, "LoadFusionCompByName", staging_name) is None:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Failed to activate isolated Shadow staging Comp",
                            {"staging_comp": staging_name},
                        )
                    imported = self._safe_call(item, "ImportFusionComp", str(candidate_path))
                    if imported is None or imported is False:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            f"Failed to import Shadow Comp candidate: {candidate.candidate_name}",
                            {
                                "api": "TimelineItem.ImportFusionComp",
                                "api_result": False if imported is False else None,
                                "candidate_bytes": candidate_path.stat().st_size,
                                "candidate_sha256": candidate.content_sha256,
                                "comps_before": after_add,
                                "source_preserved": True,
                            },
                        )
                    # A media-backed Comp can inherit the transparent carrier's
                    # full source range when ImportFusionComp replaces the
                    # isolated staging Comp.  Align only the imported staging
                    # candidate before re-export; the source Comp remains
                    # untouched and verification still has to pass afterward.
                    candidate_comp = imported
                    imported_attrs = self._safe_call(candidate_comp, "GetAttrs")
                    if not isinstance(imported_attrs, dict):
                        candidate_comp = self._safe_call(item, "LoadFusionCompByName", staging_name)
                        imported_attrs = self._safe_call(candidate_comp, "GetAttrs")
                    if not isinstance(imported_attrs, dict):
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Imported Shadow staging Comp did not expose readable range attributes",
                            {"staging_comp": staging_name, "source_preserved": True},
                        )
                    expected_start, expected_end = read_comp_range(candidate.text)
                    imported_range = (
                        self._safe_int(imported_attrs.get("COMPN_GlobalStart")),
                        self._safe_int(imported_attrs.get("COMPN_GlobalEnd")),
                    )
                    range_aligned_after_import = imported_range != (expected_start, expected_end)
                    if range_aligned_after_import:
                        self._safe_call(
                            candidate_comp,
                            "SetAttrs",
                            {
                                "COMPN_GlobalStart": expected_start,
                                "COMPN_GlobalEnd": expected_end,
                                "COMPN_RenderStart": expected_start,
                                "COMPN_RenderEnd": expected_end,
                            },
                        )
                        aligned_attrs = self._wait_for_comp_attrs(
                            candidate_comp,
                            lambda attrs: (
                                self._safe_int(attrs.get("COMPN_GlobalStart")),
                                self._safe_int(attrs.get("COMPN_GlobalEnd")),
                                self._safe_int(attrs.get("COMPN_RenderStart")),
                                self._safe_int(attrs.get("COMPN_RenderEnd")),
                            )
                            == (expected_start, expected_end, expected_start, expected_end),
                        )
                        aligned_range = (
                            self._safe_int((aligned_attrs or {}).get("COMPN_GlobalStart")),
                            self._safe_int((aligned_attrs or {}).get("COMPN_GlobalEnd")),
                            self._safe_int((aligned_attrs or {}).get("COMPN_RenderStart")),
                            self._safe_int((aligned_attrs or {}).get("COMPN_RenderEnd")),
                        )
                        if aligned_range != (expected_start, expected_end, expected_start, expected_end):
                            raise DavinciError(
                                ErrorCode.OPERATION_FAILED,
                                "Imported Shadow staging Comp range could not be aligned to the timeline item",
                                {
                                    "staging_comp": staging_name,
                                    "imported_range": list(imported_range),
                                    "expected_range": [expected_start, expected_end],
                                    "actual_range": list(aligned_range),
                                    "source_preserved": True,
                                },
                            )
                    after_import = self._wait_for_comp_names(
                        item,
                        lambda names: set(names) == set(after_add),
                        settle_seconds=settle_seconds,
                    )
                    if after_import != after_add:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Shadow staging import changed the Comp inventory unexpectedly",
                            {
                                "before": before,
                                "after_add": after_add,
                                "after_import": after_import,
                                "expected_import_mode": "replace_active_staging",
                            },
                        )
                    if not finalize_new_item:
                        source_after_import = workspace / "source-after-import.comp"
                        source_index = after_import.index(name) + 1
                        if self._safe_call(
                            item,
                            "ExportFusionComp",
                            str(source_after_import),
                            source_index,
                        ) is not True:
                            raise DavinciError(
                                ErrorCode.OPERATION_FAILED,
                                "Failed to re-export source after Shadow staging import",
                                {"source": name},
                            )
                        self._wait_for_export_file(
                            source_after_import,
                            settle_seconds=settle_seconds,
                        )
                        source_after_text = source_after_import.read_text(encoding="utf-8")
                        source_after_sha = hashlib.sha256(source_after_text.encode("utf-8")).hexdigest()
                        source_after_stable_sha = source_stable_sha256(source_after_text)
                        expected_stable_sha = source_stable_sha256(snapshot.text)
                        if source_after_stable_sha != expected_stable_sha:
                            raise DavinciError(
                                ErrorCode.OPERATION_FAILED,
                                "Shadow staging import modified the source Comp",
                                {
                                    "source": name,
                                    "expected_sha256": snapshot.content_sha256,
                                    "actual_sha256": source_after_sha,
                                    "expected_stable_sha256": expected_stable_sha,
                                    "actual_stable_sha256": source_after_stable_sha,
                                },
                            )
                    if candidate.candidate_name in after_import:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            f"Shadow Comp candidate name already exists: {candidate.candidate_name}",
                        )
                    if self._safe_call(
                        item,
                        "RenameFusionCompByName",
                        staging_name,
                        candidate.candidate_name,
                    ) is not True:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            f"Failed to assign exact Shadow Comp name: {candidate.candidate_name}",
                        )
                    renamed_names = self._wait_for_comp_names(
                        item,
                        lambda current: (
                            candidate.candidate_name in current and staging_name not in current
                        ),
                        settle_seconds=settle_seconds,
                    )
                    if candidate.candidate_name not in renamed_names or staging_name in renamed_names:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            f"Renamed Shadow Comp is not yet visible: {candidate.candidate_name}",
                            {"previous_name": staging_name, "comps": renamed_names},
                        )
                    created_artifact = candidate.candidate_name

                names = self._comp_names(item)
                if candidate.candidate_name not in names:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Shadow Comp candidate is not visible: {candidate.candidate_name}",
                    )
                candidate_index = names.index(candidate.candidate_name) + 1
                reexport_path = workspace / "candidate-reexport.comp"
                if self._safe_call(item, "ExportFusionComp", str(reexport_path), candidate_index) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Failed to re-export Shadow Comp candidate: {candidate.candidate_name}",
                    )
                self._wait_for_export_file(reexport_path, settle_seconds=settle_seconds)
                verification = verify_candidate(
                    snapshot,
                    candidate,
                    reexport_path.read_text(encoding="utf-8"),
                    resolve_default_profile=resolve_default_profile,
                )
                if not verification.passed:
                    reexported_text = reexport_path.read_text(encoding="utf-8")
                    details: dict[str, Any] = {
                        "candidate": candidate.candidate_name,
                        "differences": list(verification.differences),
                        "field_differences": _shadow_graph_json_value(
                            list(verification.field_differences)
                        ),
                        "normalizations": _shadow_graph_json_value(
                            list(verification.normalizations)
                        ),
                        "reexport_diagnostics": _bounded_comp_diagnostics(
                            reexported_text
                        ),
                    }
                    if candidate.expected_graph_replacement is not None:
                        try:
                            actual_graph = read_comp_graph(reexported_text)
                            details["graph_compare"] = {
                                "expected": _shadow_graph_summary(
                                    candidate.expected_graph_replacement.expected_graph
                                ),
                                "actual": _shadow_graph_summary(actual_graph),
                            }
                            details["range_compare"] = {
                                "expected": list(read_comp_range(candidate.text)),
                                "actual": list(
                                    read_comp_range(reexported_text)
                                ),
                            }
                        except CompFormatError as diagnostic_exc:
                            details["graph_diagnostic_error"] = str(diagnostic_exc)
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Shadow Comp verification failed; source was not changed",
                        details,
                    )
                loaded_candidate = self._safe_call(
                    item,
                    "LoadFusionCompByName",
                    candidate.candidate_name,
                )
                if loaded_candidate is None:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Verified Shadow Comp could not be loaded: {candidate.candidate_name}",
                    )

                expected_start, expected_end = read_comp_range(candidate.text)
                expected_duration = expected_end - expected_start + 1

                if finalize_new_item:
                    # This path is only used for a TimelineItem created and
                    # owned by the same high-level import request.  The whole
                    # item is the rollback unit, so preserving an empty source
                    # Comp and repeating Shadow lifecycle exports adds latency
                    # without protecting user work.
                    created_artifact = None
                    if self._safe_call(item, "DeleteFusionCompByName", name) is not True:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Failed to remove the fresh provision skeleton after verification",
                            {"source": name, "candidate": candidate.candidate_name},
                        )
                    after_delete = self._wait_for_comp_names(
                        item,
                        lambda current: name not in current and candidate.candidate_name in current,
                        settle_seconds=settle_seconds,
                    )
                    if after_delete != [candidate.candidate_name]:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Fresh-item finalization expected exactly one verified candidate",
                            {"comps": after_delete, "candidate": candidate.candidate_name},
                        )
                    if self._safe_call(
                        item,
                        "RenameFusionCompByName",
                        candidate.candidate_name,
                        name,
                    ) is not True:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Failed to promote the verified candidate to the requested Comp name",
                            {"source": candidate.candidate_name, "target": name},
                        )
                    final_names = self._wait_for_comp_names(
                        item,
                        lambda current: current == [name],
                        settle_seconds=settle_seconds,
                    )
                    final_comp = self._safe_call(item, "LoadFusionCompByName", name)
                    final_attrs = self._safe_call(final_comp, "GetAttrs") if final_comp is not None else None
                    final_range = (
                        self._safe_int((final_attrs or {}).get("COMPN_GlobalStart")),
                        self._safe_int((final_attrs or {}).get("COMPN_GlobalEnd")),
                        self._safe_int((final_attrs or {}).get("COMPN_RenderStart")),
                        self._safe_int((final_attrs or {}).get("COMPN_RenderEnd")),
                    )
                    item_duration = self._safe_int(self._safe_call(item, "GetDuration"))
                    final_reexport_path = workspace / "official-final-reexport.comp"
                    final_exported = (
                        final_comp is not None
                        and self._safe_call(
                            item,
                            "ExportFusionComp",
                            str(final_reexport_path),
                            1,
                        )
                        is True
                    )
                    final_verification = None
                    if final_exported:
                        self._wait_for_export_file(
                            final_reexport_path,
                            settle_seconds=settle_seconds,
                        )
                        final_verification = verify_candidate(
                            snapshot,
                            candidate,
                            final_reexport_path.read_text(encoding="utf-8"),
                            resolve_default_profile=resolve_default_profile,
                        )
                    exact_final = (
                        final_names == [name]
                        and final_comp is not None
                        and final_verification is not None
                        and final_verification.passed
                        and final_range
                        == (expected_start, expected_end, expected_start, expected_end)
                        and item_duration == expected_duration
                    )
                    if not exact_final:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Finalized fresh Fusion Comp failed exact inventory/range readback",
                            {
                                "expected_comp": name,
                                "comps": final_names,
                                "expected_range": [expected_start, expected_end],
                                "actual_range": list(final_range),
                                "expected_duration": expected_duration,
                                "actual_duration": item_duration,
                                "final_graph_exported": final_exported,
                                "final_graph_verification": (
                                    None
                                    if final_verification is None
                                    else {
                                        "passed": final_verification.passed,
                                        "differences": list(final_verification.differences),
                                        "field_differences": list(final_verification.field_differences),
                                    }
                                ),
                            },
                        )
                    return {
                        **base_result,
                        "applied": True,
                        "reused_candidate": reused,
                        "source_write_performed": False,
                        "source_comp_preserved_by_name": False,
                        "fresh_item_finalized": True,
                        "range_aligned_after_import": range_aligned_after_import,
                        "settle_seconds": settle_seconds,
                        "loaded_comp": name,
                        "range_lifecycle": {
                            "passed": True,
                            "stages": [
                                {
                                    "stage": "finalized-attrs",
                                    "expected_range": [expected_start, expected_end],
                                    "comp_attrs": {
                                        "global_range": list(final_range[:2]),
                                        "render_range": list(final_range[2:]),
                                    },
                                    "timeline_item_duration": item_duration,
                                    "expected_duration_frames": expected_duration,
                                    "exact": True,
                                }
                            ],
                        },
                        "verification": {
                            "passed": final_verification.passed,
                            "scope": "active_official_comp",
                            "source_preservation": final_verification.source_preservation,
                            "expected_change": final_verification.expected_change,
                            "normalized_roundtrip": final_verification.normalized_roundtrip,
                            "layout_change": final_verification.layout_change,
                            "layout_roundtrip": final_verification.layout_roundtrip,
                            "differences": list(final_verification.differences),
                            "field_differences": list(final_verification.field_differences),
                            "normalizations": list(final_verification.normalizations),
                        },
                        "dry_run": False,
                    }

                def verify_lifecycle_export(stage: str, comp: Any) -> dict[str, Any]:
                    attrs = self._safe_call(comp, "GetAttrs")
                    actual_attrs = (
                        self._safe_int((attrs or {}).get("COMPN_GlobalStart")),
                        self._safe_int((attrs or {}).get("COMPN_GlobalEnd")),
                        self._safe_int((attrs or {}).get("COMPN_RenderStart")),
                        self._safe_int((attrs or {}).get("COMPN_RenderEnd")),
                    )
                    item_duration = self._safe_int(self._safe_call(item, "GetDuration"))
                    lifecycle_path = workspace / f"candidate-{stage}.comp"
                    if self._safe_call(
                        item,
                        "ExportFusionComp",
                        str(lifecycle_path),
                        candidate_index,
                    ) is not True:
                        raise DavinciError(
                            ErrorCode.OPERATION_FAILED,
                            "Failed to export Shadow Comp during range lifecycle verification",
                            {"stage": stage, "candidate": candidate.candidate_name},
                        )
                    self._wait_for_export_file(
                        lifecycle_path,
                        settle_seconds=settle_seconds,
                    )
                    lifecycle_text = lifecycle_path.read_text(encoding="utf-8")
                    lifecycle_verification = verify_candidate(
                        snapshot,
                        candidate,
                        lifecycle_text,
                        resolve_default_profile=resolve_default_profile,
                    )
                    exported_range = read_comp_range(lifecycle_text)
                    exact = (
                        actual_attrs
                        == (expected_start, expected_end, expected_start, expected_end)
                        and item_duration == expected_duration
                        and exported_range == (expected_start, expected_end)
                        and lifecycle_verification.passed
                    )
                    result = {
                        "stage": stage,
                        "expected_range": [expected_start, expected_end],
                        "comp_attrs": {
                            "global_range": list(actual_attrs[:2]),
                            "render_range": list(actual_attrs[2:]),
                        },
                        "exported_range": list(exported_range),
                        "timeline_item_duration": item_duration,
                        "expected_duration_frames": expected_duration,
                        "verification_passed": lifecycle_verification.passed,
                        "field_differences": list(lifecycle_verification.field_differences),
                        "normalizations": list(lifecycle_verification.normalizations),
                        "exact": exact,
                    }
                    if not exact:
                        raise DavinciError(
                            ErrorCode.UNSUPPORTED_OPERATION,
                            "Shadow Comp range is not stable across load/export/reload",
                            {
                                "capability_gap": {
                                    "capability": "shadow.comp_range_lifecycle",
                                    "status": "unsupported",
                                    "reason": "RANGE_OR_GRAPH_NOT_STABLE",
                                },
                                "lifecycle": result,
                                "source_preserved": True,
                            },
                        )
                    return result

                range_lifecycle = [
                    verify_lifecycle_export("load-export", loaded_candidate)
                ]
                if self._safe_call(item, "LoadFusionCompByName", name) is None:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Source Comp could not be reloaded during lifecycle verification: {name}",
                    )
                reloaded_candidate = self._safe_call(
                    item,
                    "LoadFusionCompByName",
                    candidate.candidate_name,
                )
                if reloaded_candidate is None:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Shadow Comp could not be reloaded: {candidate.candidate_name}",
                    )
                range_lifecycle.append(
                    verify_lifecycle_export("reload-export", reloaded_candidate)
                )
                final_names = self._wait_for_comp_names(
                    item,
                    lambda current: name in current and candidate.candidate_name in current,
                    settle_seconds=settle_seconds,
                )
                if name not in final_names or candidate.candidate_name not in final_names:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        "Source or verified Shadow Comp disappeared during promotion",
                        {"source": name, "candidate": candidate.candidate_name, "comps": final_names},
                    )
                return {
                    **base_result,
                    "applied": True,
                    "reused_candidate": reused,
                    "source_write_performed": False,
                    "source_comp_preserved_by_name": True,
                    "range_aligned_after_import": range_aligned_after_import,
                    "settle_seconds": settle_seconds,
                    "loaded_comp": candidate.candidate_name,
                    "range_lifecycle": {
                        "passed": True,
                        "stages": range_lifecycle,
                    },
                    "verification": {
                        "passed": verification.passed,
                        "source_preservation": verification.source_preservation,
                        "expected_change": verification.expected_change,
                        "normalized_roundtrip": verification.normalized_roundtrip,
                        "layout_change": verification.layout_change,
                        "layout_roundtrip": verification.layout_roundtrip,
                        "differences": list(verification.differences),
                        "field_differences": list(verification.field_differences),
                        "normalizations": list(verification.normalizations),
                    },
                    "dry_run": False,
                }
        except CompFormatError as exc:
            recovery = None
            if created_artifact is not None:
                recovery = self._shadow_recover_created_artifact(
                    item,
                    source_name=name,
                    source_range=read_comp_range(snapshot.text),
                    artifact_name=created_artifact,
                    settle_seconds=settle_seconds,
                )
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"Shadow Comp validation refused this composition: {exc}",
                {
                    "backend": "shadow",
                    "source_comp": name,
                    **(
                        {"shadow_recovery": recovery}
                        if recovery is not None and recovery["complete"] is not True
                        else {}
                    ),
                },
            ) from exc
        except BaseException as exc:
            if created_artifact is not None:
                recovery = self._shadow_recover_created_artifact(
                    item,
                    source_name=name,
                    source_range=read_comp_range(snapshot.text),
                    artifact_name=created_artifact,
                    settle_seconds=settle_seconds,
                )
                if recovery["complete"] is not True:
                    if isinstance(exc, DavinciError):
                        raise DavinciError(
                            exc.code,
                            exc.message,
                            {**exc.details, "shadow_recovery": recovery},
                        ) from exc
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        str(exc) or type(exc).__name__,
                        {
                            "primary_error_type": type(exc).__name__,
                            "shadow_recovery": recovery,
                        },
                    ) from exc
            raise

    def motion_revert_shadow_candidate(
        self,
        resolved_target: ShadowMotionTarget,
        candidate_name: str,
        *,
        delete_candidate: bool,
        settle_seconds: float = 0.25,
    ) -> dict[str, Any]:
        """Restore the exact source Comp after a post-import candidate gate fails."""

        if not isinstance(candidate_name, str) or not candidate_name.strip():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "candidate_name must be explicit")
        source_name = resolved_target.comp_name
        if candidate_name == source_name:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Shadow recovery refuses to treat the source Comp as a candidate",
                {"source": source_name},
            )
        item = resolved_target.item
        names_before = self._comp_names(item)
        if source_name not in names_before:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Shadow recovery source Comp is missing",
                {"source": source_name, "comps": names_before},
            )
        self._shadow_restore_source_range(
            item,
            source_name,
            *read_comp_range(resolved_target.snapshot.text),
            settle_seconds=settle_seconds,
        )
        candidate_was_present = candidate_name in names_before
        if delete_candidate and candidate_was_present:
            self._shadow_discard(item, candidate_name)
        names_after = self._wait_for_comp_names(
            item,
            lambda current: (
                source_name in current
                and (candidate_name not in current if delete_candidate else True)
            ),
            settle_seconds=settle_seconds,
        )
        with tempfile.TemporaryDirectory(prefix="freeland-fusion-shadow-recovery-") as directory:
            source_path = Path(directory) / "source.comp"
            source_index = names_after.index(source_name) + 1
            if self._safe_call(item, "ExportFusionComp", str(source_path), source_index) is not True:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Shadow recovery could not re-export the source Comp",
                    {"source": source_name},
                )
            self._wait_for_export_file(source_path, settle_seconds=settle_seconds)
            source_text = source_path.read_text(encoding="utf-8")
            source_sha = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            source_stable_sha = source_stable_sha256(source_text)
        expected_sha = resolved_target.snapshot.content_sha256
        expected_stable_sha = source_stable_sha256(resolved_target.snapshot.text)
        verified = (
            source_stable_sha == expected_stable_sha
            and source_name in names_after
            and (candidate_name not in names_after if delete_candidate else True)
        )
        if not verified:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Shadow recovery did not restore the expected source state",
                {
                    "source": source_name,
                    "candidate": candidate_name,
                    "delete_candidate": delete_candidate,
                    "expected_source_sha256": expected_sha,
                    "actual_source_sha256": source_sha,
                    "expected_source_stable_sha256": expected_stable_sha,
                    "actual_source_stable_sha256": source_stable_sha,
                    "comps": names_after,
                },
            )
        return {
            "source_loaded": True,
            "source_name": source_name,
            "source_content_sha256": source_sha,
            "source_stable_sha256": source_stable_sha,
            "candidate_name": candidate_name,
            "candidate_was_present": candidate_was_present,
            "candidate_deleted": delete_candidate and candidate_was_present,
            "candidate_preserved": not delete_candidate and candidate_name in names_after,
            "remaining_comps": names_after,
            "verified": True,
        }

    def text_get(self, comp_index: int | None = None, comp_name: str | None = None, **target: Any) -> dict:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        return self._text_result(timeline, item, index, name)

    def text_set(self, text: str | None = None, font: str | None = None, style: str | None = None, size: float | None = None,
                 comp_index: int | None = None, comp_name: str | None = None, dry_run: bool = False, **target: Any) -> dict:
        changes = self._validate_text_changes(text, font, style, size)
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        return self._set_text(timeline, item, index, name, changes, dry_run)

    def text_apply_all(self, text: str | None = None, font: str | None = None, style: str | None = None,
                       size: float | None = None, timeline_name: str | None = None, dry_run: bool = False) -> dict:
        changes = self._validate_text_changes(text, font, style, size)
        timeline = self._resolve_timeline(timeline_name)
        results = []
        for track_index in range(1, self._safe_int(self._safe_call(timeline, "GetTrackCount", "video")) + 1):
            for item in self._items_in_track(timeline, "video", track_index):
                for index, name in enumerate(self._comp_names(item), start=1):
                    if self._text_tools(self._fusion_comp(item, index, name)):
                        results.append(self._set_text(timeline, item, index, name, changes, dry_run))
        return {"timeline": self._timeline_summary(timeline), "changes": changes, "items": results, "count": len(results), "dry_run": dry_run}

    def _target(
        self,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
    ) -> tuple[Any, Any]:
        timeline = self._resolve_timeline(timeline_name)
        item = self._resolve_target_item(timeline, track_type, track_index, item_index, name, item_id, current)
        return timeline, item

    def _resolve_target_item(
        self,
        timeline: Any,
        track_type: str,
        track_index: int,
        item_index: int | None,
        name: str | None,
        item_id: str | None,
        current: bool,
    ) -> Any:
        selectors = [item_index is not None, bool(name), bool(item_id), current]
        if sum(1 for selected in selectors if selected) > 1:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Use only one item selector: --index, --name, --item-id, or --current",
            )
        if current or not any(selectors):
            return self._current_video_item(timeline)

        track_type = self._validate_track_type(track_type)
        track_index = self._validate_positive_int(track_index, "track_index")
        self._validate_track_exists(timeline, track_type, track_index)
        items = self._items_in_track(timeline, track_type, track_index)

        if item_index is not None:
            item_index = self._validate_positive_int(item_index, "item_index")
            if item_index > len(items):
                raise DavinciError(
                    ErrorCode.ITEM_NOT_FOUND,
                    f"Timeline item index not found: {item_index}",
                    {"track_type": track_type, "track_index": track_index, "count": len(items)},
                )
            return items[item_index - 1]

        if name:
            name = self._validate_text(name, "name")
            for item in items:
                if self._safe_call(item, "GetName") == name:
                    return item
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline item not found by name: {name}")

        if item_id:
            item_id = self._validate_text(item_id, "item_id")
            for item in items:
                if self._item_id(item) == item_id:
                    return item
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline item not found by id: {item_id}")

        return self._current_video_item(timeline)

    def _current_video_item(self, timeline: Any) -> Any:
        item = self._safe_call(timeline, "GetCurrentVideoItem")
        if item is None:
            raise DavinciError(
                ErrorCode.ITEM_NOT_SELECTED,
                "No current video timeline item is available",
                {"hint": "Move the playhead over a video item or pass --index/--name/--item-id."},
            )
        return item

    def _comp_names(self, item: Any) -> list[str]:
        names = self._safe_call(item, "GetFusionCompNameList")
        if isinstance(names, dict):
            return [str(value) for value in names.values()]
        if names is not None:
            return [str(name) for name in names]

        count = self._safe_int(self._safe_call(item, "GetFusionCompCount"))
        return [f"Fusion Comp {index}" for index in range(1, count + 1)]

    def _fusion_comp(self, item: Any, index: int, name: str) -> Any:
        comp = self._safe_call(item, "GetFusionCompByName", name) or self._safe_call(item, "GetFusionCompByIndex", index)
        if comp is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Fusion composition is unavailable: {name}")
        return comp

    def _fusion_context(self, timeline: Any, item: Any, index: int, name: str) -> dict:
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "comp": {"index": index, "name": name},
        }

    def _comp_target(
        self,
        comp_index: int | None,
        comp_name: str | None,
        target: dict[str, Any],
    ) -> tuple[Any, Any, int, str, Any]:
        timeline, item = self._target(**target)
        index, name = self._resolve_comp_selector(item, comp_index, comp_name)
        return timeline, item, index, name, self._fusion_comp(item, index, name)

    def _extract_target(self, values: dict[str, Any]) -> dict[str, Any]:
        return {
            key: values[key]
            for key in (
                "timeline_name",
                "track_type",
                "track_index",
                "item_index",
                "name",
                "item_id",
                "current",
            )
            if key in values
        }

    def _tool_records(self, comp: Any) -> list[tuple[dict, Any]]:
        tools = self._safe_call(comp, "GetToolList", False)
        if not isinstance(tools, dict):
            return []
        records = []
        for key, tool in tools.items():
            if tool is None:
                continue
            name = self._get_attr(tool, "TOOLS_Name")
            reg_id = self._get_attr(tool, "TOOLS_RegID")
            stable_name = str(name) if name not in (None, "") else str(key)
            records.append(
                (
                    {
                        "name": stable_name,
                        "reg_id": str(reg_id) if reg_id not in (None, "") else None,
                        "display_name": stable_name,
                    },
                    tool,
                )
            )
        return records

    def _resolve_tool(self, comp: Any, tool_name: str) -> tuple[dict, Any]:
        name = self._validate_text(tool_name, "tool_name")
        records = self._tool_records(comp)
        for summary, tool in records:
            if summary["name"] == name:
                return summary, tool
        raise DavinciError(
            ErrorCode.ITEM_NOT_FOUND,
            f"Fusion tool not found: {name}",
            {"tools": [summary["name"] for summary, _ in records]},
        )

    def _output_records(self, tool: Any) -> list[tuple[dict, Any]]:
        outputs = self._safe_call(tool, "GetOutputList")
        if not isinstance(outputs, dict):
            return []
        records = []
        for ordinal, output in enumerate(outputs.values(), start=1):
            if output is None:
                continue
            summary = self._output_summary(output)
            summary["main"] = bool(self._get_attr(output, "OUTB_Main")) or ordinal == 1
            records.append((summary, output))
        return records

    def _output_summary(self, output: Any) -> dict[str, Any]:
        output_id = self._get_attr(output, "OUTS_ID") or self._get_attr(output, "OUTS_Name") or "Output"
        return {
            "id": str(output_id),
            "name": self._get_attr(output, "OUTS_Name") or str(output_id),
            "data_type": self._get_attr(output, "OUTS_DataType"),
            "connected": bool(self._get_attr(output, "OUTB_Connected")),
        }

    def _resolve_output(self, tool: Any, output_id: str) -> tuple[dict, Any]:
        output_id = self._validate_text(output_id, "output_id")
        records = self._output_records(tool)
        for summary, output in records:
            if summary["id"] == output_id or summary["name"] == output_id:
                return summary, output
        if output_id == "Output":
            for summary, output in records:
                if summary.get("main"):
                    return summary, output
        raise DavinciError(
            ErrorCode.ITEM_NOT_FOUND,
            f"Fusion output not found: {output_id}",
            {"outputs": [summary["id"] for summary, _ in records]},
        )

    def _split_port(self, value: str, field: str) -> tuple[str, str]:
        value = self._validate_text(value, field)
        if value.count(".") != 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be Tool.Port")
        tool_name, port_id = value.split(".", 1)
        if not tool_name or not port_id:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be Tool.Port")
        return tool_name, port_id

    def _input_records(self, tool: Any) -> list[tuple[dict, Any]]:
        inputs = self._safe_call(tool, "GetInputList")
        if not isinstance(inputs, dict):
            return []
        records = []
        for input_object in inputs.values():
            if input_object is None:
                continue
            input_id = self._get_attr(input_object, "INPS_ID")
            if input_id in (None, ""):
                continue
            records.append((self._input_summary(tool, str(input_id), input_object), input_object))
        return records

    def _resolve_input(self, tool: Any, input_id: str) -> tuple[dict, Any]:
        value = self._validate_text(input_id, "input_id")
        inputs = self._safe_call(tool, "GetInputList")
        if not isinstance(inputs, dict):
            inputs = {}
        available = []
        for input_object in inputs.values():
            if input_object is None:
                continue
            candidate_id = self._get_attr(input_object, "INPS_ID")
            if candidate_id in (None, ""):
                continue
            candidate_id = str(candidate_id)
            available.append(candidate_id)
            if candidate_id == value:
                return self._input_summary(tool, candidate_id, input_object), input_object
        raise DavinciError(
            ErrorCode.ITEM_NOT_FOUND,
            f"Fusion input not found: {value}",
            {"inputs": available},
        )

    def _modifier_tool(self, input_object: Any) -> Any | None:
        output = self._safe_call(input_object, "GetConnectedOutput")
        if output is None:
            return None
        tool = self._safe_call(output, "GetTool")
        reg_id = self._get_attr(tool, "TOOLS_RegID") if tool is not None else None
        if reg_id in self.VERIFIED_MODIFIERS | self.EXPERIMENTAL_MODIFIERS:
            return tool
        return tool if self._attr_flag(input_object, "INPB_Animated") else None

    def _keyframe_records(self, input_object: Any) -> list[dict[str, Any]]:
        # Resolve 21 Input.GetKeyFrames() is a 1-based list of key times
        # ({1: 0, 2: 12, ...}), not the Bezier records. The connected
        # BezierSpline/Path Tool owns values, flags, LH and RH.
        modifier = self._modifier_tool(input_object)
        keyframes = self._safe_call(modifier, "GetKeyFrames") if modifier is not None else None
        if not isinstance(keyframes, dict):
            keyframes = self._safe_call(input_object, "GetKeyFrames")
        if not isinstance(keyframes, dict):
            return []
        records = []
        for raw_frame, raw_value in keyframes.items():
            try:
                frame = int(raw_frame)
            except (TypeError, ValueError):
                continue
            if isinstance(raw_value, dict):
                value = raw_value.get("Value", raw_value.get(1, raw_value.get("1")))
            else:
                value = raw_value
            records.append(
                {
                    "frame": frame,
                    "value": self._json_optional(value),
                    "lh": self._json_optional(raw_value.get("LH")) if isinstance(raw_value, dict) else None,
                    "rh": self._json_optional(raw_value.get("RH")) if isinstance(raw_value, dict) else None,
                    "flags": self._json_optional(raw_value.get("Flags")) if isinstance(raw_value, dict) else None,
                }
            )
        return sorted(records, key=lambda record: record["frame"])

    def _combine_target_motions(self, motions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Combine semantic motions into one native spline per Tool/Input.

        Fusion owns one Modifier curve per input. Replacing each semantic motion
        separately would make a later exit erase an earlier entrance, so apply
        merges non-overlapping motion ranges before writing the native curve.
        """
        grouped: dict[str, list[dict[str, Any]]] = {}
        for motion in motions:
            grouped.setdefault(motion["target"], []).append(motion)

        combined: list[dict[str, Any]] = []
        for target, target_group in grouped.items():
            atoms = {motion.get("atom", "number.curve") for motion in target_group}
            if len(atoms) != 1:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Motions for {target} require conflicting animation atoms",
                    {"atoms": sorted(atoms)},
                )
            backend_sets = [
                {motion.get("backend_intent", "bezier_spline"), *motion.get("backend_fallbacks", [])}
                for motion in target_group
            ]
            common_backends = set.intersection(*backend_sets)
            if not common_backends:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    f"Motions for {target} have no common native backend",
                    {"motions": [motion["id"] for motion in target_group]},
                )
            if len(target_group) > 1:
                if "bezier_spline" not in common_backends:
                    raise DavinciError(
                        ErrorCode.UNSUPPORTED_OPERATION,
                        f"Multiple phases for {target} require one sparse BezierSpline",
                        {"motions": [motion["id"] for motion in target_group]},
                    )
                backend_intent = "bezier_spline"
            else:
                requested_backend = target_group[0].get("backend_intent", "bezier_spline")
                backend_intent = requested_backend if requested_backend in common_backends else sorted(common_backends)[0]
            modifier_types = {motion["modifier"] for motion in target_group}
            if len(modifier_types) != 1:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Motions for {target} require conflicting Modifier types",
                    {"modifiers": sorted(modifier_types)},
                )
            by_frame: dict[int, dict[str, Any]] = {}
            for motion in sorted(target_group, key=lambda item: (item["start_frame"], item["id"])):
                for source_key in motion["keys"]:
                    frame = int(source_key["frame"])
                    key = json.loads(json.dumps(source_key, ensure_ascii=False))
                    existing = by_frame.get(frame)
                    if existing is None:
                        by_frame[frame] = key
                        continue
                    if existing["value"] != key["value"]:
                        raise DavinciError(
                            ErrorCode.INVALID_ARGUMENT,
                            f"Motions for {target} disagree at frame {frame}",
                            {"values": [existing["value"], key["value"]]},
                        )
                    # Preserve the incoming segment from the earlier motion and
                    # the outgoing segment from the later motion at a shared key.
                    if key.get("rh") is not None:
                        existing["rh"] = key["rh"]
                    if existing.get("lh") is None and key.get("lh") is not None:
                        existing["lh"] = key["lh"]
            keys = [by_frame[frame] for frame in sorted(by_frame)]
            combined.append(
                {
                    "id": "+".join(motion["id"] for motion in target_group),
                    "source_motion_ids": [motion["id"] for motion in target_group],
                    "target": target,
                    "phase": "mixed" if len(target_group) > 1 else target_group[0]["phase"],
                    "atom": next(iter(atoms)),
                    "path": target_group[0].get("path"),
                    "backend_intent": backend_intent,
                    "backend_fallbacks": sorted(common_backends - {backend_intent}),
                    "requested_backends": sorted(
                        {
                            motion.get("backend_intent", "bezier_spline")
                            for motion in target_group
                        }
                    ),
                    "modifier": (
                        "Path"
                        if next(iter(atoms)) == "point.curve"
                        else "BezierSpline"
                        if backend_intent == "bezier_spline"
                        else next(iter(modifier_types))
                    ),
                    "start_frame": keys[0]["frame"],
                    "end_frame": keys[-1]["frame"],
                    "keys": keys,
                    "stretch": next((motion.get("stretch") for motion in target_group if motion.get("stretch")), None),
                }
            )
        return sorted(combined, key=lambda motion: (motion["start_frame"], motion["target"]))

    def _shadow_backend_resolutions(
        self,
        motions: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Declare the exact native backend used by the Shadow serializer.

        The compiler preserves Anim Curves as design intent. Until its native
        serializer is version-promoted, Shadow may use only an explicitly
        declared sparse Bezier fallback. Returning this mapping prevents that
        deterministic translation from becoming a silent downgrade.
        """

        resolutions: list[dict[str, Any]] = []
        for motion in motions:
            selected = "bezier_spline"
            available = {
                motion.get("backend_intent", selected),
                *motion.get("backend_fallbacks", []),
            }
            requested = motion.get("requested_backends")
            if not isinstance(requested, list) or not requested:
                requested = [motion.get("backend_intent", selected)]
            if selected not in available:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow animation has no explicitly declared sparse BezierSpline backend",
                    {
                        "target": motion.get("target"),
                        "requested_backends": requested,
                        "available_backends": sorted(
                            value for value in available if isinstance(value, str) and value
                        ),
                        "dense_sampling_allowed": False,
                    },
                )
            translated = any(value != selected for value in requested)
            capability_gap = (
                {
                    "status": "unsupported",
                    "capability": "modifier.anim_curves",
                    "evidence_capability": "modifier.anim-curves",
                    "requested_backend": "anim_curves",
                    "selected_backend": selected,
                    "fallback_declared": True,
                    "deterministic": True,
                    "dense_sampling": False,
                    "reason": (
                        "Fusion Anim Curves has no promoted named-easing serializer; "
                        "the compiler supplied an explicit sparse cubic-Bezier translation."
                    ),
                }
                if translated
                else None
            )
            resolutions.append(
                {
                    "target": motion.get("target"),
                    "source_motion_ids": list(
                        motion.get("source_motion_ids") or [motion.get("id")]
                    ),
                    "requested_backends": requested,
                    "selected_backend": selected,
                    "status": "translated_explicit_fallback" if translated else "native",
                    "capability_gap": capability_gap,
                }
            )
        return resolutions

    def _shadow_bezier_keys(self, motion: dict[str, Any]) -> tuple[BezierKeyframe, ...]:
        """Translate compiler-relative handles to serialized absolute handles."""

        converted: list[BezierKeyframe] = []
        for key in motion.get("keys", []):
            frame = int(key["frame"])
            raw_value = key.get("value")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow Comp v1 cannot serialize a non-Number keyframe",
                    {"target": motion["target"], "frame": frame, "value": raw_value},
                )
            value = float(raw_value)

            def absolute_handle(side: str) -> BezierHandle | None:
                handle = key.get(side)
                if handle is None:
                    return None
                if not isinstance(handle, dict) or "frame" not in handle or "value" not in handle:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Invalid {side.upper()} handle in compiled motion",
                        {"target": motion["target"], "frame": frame},
                    )
                return BezierHandle(
                    time=frame + float(handle["frame"]),
                    value=value + float(handle["value"]),
                )

            lh = absolute_handle("lh")
            rh = absolute_handle("rh")
            # Fusion's Linear flag can override tangent handles.  The compiler
            # emits handles for every designed segment, including horizontal
            # holds, so only a genuinely handle-free key is marked Linear.
            flags = (("Linear", True),) if lh is None and rh is None else ()
            converted.append(BezierKeyframe(frame=frame, value=value, flags=flags, lh=lh, rh=rh))
        return tuple(converted)

    def _shadow_point_path(self, motion: dict[str, Any]) -> dict[str, Any]:
        """Lower sparse Point keys to native Path geometry plus displacement.

        Fusion stores Path Polyline coordinates relative to the normalized
        composition centre, while the owning Point Input exposes absolute
        normalized coordinates.  Displacement values are cumulative spatial
        arc length, matching the structures exported by Resolve itself.
        """

        keys = list(motion.get("keys", []))
        if len(keys) < 2:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Point/Path motion requires two keys")
        absolute_points: list[tuple[float, float]] = []
        for key in keys:
            value = key.get("value")
            if (
                not isinstance(value, list)
                or len(value) != 2
                or any(isinstance(component, bool) or not isinstance(component, (int, float)) for component in value)
            ):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow Path serialization requires two-dimensional Point keys",
                    {"target": motion["target"], "value": value},
                )
            point = (float(value[0]), float(value[1]))
            if not all(math.isfinite(component) for component in point):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Path Point values must be finite")
            absolute_points.append(point)

        distances = [0.0]
        for previous, current in zip(absolute_points, absolute_points[1:]):
            distances.append(distances[-1] + math.dist(previous, current))
        total_distance = distances[-1]
        if total_distance <= 1e-12:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Path geometry must contain spatial movement",
                {"target": motion["target"]},
            )
        progress = [distance / total_distance for distance in distances]

        points = self._shadow_polyline_points(absolute_points)

        def mapped_handle(index: int, side: str) -> BezierHandle | None:
            raw = keys[index].get(side)
            if raw is None:
                return None
            neighbor_index = index - 1 if side == "lh" else index + 1
            if neighbor_index < 0 or neighbor_index >= len(keys):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid Point {side.upper()} handle")
            raw_delta = raw.get("value") if isinstance(raw, dict) else None
            if (
                not isinstance(raw, dict)
                or "frame" not in raw
                or not isinstance(raw_delta, list)
                or len(raw_delta) != 2
            ):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid Point {side.upper()} handle")
            current = absolute_points[index]
            neighbor = absolute_points[neighbor_index]
            ratios = [
                float(raw_delta[dimension]) / (neighbor[dimension] - current[dimension])
                for dimension in range(2)
                if abs(neighbor[dimension] - current[dimension]) > 1e-12
            ]
            ratio = ratios[0] if ratios else 0.0
            if any(abs(candidate - ratio) > 1e-6 for candidate in ratios[1:]):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Point tangent is not collinear with Path segment",
                    {"target": motion["target"], "frame": keys[index]["frame"]},
                )
            return BezierHandle(
                time=float(keys[index]["frame"]) + float(raw["frame"]),
                value=progress[index] + ratio * (progress[neighbor_index] - progress[index]),
            )

        displacement_keys = tuple(
            BezierKeyframe(
                frame=int(key["frame"]),
                value=progress[index],
                flags=(),
                lh=mapped_handle(index, "lh"),
                rh=mapped_handle(index, "rh"),
            )
            for index, key in enumerate(keys)
        )
        return {"points": tuple(points), "keys": displacement_keys}

    def _shadow_polyline_points(
        self,
        raw_points: Any,
        *,
        fusion_offsets: bool = False,
    ) -> tuple[PolylinePoint, ...]:
        if not isinstance(raw_points, (list, tuple)) or len(raw_points) < 2:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Path geometry requires two points")
        points: list[tuple[float, float]] = []
        for value in raw_points:
            if (
                not isinstance(value, (list, tuple))
                or len(value) != 2
                or any(isinstance(component, bool) or not isinstance(component, (int, float)) for component in value)
            ):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Shadow Path geometry supports two-dimensional points only",
                    {"point": value},
                )
            point = (float(value[0]), float(value[1]))
            if not all(math.isfinite(component) for component in point):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Path Point values must be finite")
            points.append(point)
        result: list[PolylinePoint] = []
        for index, point in enumerate(points):
            previous = points[index - 1] if index else None
            following = points[index + 1] if index + 1 < len(points) else None
            result.append(
                PolylinePoint(
                    x=point[0] if fusion_offsets else point[0] - 0.5,
                    y=point[1] if fusion_offsets else point[1] - 0.5,
                    lx=None if previous is None else (previous[0] - point[0]) / 3.0,
                    ly=None if previous is None else (previous[1] - point[1]) / 3.0,
                    rx=None if following is None else (following[0] - point[0]) / 3.0,
                    ry=None if following is None else (following[1] - point[1]) / 3.0,
                )
            )
        return tuple(result)

    def _shadow_make_candidate(
        self,
        snapshot: CompSnapshot,
        replacements: dict[str, tuple[BezierKeyframe, ...]],
        static_input_values: dict[str, Any] | None = None,
        layout_positions: dict[str, ToolPosition] | None = None,
    ) -> CompCandidate:
        """Build one exact candidate from declared input, curve, and layout edits."""

        text = snapshot.text
        existing_changes: list[str] = []
        resolved_existing: set[str] = set()
        structural_changes: list[StaticNumberBezierChange] = []
        static_input_changes: tuple[StaticInputChange, ...] = ()
        layout_changes: tuple[ToolPositionChange, ...] = ()
        if static_input_values:
            static_update = set_tool_input_values(text, static_input_values)
            text = static_update.text
            static_input_changes = static_update.changes
        for target in sorted(replacements):
            keys = replacements[target]
            try:
                curve_name = resolve_target_source(text, target)
            except CompFormatError:
                attachment = attach_number_bezier_spline(text, target, keys)
                text = attachment.text
                structural_changes.append(
                    StaticNumberBezierChange(
                        target=attachment.target,
                        curve_name=attachment.curve_name,
                        original_value=attachment.original_value,
                    )
                )
            else:
                if curve_name in resolved_existing:
                    raise CompFormatError(
                        f"Multiple targets resolve to the same BezierSpline: {curve_name}"
                    )
                resolved_existing.add(curve_name)
                updated_text = replace_bezier_spline(text, keys, target=target)
                if updated_text != text:
                    existing_changes.append(curve_name)
                text = updated_text
        if layout_positions:
            layout_update = set_tool_positions(text, layout_positions)
            text = layout_update.text
            layout_changes = layout_update.changes
        return CompCandidate.create(
            snapshot,
            text,
            expected_curve_changes=existing_changes,
            expected_structural_changes=structural_changes,
            expected_static_input_changes=static_input_changes,
            expected_layout_changes=layout_changes,
        )

    def _shadow_discard(self, item: Any, exact_name: str) -> None:
        """Delete and verify one exact generated artifact."""

        if exact_name not in self._comp_names(item):
            return
        if self._safe_call(item, "DeleteFusionCompByName", exact_name) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to discard Shadow Comp artifact: {exact_name}",
                {"orphan_candidate": exact_name},
            )
        remaining = self._wait_for_comp_names(
            item,
            lambda names: exact_name not in names,
            settle_seconds=0,
            timeout_seconds=2.0,
        )
        if exact_name in remaining:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Shadow Comp artifact still exists after discard: {exact_name}",
                {"orphan_candidate": exact_name},
            )

    def _shadow_restore_source_range(
        self,
        item: Any,
        source_name: str,
        start_frame: int,
        end_frame: int,
        *,
        settle_seconds: float,
    ) -> None:
        """Reload a source Comp and repair Resolve's media-range side effect."""

        comp = self._safe_call(item, "LoadFusionCompByName", source_name)
        if comp is None:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Shadow recovery could not restore the source Comp as active",
                {"source": source_name},
            )
        attrs = self._safe_call(comp, "GetAttrs")
        if not isinstance(attrs, dict):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Shadow recovery source Comp did not expose readable range attributes",
                {"source": source_name},
            )
        actual = (
            self._safe_int(attrs.get("COMPN_GlobalStart")),
            self._safe_int(attrs.get("COMPN_GlobalEnd")),
            self._safe_int(attrs.get("COMPN_RenderStart")),
            self._safe_int(attrs.get("COMPN_RenderEnd")),
        )
        expected = (start_frame, end_frame, start_frame, end_frame)
        if actual != expected:
            self._safe_call(
                comp,
                "SetAttrs",
                {
                    "COMPN_GlobalStart": start_frame,
                    "COMPN_GlobalEnd": end_frame,
                    "COMPN_RenderStart": start_frame,
                    "COMPN_RenderEnd": end_frame,
                },
            )
            verified_attrs = self._wait_for_comp_attrs(
                comp,
                lambda current: (
                    self._safe_int(current.get("COMPN_GlobalStart")),
                    self._safe_int(current.get("COMPN_GlobalEnd")),
                    self._safe_int(current.get("COMPN_RenderStart")),
                    self._safe_int(current.get("COMPN_RenderEnd")),
                )
                == expected,
            )
            verified = (
                self._safe_int((verified_attrs or {}).get("COMPN_GlobalStart")),
                self._safe_int((verified_attrs or {}).get("COMPN_GlobalEnd")),
                self._safe_int((verified_attrs or {}).get("COMPN_RenderStart")),
                self._safe_int((verified_attrs or {}).get("COMPN_RenderEnd")),
            )
            if verified != expected:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Shadow recovery could not restore the source Comp range",
                    {"source": source_name, "expected_range": list(expected), "actual_range": list(verified)},
                )

    def _shadow_recover_created_artifact(
        self,
        item: Any,
        *,
        source_name: str,
        source_range: tuple[int, int],
        artifact_name: str,
        settle_seconds: float,
    ) -> dict[str, Any]:
        """Best-effort cleanup that never replaces the primary Shadow error."""

        recovery: dict[str, Any] = {
            "source": source_name,
            "artifact": artifact_name,
            "source_restored": False,
            "artifact_discarded": False,
            "complete": False,
        }
        try:
            self._shadow_restore_source_range(
                item,
                source_name,
                *source_range,
                settle_seconds=settle_seconds,
            )
        except BaseException as restore_exc:
            recovery["source_restore_error"] = {
                "type": type(restore_exc).__name__,
                "message": str(restore_exc) or type(restore_exc).__name__,
                **(
                    {
                        "code": restore_exc.code.value,
                        "details": restore_exc.details,
                    }
                    if isinstance(restore_exc, DavinciError)
                    else {}
                ),
            }
            return recovery
        recovery["source_restored"] = True
        try:
            self._shadow_discard(item, artifact_name)
        except BaseException as discard_exc:
            recovery["artifact_discard_error"] = {
                "type": type(discard_exc).__name__,
                "message": str(discard_exc) or type(discard_exc).__name__,
                **(
                    {
                        "code": discard_exc.code.value,
                        "details": discard_exc.details,
                    }
                    if isinstance(discard_exc, DavinciError)
                    else {}
                ),
            }
            return recovery
        recovery["artifact_discarded"] = True
        recovery["complete"] = True
        return recovery

    def _wait_for_comp_names(
        self,
        item: Any,
        predicate: Any,
        *,
        settle_seconds: float,
        timeout_seconds: float = 5.0,
    ) -> list[str]:
        # ``settle_seconds`` remains an API-compatible hint, but is no longer
        # paid as an unconditional delay.  Resolve often exposes the new name
        # synchronously, so query first and poll only while the state is stale.
        _ = settle_seconds
        deadline = time.monotonic() + timeout_seconds
        while True:
            names = self._comp_names(item)
            if predicate(names):
                return names
            if time.monotonic() >= deadline:
                return names
            time.sleep(0.05)

    def _wait_for_comp_attrs(
        self,
        comp: Any,
        predicate: Any,
        *,
        timeout_seconds: float = 5.0,
    ) -> dict[str, Any]:
        """Return the first readable Comp attrs satisfying ``predicate``.

        Attribute mutations are normally synchronous.  The immediate read
        keeps that path at zero wait; lagging Resolve builds get a bounded
        50ms poll instead of a fixed settle sleep.
        """

        deadline = time.monotonic() + timeout_seconds
        attrs: dict[str, Any] = {}
        while True:
            current = self._safe_call(comp, "GetAttrs")
            attrs = current if isinstance(current, dict) else {}
            if predicate(attrs):
                return attrs
            if time.monotonic() >= deadline:
                return attrs
            time.sleep(0.05)

    def _wait_for_export_file(
        self,
        path: Path,
        *,
        settle_seconds: float,
        timeout_seconds: float = 5.0,
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        stable_since: float | None = None
        previous: tuple[int, int] | None = None
        while True:
            try:
                stat = path.stat()
                current = (stat.st_size, stat.st_mtime_ns)
            except FileNotFoundError:
                current = None
            now = time.monotonic()
            if current is not None and current[0] > 0 and current == previous:
                stable_since = stable_since or now
                if now - stable_since >= settle_seconds:
                    return
            else:
                previous = current
                stable_since = (
                    now
                    if current is not None and current[0] > 0 and settle_seconds == 0
                    else None
                )
                if current is not None and current[0] > 0 and settle_seconds == 0:
                    return
            if now >= deadline:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Fusion Comp export file did not stabilize: {path.name}",
                )
            time.sleep(0.05)

    def _replace_motion_curve(self, input_object: Any, modifier: Any, motion: dict[str, Any]) -> None:
        if modifier is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Modifier did not read back: {motion['target']}")
        if motion.get("atom") == "point.curve" and self._get_attr(modifier, "TOOLS_RegID") == "Path":
            self._replace_point_path(input_object, motion)
            return
        setter = getattr(modifier, "SetKeyFrames", None)
        getter = getattr(modifier, "GetKeyFrames", None)
        if not callable(setter) or not callable(getter):
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "This Resolve build cannot replace native spline keys; dense fallback is forbidden",
                {"target": motion["target"]},
            )

        existing = getter()
        if not isinstance(existing, dict):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Spline keyframes unavailable: {motion['target']}")
        # Resolve's SetKeyFrames(..., True) merges records; it does not remove
        # omitted frames. Delete only old frames absent from the new plan, then
        # overwrite shared frames. Fusion can refuse deletion of the final key,
        # so seed the planned frame set before clearing obsolete defaults.
        planned_frames = {int(key["frame"]) for key in motion["keys"]}
        for key in motion["keys"]:
            input_object[int(key["frame"])] = point_to_fusion(key["value"])
        for raw_frame in list(existing):
            if int(raw_frame) in planned_frames:
                continue
            try:
                input_object[int(raw_frame)] = None
            except Exception as exc:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to clear existing spline key at {raw_frame}: {motion['target']}",
                ) from exc
        remaining = getter()
        unexpected_remaining = (
            {int(frame) for frame in remaining} - planned_frames
            if isinstance(remaining, dict)
            else set()
        )
        last_planned_frame = max(planned_frames)
        tail_guards = {
            frame
            for frame in unexpected_remaining
            if frame == last_planned_frame - 1 or frame > last_planned_frame
        }
        if unexpected_remaining - tail_guards or len(tail_guards) > 1:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Existing spline keys remained before sparse replacement: {motion['target']}",
                {"frames": sorted(unexpected_remaining)},
            )

        guard_frame = next(iter(tail_guards)) if tail_guards else None
        for key in motion["keys"]:
            frame = int(key["frame"])
            input_object[frame] = point_to_fusion(key["value"])
        if guard_frame is not None:
            input_object[guard_frame] = point_to_fusion(motion["keys"][-1]["value"])

        raw = getter()
        if not isinstance(raw, dict):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Spline keyframes unavailable after value write: {motion['target']}")
        raw_frames = {int(frame): frame for frame in raw}
        expected_frames = planned_frames | tail_guards
        if set(raw_frames) != expected_frames:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Sparse spline values did not produce the exact frame set: {motion['target']}",
                {
                    "missing_frames": sorted(expected_frames - set(raw_frames)),
                    "unexpected_frames": sorted(set(raw_frames) - expected_frames),
                },
            )

        for key in motion["keys"]:
            frame = int(key["frame"])
            actual_frame = raw_frames[frame]
            record = raw[actual_frame]
            if not isinstance(record, dict):
                record = {1: record}
            record.pop("LH", None)
            record.pop("RH", None)
            if key.get("lh") is not None:
                record["LH"] = self._fusion_handle(key["lh"])
            if key.get("rh") is not None:
                record["RH"] = self._fusion_handle(key["rh"])
            # Fusion applies Flags.Linear to the segment entering this key.
            # Motion Spec also stores a segment's easing on its destination.
            if key.get("ease") == "linear":
                self._set_linear_flag(record)
            else:
                self._clear_linear_flag(record)
            raw[actual_frame] = record
        if guard_frame is not None:
            actual_guard = raw_frames[guard_frame]
            guard_record = raw[actual_guard]
            if not isinstance(guard_record, dict):
                guard_record = {1: guard_record}
            guard_record.pop("LH", None)
            guard_record.pop("RH", None)
            self._set_linear_flag(guard_record)
            raw[actual_guard] = guard_record
        try:
            result = setter(raw, True)
        except TypeError:
            result = setter(raw)
        if result is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to replace spline keys: {motion['target']}")

        records = self._keyframe_records(input_object)
        read_frames = {record["frame"] for record in records}
        if read_frames != expected_frames:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Sparse spline replacement did not read back exactly: {motion['target']}",
                {
                    "missing_frames": sorted(expected_frames - read_frames),
                    "unexpected_frames": sorted(read_frames - expected_frames),
                },
            )
        by_frame = {record["frame"]: record for record in records}
        for index, key in enumerate(motion["keys"]):
            frame = int(key["frame"])
            if not self._motion_value_matches(by_frame[frame]["value"], key["value"]):
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Spline value did not read back: {motion['target']} at frame {frame}",
                    {"expected": key["value"], "actual": by_frame[frame]["value"]},
                )
            if index > 0 and key.get("ease") != "linear":
                previous = by_frame[int(motion["keys"][index - 1]["frame"])]
                if by_frame[frame].get("lh") is None or previous.get("rh") is None:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Bezier handles did not read back: {motion['target']} at frame {frame}",
                    )

    def _motion_value_matches(self, actual: Any, expected: Any) -> bool:
        if isinstance(expected, list):
            if isinstance(actual, dict):
                actual = [actual.get(index, actual.get(str(index))) for index in range(1, len(expected) + 1)]
            if not isinstance(actual, list) or len(actual) != len(expected):
                return False
            return all(self._motion_value_matches(left, right) for left, right in zip(actual, expected))
        if isinstance(expected, (int, float)) and not isinstance(expected, bool):
            try:
                return math.isclose(float(actual), float(expected), rel_tol=1e-7, abs_tol=1e-7)
            except (TypeError, ValueError):
                return False
        return actual == expected

    def _fusion_handle(self, handle: dict[str, Any]) -> dict[int, Any]:
        return {1: float(handle["frame"]), 2: point_to_fusion(handle["value"])}

    def _clear_linear_flag(self, record: dict[str, Any]) -> None:
        flags = record.get("Flags")
        if not isinstance(flags, dict):
            record.pop("Flags", None)
            return
        flags = {key: value for key, value in flags.items() if str(key).lower() != "linear"}
        if flags:
            record["Flags"] = flags
        else:
            record.pop("Flags", None)

    def _set_linear_flag(self, record: dict[str, Any]) -> None:
        flags = record.get("Flags")
        if not isinstance(flags, dict):
            flags = {}
        flags["Linear"] = True
        record["Flags"] = flags

    def _set_tool_input(
        self,
        tool_summary: dict,
        tool: Any,
        input_id: str,
        value: Any,
        dry_run: bool,
        prospective_font: str | None = None,
    ) -> dict:
        before, _ = self._resolve_input(tool, input_id)
        qualified_name = f"{tool_summary['name']}.{before['id']}"
        if not before["writable"]:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"Fusion input is not writable: {qualified_name}",
                {"reasons": before["write_restrictions"]},
            )

        requested = self._json_value(value, "value")
        requested = self._coerce_input_value(before, requested)
        self._validate_input_value(before, requested)
        self._validate_special_input(tool_summary, tool, before, requested, prospective_font)
        preview = {**before, "value": requested}
        if dry_run:
            return {
                "before": before,
                "after": preview,
                "would_set": True,
                "dry_run": True,
            }

        write_value = self._resolve_write_value(before, requested)
        expected_readback = self._json_value(write_value, "value")
        result = self._safe_call(tool, "SetInput", before["id"], write_value)
        if result is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Resolve rejected Fusion input write: {qualified_name}")

        after, _ = self._resolve_input(tool, before["id"])
        if not after["value_serializable"] or after["value"] != expected_readback:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Fusion input read-back verification failed: {qualified_name}",
                {"expected": expected_readback, "actual": after["value"]},
            )
        return {
            "before": before,
            "after": after,
            "set": True,
            "verified": True,
            "dry_run": False,
        }

    def _input_summary(self, tool: Any, input_id: str, input_object: Any) -> dict:
        raw_value = self._safe_call(tool, "GetInput", input_id)
        serializable, value = self._try_json_value(raw_value)
        external = self._attr_flag(input_object, "INPB_External")
        connected = self._attr_flag(input_object, "INPB_Connected")
        disabled = self._attr_flag(input_object, "INPB_Disabled")
        control = self._get_attr(input_object, "INPID_InputControl")
        data_type = self._get_attr(input_object, "INPS_DataType")
        restrictions = self._write_restrictions(
            external=external,
            connected=connected,
            disabled=disabled,
            control=control,
            data_type=data_type,
            value_serializable=serializable,
        )
        return {
            "id": input_id,
            "name": self._get_attr(input_object, "INPS_Name") or input_id,
            "data_type": data_type,
            "control": control,
            "value": value,
            "value_serializable": serializable,
            "connected": connected,
            "external": external,
            "disabled": disabled,
            "writable": not restrictions,
            "write_restrictions": restrictions,
            "min": self._json_optional(self._get_attr(input_object, "INPN_MinAllowed")),
            "max": self._json_optional(self._get_attr(input_object, "INPN_MaxAllowed")),
        }

    def _write_restrictions(
        self,
        *,
        external: bool,
        connected: bool,
        disabled: bool,
        control: Any,
        data_type: Any,
        value_serializable: bool,
    ) -> list[str]:
        restrictions = []
        if not external:
            restrictions.append("not_external")
        if connected:
            restrictions.append("connected")
        if disabled:
            restrictions.append("disabled")
        control_name = str(control or "").strip().lower()
        if not control_name:
            restrictions.append("no_input_control")
        elif control_name in self.UNSUPPORTED_CONTROLS:
            restrictions.append("unsupported_control")
        data_type_name = str(data_type or "").strip().lower()
        if data_type_name in self.UNSUPPORTED_DATA_TYPES:
            restrictions.append("unsupported_data_type")
        if not value_serializable:
            restrictions.append("value_not_json_serializable")
        return restrictions

    def _validate_input_value(self, input_summary: dict, value: Any) -> None:
        data_type = str(input_summary.get("data_type") or "").lower()
        if data_type in {"text", "fuid", "string"} and not isinstance(value, str):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{input_summary['id']} requires a JSON string")
        if data_type in {"number", "float", "int"} and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{input_summary['id']} requires a JSON number")
        if data_type in {"bool", "boolean"} and not isinstance(value, bool):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{input_summary['id']} requires a JSON boolean")
        if data_type == "point":
            if isinstance(value, list):
                coordinates = value
            elif isinstance(value, dict):
                coordinates = list(value.values())
            else:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{input_summary['id']} requires a JSON point array or object",
                )
            if len(coordinates) not in {2, 3} or any(
                isinstance(coordinate, bool)
                or not isinstance(coordinate, (int, float))
                or not math.isfinite(float(coordinate))
                for coordinate in coordinates
            ):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{input_summary['id']} requires two or three finite point coordinates",
                )
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            minimum = input_summary.get("min")
            maximum = input_summary.get("max")
            if isinstance(minimum, (int, float)) and value < minimum:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{input_summary['id']} must be >= {minimum}")
            if isinstance(maximum, (int, float)) and value > maximum:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{input_summary['id']} must be <= {maximum}")

    def _coerce_input_value(self, input_summary: dict, value: Any) -> Any:
        data_type = str(input_summary.get("data_type") or "").lower()
        control = str(input_summary.get("control") or "").lower()
        if data_type == "number" and control == "checkboxcontrol" and isinstance(value, bool):
            return 1.0 if value else 0.0
        return value

    def _resolve_write_value(self, input_summary: dict, value: Any) -> Any:
        if str(input_summary.get("data_type") or "").lower() != "point":
            return value
        if isinstance(value, list):
            return point_to_fusion(value)
        if not isinstance(value, dict):
            return value
        return {
            int(key) if isinstance(key, str) and key.isdigit() else key: coordinate
            for key, coordinate in value.items()
        }

    def _validate_special_input(
        self,
        tool_summary: dict,
        tool: Any,
        input_summary: dict,
        value: Any,
        prospective_font: str | None = None,
    ) -> None:
        if tool_summary.get("reg_id") != "TextPlus" or input_summary["id"] not in {"Font", "Style"}:
            return
        catalog = self._font_catalog()
        if input_summary["id"] == "Font":
            if value.casefold() not in catalog:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Font family is not installed: {value}",
                    {"hint": "Use fc-list : family to inspect installed font families."},
                )
            return

        family = prospective_font or self._safe_call(tool, "GetInput", "Font")
        styles = catalog.get(str(family).casefold())
        if styles is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Current Text+ font family is not installed: {family}")
        if styles and value.casefold() not in styles:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Font style is not installed for {family}: {value}",
                {"available_styles": sorted(styles)},
            )

    def _validate_declared_textplus_fonts(self, plan: dict[str, Any]) -> None:
        """Reject unresolved Text+ font targets before any graph mutation/import."""

        catalog = self._font_catalog()
        for tool in plan.get("tools", []):
            if tool.get("reg_id") != "TextPlus":
                continue
            inputs = tool.get("inputs", {})
            family = inputs.get("Font")
            style = inputs.get("Style")
            if family is None:
                continue
            if not isinstance(family, str) or not family.strip():
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Text+ Font must be a non-empty family name: {tool.get('id')}",
                )
            styles = catalog.get(family.casefold())
            if styles is None:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Font family is not installed: {family}",
                    {
                        "tool": tool.get("id"),
                        "hint": "Use fc-list : family to inspect installed font families.",
                    },
                )
            if style is None:
                continue
            if not isinstance(style, str) or not style.strip():
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Text+ Style must be a non-empty style name: {tool.get('id')}",
                )
            if styles and style.casefold() not in styles:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Font style is not installed for {family}: {style}",
                    {"tool": tool.get("id"), "available_styles": sorted(styles)},
                )

    def _font_catalog(self) -> dict[str, set[str]]:
        if self._font_catalog_cache is not None:
            return self._font_catalog_cache
        if self._provided_font_catalog is not None:
            self._font_catalog_cache = {
                family.casefold(): {style.casefold() for style in styles}
                for family, styles in self._provided_font_catalog.items()
            }
            return self._font_catalog_cache
        try:
            result = subprocess.run(
                ["fc-list", "-f", "%{family}\\t%{style}\\n", ":"],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError as exc:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Font validation requires the fc-list command",
            ) from exc
        if result.returncode != 0:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to enumerate installed fonts with fc-list",
                {"returncode": result.returncode, "stderr": result.stderr.strip()},
            )
        catalog: dict[str, set[str]] = {}
        for line in result.stdout.splitlines():
            families, _, styles = line.partition("\t")
            style_names = {style.strip().casefold() for style in styles.split(",") if style.strip()}
            for family in families.split(","):
                normalized = family.strip().casefold()
                if normalized:
                    catalog.setdefault(normalized, set()).update(style_names)
        self._font_catalog_cache = catalog
        return catalog

    def _get_attr(self, obj: Any, key: str) -> Any:
        method = getattr(obj, "GetAttrs", None)
        if method is None:
            return None
        try:
            value = method(key)
        except TypeError:
            attrs = method()
            return attrs.get(key) if isinstance(attrs, dict) else None
        if isinstance(value, dict):
            return value.get(key)
        return value

    def _attr_flag(self, obj: Any, key: str) -> bool:
        return bool(self._get_attr(obj, key))

    def _try_json_value(self, value: Any) -> tuple[bool, Any]:
        try:
            return True, json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
        except Exception:
            # Fusion PyRemoteObject values can raise non-standard exceptions while
            # json inspects their proxy class; any failed probe means non-writable.
            return False, None

    def _json_value(self, value: Any, field: str) -> Any:
        serializable, normalized = self._try_json_value(value)
        if not serializable:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be JSON serializable")
        return normalized

    def _json_optional(self, value: Any) -> Any:
        serializable, normalized = self._try_json_value(value)
        return normalized if serializable else None

    def _text_tools(self, comp: Any) -> dict[str, Any]:
        return {
            summary["name"]: tool
            for summary, tool in self._tool_records(comp)
            if summary["reg_id"] == "TextPlus"
        }

    def _text_summary(self, tool_name: str, tool: Any) -> dict:
        return {"name": tool_name, **{key: self._safe_call(tool, "GetInput", key) for key in self.TEXT_PLUS_INPUTS}}

    def _text_result(self, timeline: Any, item: Any, index: int, name: str) -> dict:
        tools = self._text_tools(self._fusion_comp(item, index, name))
        return {"timeline": self._timeline_summary(timeline), "item": self._item_summary(item), "comp": {"index": index, "name": name},
                "tools": [self._text_summary(tool_name, tool) for tool_name, tool in tools.items()], "count": len(tools)}

    def _set_text(self, timeline: Any, item: Any, index: int, name: str, changes: dict[str, Any], dry_run: bool) -> dict:
        tools = self._text_tools(self._fusion_comp(item, index, name))
        if not tools:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Fusion composition has no Text+ tool: {name}")
        before = [self._text_summary(tool_name, tool) for tool_name, tool in tools.items()]
        plans = []
        for tool_name, tool in tools.items():
            tool_summary = {"name": tool_name, "reg_id": "TextPlus", "display_name": tool_name}
            for key, value in changes.items():
                plans.append(
                    {
                        "tool": tool_name,
                        "input": key,
                        "tool_summary": tool_summary,
                        "tool_object": tool,
                    "value": value,
                }
            )
        prospective_font = changes.get("Font")
        previews = [
            {
                "tool": plan["tool"],
                "input": plan["input"],
                **self._set_tool_input(
                    plan["tool_summary"],
                    plan["tool_object"],
                    plan["input"],
                    plan["value"],
                    True,
                    prospective_font=prospective_font,
                ),
            }
            for plan in plans
        ]
        writes = previews
        if not dry_run:
            writes = [
                {
                    "tool": plan["tool"],
                    "input": plan["input"],
                    **self._set_tool_input(
                        plan["tool_summary"],
                        plan["tool_object"],
                        plan["input"],
                        plan["value"],
                        False,
                        prospective_font=prospective_font,
                    ),
                }
                for plan in plans
            ]
        return {
            **self._text_result(timeline, item, index, name),
            "changes": changes,
            "tools_before": before,
            "writes": writes,
            "dry_run": dry_run,
        }

    def _replace_point_path(self, input_object: Any, motion: dict[str, Any]) -> None:
        """Write a native sparse Path through its animated Point input.

        Resolve exposes full Get/SetKeyFrames records for Number BezierSpline
        modifiers, but Path modifiers only expose their Position output in some
        builds. Point assignment still creates native editable Path keys, so
        verify every planned sparse sample directly from the owning input.
        """
        planned_frames = [int(key["frame"]) for key in motion["keys"]]
        if len(planned_frames) != len(set(planned_frames)):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate Path keyframes: {motion['target']}")
        for key in motion["keys"]:
            frame = int(key["frame"])
            try:
                input_object[frame] = point_to_fusion(key["value"])
            except Exception as exc:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to write Path point at {frame}: {motion['target']}",
                ) from exc
        for key in motion["keys"]:
            frame = int(key["frame"])
            try:
                actual = input_object[frame]
            except Exception as exc:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to read back Path point at {frame}: {motion['target']}",
                ) from exc
            if not self._motion_value_matches(self._json_optional(actual), key["value"]):
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Path point read-back mismatch at {frame}: {motion['target']}",
                    {"expected": key["value"], "actual": self._json_optional(actual)},
                )

    def _validate_text_changes(self, text: str | None, font: str | None, style: str | None, size: float | None) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        for key, value, field in (("StyledText", text, "text"), ("Font", font, "font"), ("Style", style, "style")):
            if value is not None:
                changes[key] = self._validate_text(value, field)
        if size is not None:
            try:
                value = float(size)
            except (TypeError, ValueError) as exc:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "size must be a number") from exc
            if value <= 0:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "size must be greater than zero")
            changes["Size"] = value
        if not changes:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Provide at least one of: text, font, style, size")
        return changes

    def _resolve_comp_selector(self, item: Any, comp_index: int | None, comp_name: str | None) -> tuple[int, str]:
        if comp_index is not None and comp_name:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Use only one comp selector: --comp-index or --comp-name")
        names = self._comp_names(item)
        if not names:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, "Timeline item has no Fusion compositions")
        if comp_name:
            comp_name = self._validate_text(comp_name, "comp_name")
            if comp_name not in names:
                raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion composition not found: {comp_name}", {"comps": names})
            return names.index(comp_name) + 1, comp_name
        index = self._validate_positive_int(comp_index or 1, "comp_index")
        if index > len(names):
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Fusion composition index not found: {index}", {"count": len(names)})
        return index, names[index - 1]

    def _comp_summary(self, item: Any, index: int, name: str) -> dict:
        return {
            "index": index,
            "name": name,
            "available": self._safe_call(item, "GetFusionCompByName", name) is not None
            or self._safe_call(item, "GetFusionCompByIndex", index) is not None,
        }

    def _resolve_timeline(self, timeline_name: str | None = None) -> Any:
        if timeline_name:
            project = self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_text(timeline_name, "timeline_name"))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        for index in range(1, self._safe_int(self._safe_call(project, "GetTimelineCount")) + 1):
            timeline = self._safe_call(project, "GetTimelineByIndex", index)
            if timeline is not None and self._safe_call(timeline, "GetName") == name:
                return timeline
        return None

    def _items_in_track(self, timeline: Any, track_type: str, track_index: int) -> list[Any]:
        items = self._safe_call(timeline, "GetItemListInTrack", track_type, track_index)
        if items is None:
            return []
        return list(items)

    def _timeline_summary(self, timeline: Any) -> dict:
        return {
            "name": self._safe_call(timeline, "GetName"),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "width": self._safe_call(timeline, "GetSetting", "timelineResolutionWidth"),
            "height": self._safe_call(timeline, "GetSetting", "timelineResolutionHeight"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }

    def _item_summary(self, item: Any) -> dict:
        track_type, track_index = self._track_type_and_index(item)
        return {
            "id": self._item_id(item),
            "name": self._safe_call(item, "GetName"),
            "start_frame": self._call_frame_method(item, "GetStart"),
            "end_frame": self._call_frame_method(item, "GetEnd"),
            "duration": self._call_frame_method(item, "GetDuration"),
            "track_type": track_type,
            "track_index": track_index,
        }

    def _track_type_and_index(self, item: Any) -> tuple[str | None, int | None]:
        pair = self._safe_call(item, "GetTrackTypeAndIndex")
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            return pair[0], pair[1]
        return self._safe_call(item, "GetTrackType"), self._safe_call(item, "GetTrackIndex")

    def _item_id(self, item: Any) -> str | None:
        return self._safe_call(item, "GetUniqueId") or self._safe_call(item, "GetMediaHash")

    def _validate_track_type(self, track_type: str) -> str:
        track_type = self._validate_text(track_type, "track_type").lower()
        if track_type not in self.TRACK_TYPES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "track_type must be video, audio, or subtitle",
                {"track_type": track_type, "valid_track_types": list(self.TRACK_TYPES)},
            )
        return track_type

    def _validate_track_exists(self, timeline: Any, track_type: str, track_index: int) -> None:
        count = self._safe_int(self._safe_call(timeline, "GetTrackCount", track_type))
        if track_index > count:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Track does not exist: {track_type} {track_index}",
                {"track_type": track_type, "track_index": track_index, "track_count": count},
            )

    def _validate_input_path(self, file_path: str, field: str) -> Path:
        value = self._validate_text(file_path, field)
        path = Path(value).expanduser().resolve()
        if not path.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} does not exist: {path}")
        return path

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

    def _fusion_quick_look_timecode(self, timeline: Any, timeline_frame: int) -> str:
        raw_fps = str(self._safe_call(timeline, "GetSetting", "timelineFrameRate") or "25")
        start_timecode = str(self._safe_call(timeline, "GetStartTimecode") or "00:00:00:00")
        if ";" in start_timecode or "DF" in raw_fps.upper():
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Fusion quick-look does not yet support drop-frame timecode",
                {"frame_rate": raw_fps, "start_timecode": start_timecode},
            )
        try:
            fps_value = float(raw_fps.split()[0])
            fps = round(fps_value)
        except (ValueError, IndexError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid timeline frame rate") from exc
        if not math.isclose(fps_value, fps, abs_tol=1e-6) or fps not in {24, 25, 30}:
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Fusion quick-look currently supports integer 24/25/30fps timelines",
                {"frame_rate": raw_fps},
            )
        parts = start_timecode.split(":")
        if len(parts) != 4:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid timeline start timecode")
        try:
            hours, minutes, seconds, frames = (int(part) for part in parts)
        except ValueError as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid timeline start timecode") from exc
        start_frames = (((hours * 60) + minutes) * 60 + seconds) * fps + frames
        timeline_start = self._safe_int(self._safe_call(timeline, "GetStartFrame"))
        absolute = start_frames + int(timeline_frame) - timeline_start
        seconds, frames = divmod(absolute, fps)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"

    def _wait_for_quick_look_png(self, path: Path, settle_seconds: float) -> None:
        deadline = time.monotonic() + 10.0
        previous: tuple[int, int] | None = None
        stable_since: float | None = None
        while True:
            try:
                current = (path.stat().st_size, path.stat().st_mtime_ns)
            except OSError:
                current = None
            now = time.monotonic()
            if current is not None and current[0] > 0 and current == previous:
                stable_since = stable_since or now
                if now - stable_since >= settle_seconds:
                    return
            else:
                previous = current
                stable_since = (
                    now
                    if current is not None and current[0] > 0 and settle_seconds == 0
                    else None
                )
                if stable_since is not None:
                    return
            if now >= deadline:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Fusion quick-look PNG did not stabilize",
                    {"path": str(path)},
                )
            time.sleep(0.05)

    def _inspect_quick_look_png(self, path: Path) -> dict[str, Any]:
        data = path.read_bytes()
        if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion quick-look output is not a valid PNG",
                {"path": str(path), "bytes": len(data)},
            )
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        if width <= 0 or height <= 0 or b"IEND" not in data:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Fusion quick-look PNG is incomplete",
                {"path": str(path), "width": width, "height": height},
            )
        return {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "width": width,
            "height": height,
            "png_signature": True,
        }

    def _restore_quick_look_state(
        self,
        resolve: Any,
        project: Any,
        target_timeline: Any,
        target_timecode: Any,
        previous_timeline: Any,
        previous_timecode: Any,
        previous_page: Any,
    ) -> None:
        if target_timecode is not None and self._safe_call(
            target_timeline, "SetCurrentTimecode", target_timecode
        ) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore quick-look target playhead")
        if previous_timeline is not None:
            if self._safe_call(project, "SetCurrentTimeline", previous_timeline) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore current timeline")
            if previous_timecode is not None and self._safe_call(
                previous_timeline, "SetCurrentTimecode", previous_timecode
            ) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore current playhead")
        if previous_page and self._safe_call(resolve, "OpenPage", previous_page) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to restore Resolve page")

    def _validate_positive_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 1")
        return number

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _call_frame_method(self, item: Any, method_name: str) -> Any:
        method = getattr(item, method_name, None)
        if method is None:
            return None
        try:
            return method(False)
        except TypeError:
            return method()

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        if obj is None:
            return None
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _numeric_equal(self, actual: Any, expected: Any) -> bool:
        try:
            return abs(float(actual) - float(expected)) <= 1e-9
        except (TypeError, ValueError):
            return False

    def _safe_int(self, value: Any) -> int:
        if value is None:
            return 0
        return int(value)
