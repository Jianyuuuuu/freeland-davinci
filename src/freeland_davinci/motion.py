from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable

from freeland_davinci.motion_best_practices import lint_motion_best_practices
from freeland_davinci.resolve import DavinciError, ErrorCode


SUPPORTED_TOOL_REG_IDS = {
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

# Stable v1 port contracts for the promoted high-frequency Tool set. `Output`
# is accepted as the main-output alias and resolved to OUTS_ID at apply time.
TOOL_PORTS: dict[str, dict[str, set[str]]] = {
    "Background": {
        "inputs": {
            "UseFrameFormatSettings", "Width", "Height", "Depth", "PixelAspect",
            "TopLeftRed", "TopLeftGreen", "TopLeftBlue", "TopLeftAlpha",
            "TopRightRed", "TopRightGreen", "TopRightBlue", "TopRightAlpha",
            "BottomLeftRed", "BottomLeftGreen", "BottomLeftBlue", "BottomLeftAlpha",
            "BottomRightRed", "BottomRightGreen", "BottomRightBlue", "BottomRightAlpha",
            "EffectMask", "GradientType", "Start", "End",
        },
        "outputs": {"Output"},
    },
    "TextPlus": {
        "inputs": {
            "UseFrameFormatSettings", "Width", "Height", "Depth", "PixelAspect",
            "StyledText", "Font", "Style", "Size", "Center", "LayoutType", "Alignment",
            "HorizontalJustification", "HorizontalLeftCenterRight", "VerticalJustification",
            "CharacterSpacing", "LineSpacing",
            "Red1", "Green1", "Blue1", "Alpha1", "ShadingElements", "EffectMask",
        },
        "outputs": {"Output"},
    },
    "Transform": {
        "inputs": {"Input", "Center", "Pivot", "Size", "Aspect", "Angle", "Edges", "FilterMethod", "EffectMask"},
        "outputs": {"Output"},
    },
    "Merge": {
        "inputs": {"Background", "Foreground", "EffectMask", "Blend", "ApplyMode", "Operator", "Gain", "BurnIn", "PerformDepthMerge"},
        "outputs": {"Output"},
    },
    "RectangleMask": {
        "inputs": {
            "Center", "Width", "Height", "Angle", "CornerRadius", "SoftEdge",
            "BorderWidth", "Invert", "Solid", "MaskWidth", "MaskHeight",
            "PixelAspect", "UseFrameFormatSettings",
        },
        "outputs": {"Output", "Mask"},
    },
    "EllipseMask": {
        "inputs": {
            "Center", "Width", "Height", "Angle", "SoftEdge", "BorderWidth",
            "Invert", "Solid", "MaskWidth", "MaskHeight", "PixelAspect",
            "UseFrameFormatSettings",
        },
        "outputs": {"Output", "Mask"},
    },
    "PolygonMask": {
        "inputs": {
            "Polyline", "Center", "SoftEdge", "BorderWidth", "Invert", "Solid",
            "MaskWidth", "MaskHeight", "PixelAspect", "UseFrameFormatSettings",
        },
        "outputs": {"Output", "Mask"},
    },
    "Blur": {
        "inputs": {"Input", "EffectMask", "XBlurSize", "YBlurSize", "LockXY", "Blend", "Filter"},
        "outputs": {"Output"},
    },
    "Glow": {
        "inputs": {"Input", "EffectMask", "GlowSize", "Gain", "Blend", "Threshold", "ClippingMode"},
        "outputs": {"Output"},
    },
    "Loader": {
        "inputs": {
            "GlobalIn", "GlobalOut", "ClipTimeStart", "ClipTimeEnd",
            "HoldFirstFrame", "HoldLastFrame", "Loop", "MissingFrames",
        },
        "outputs": {"Output"},
    },
    "MediaOut": {"inputs": {"Input"}, "outputs": set()},
}

PHASES = ("build", "breathe", "resolve")
SCENE_TRANSITION_STRATEGIES = ("transition-owned", "explicit-exit", "cut")
SCENE_TRANSITION_OWNERSHIPS = ("transition-owned", "explicit-exit")
SCENE_TRANSITION_RELATIONS = (
    "continuation",
    "topic-change",
    "disruption",
    "hero-reveal",
    "closure",
)
SCENE_TRANSITION_FAMILIES = ("cut", "crossfade", "push", "iris", "zoom-blur")
SCENE_TRANSITION_DIRECTIONS = ("left", "right", "up", "down", "center")
_TIME_RE = re.compile(r"^(?P<base>[A-Za-z_][A-Za-z0-9_]*|end)?(?P<offset>[+-].+)?$")
_NUMBER_TIME_RE = re.compile(r"^(?P<value>-?(?:\d+(?:\.\d*)?|\.\d+))(?P<unit>s|f)$")
_CUBIC_RE = re.compile(
    r"^cubic-bezier\(\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*"
    r"(-?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*"
    r"(-?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*"
    r"(-?(?:\d+(?:\.\d*)?|\.\d+))\s*\)$"
)


# CSS-compatible control points. Fusion receives these as sparse, segment-local
# LH/RH offsets; no curve is sampled frame by frame.
EASING_BEZIERS: dict[str, tuple[float, float, float, float]] = {
    "linear": (0.0, 0.0, 1.0, 1.0),
    "sine.in": (0.47, 0.0, 0.745, 0.715),
    "sine.out": (0.39, 0.575, 0.565, 1.0),
    "sine.inOut": (0.445, 0.05, 0.55, 0.95),
    "power2.in": (0.55, 0.085, 0.68, 0.53),
    "power2.out": (0.25, 0.46, 0.45, 0.94),
    "power2.inOut": (0.455, 0.03, 0.515, 0.955),
    "power3.in": (0.55, 0.055, 0.675, 0.19),
    "power3.out": (0.215, 0.61, 0.355, 1.0),
    "power3.inOut": (0.645, 0.045, 0.355, 1.0),
    "power4.in": (0.895, 0.03, 0.685, 0.22),
    "power4.out": (0.165, 0.84, 0.44, 1.0),
    "power4.inOut": (0.77, 0.0, 0.175, 1.0),
    "expo.in": (0.95, 0.05, 0.795, 0.035),
    "expo.out": (0.19, 1.0, 0.22, 1.0),
    "expo.inOut": (1.0, 0.0, 0.0, 1.0),
    # Sparse Bezier fallbacks for Back remain semantic approximations. The
    # preferred backend for all named easings is Fusion Anim Curves.
    "back.in": (0.6, -0.28, 0.735, 0.045),
    "back.out": (0.175, 0.885, 0.32, 1.275),
    "back.inOut": (0.68, -0.55, 0.265, 1.55),
}

ANIM_CURVES_EASINGS: dict[str, tuple[str, str]] = {
    "linear": ("linear", "none"),
    "sine.in": ("sine", "in"),
    "sine.out": ("sine", "out"),
    "sine.inOut": ("sine", "in_out"),
    "power2.in": ("quad", "in"),
    "power2.out": ("quad", "out"),
    "power2.inOut": ("quad", "in_out"),
    "power3.in": ("cubic", "in"),
    "power3.out": ("cubic", "out"),
    "power3.inOut": ("cubic", "in_out"),
    "power4.in": ("quart", "in"),
    "power4.out": ("quart", "out"),
    "power4.inOut": ("quart", "in_out"),
    "expo.in": ("expo", "in"),
    "expo.out": ("expo", "out"),
    "expo.inOut": ("expo", "in_out"),
    "back.in": ("back", "in"),
    "back.out": ("back", "out"),
    "back.inOut": ("back", "in_out"),
    "bounce.in": ("bounce", "in"),
    "bounce.out": ("bounce", "out"),
    "bounce.inOut": ("bounce", "in_out"),
    "elastic.in": ("elastic", "in"),
    "elastic.out": ("elastic", "out"),
    "elastic.inOut": ("elastic", "in_out"),
}

CURVE_ATOMS = {"number.curve", "point.curve", "path.progress"}
CAPABILITY_ANIM_CURVES = "modifier.anim_curves"
CAPABILITY_BEZIER_SPLINE = "spline.bezier_sparse"
CAPABILITY_PATH_GEOMETRY = "path.geometry"
CAPABILITY_PATH_PROGRESS = "path.progress"

LAYOUT_STYLE_08 = "08-horizontal"
LAYOUT_08_X_STEP = 1.4
LAYOUT_08_FLOW_X_UNIT = 110.0
LAYOUT_08_FLOW_Y_UNIT = 33.0
LAYOUT_08_ROWS = {
    "main": 0.0,
    "source": -2.0,
    "mask": -3.6,
    "modifier": -5.0,
}
_DEFAULT_TOOL_NAME_RE = re.compile(
    r"^(?:Background|Text|TextPlus|Transform|Merge|RectangleMask|EllipseMask|PolygonMask|Blur|Glow|Path)\d+$"
)


@dataclass(frozen=True)
class TimeValue:
    seconds: float
    frames: int
    source: str


def load_motion_spec(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Motion Spec does not exist: {source}")
    text = source.read_text(encoding="utf-8")
    try:
        if source.suffix.lower() == ".json":
            payload = json.loads(text)
        else:
            try:
                import yaml  # type: ignore[import-not-found]
            except ModuleNotFoundError as exc:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "YAML Motion Specs require PyYAML; JSON specs remain available",
                ) from exc
            payload = yaml.safe_load(text)
    except DavinciError:
        raise
    except Exception as exc:
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid Motion Spec: {exc}") from exc
    if not isinstance(payload, dict):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Motion Spec root must be an object")
    return payload


class MotionCompiler:
    """Validate and compile a declarative Motion Spec into an immutable JSON plan."""

    def __init__(
        self,
        fps: float,
        *,
        comp_start: int = 0,
        comp_end: int | None = None,
        frame_width: int | None = None,
        frame_height: int | None = None,
    ):
        if not math.isfinite(float(fps)) or float(fps) <= 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "fps must be greater than zero")
        self.fps = float(fps)
        self.comp_start = int(comp_start)
        self.comp_end = int(comp_end) if comp_end is not None else None
        if (frame_width is None) != (frame_height is None):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "frame_width and frame_height must be supplied together",
            )
        if frame_width is not None:
            if (
                isinstance(frame_width, bool)
                or isinstance(frame_height, bool)
                or int(frame_width) <= 0
                or int(frame_height) <= 0
            ):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "frame_width and frame_height must be positive integers",
                )
            self.frame_width = int(frame_width)
            self.frame_height = int(frame_height)
        else:
            self.frame_width = None
            self.frame_height = None

    def validate(self, spec: dict[str, Any]) -> dict[str, Any]:
        return self.compile(spec, validate_only=True)

    def compile(
        self,
        spec: dict[str, Any],
        *,
        validate_only: bool = False,
        mode: str | None = None,
        spec_path: str | None = None,
    ) -> dict[str, Any]:
        if mode not in {None, "create", "patch"}:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "mode must be create or patch")
        self._require_keys(spec, {"schema_version"}, "Motion Spec")
        if spec.get("schema_version") != 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "schema_version must be 1")

        composition = self._mapping(spec.get("composition", {}), "composition")
        frame_width, frame_height, frame_format_source = self._compile_frame_size(
            composition.get("frame_size", "inherit")
        )
        range_spec = self._mapping(composition.get("range", {}), "composition.range")
        range_start = self._duration(range_spec.get("start", "0s"), "composition.range.start")
        range_end_source = range_spec.get("end")
        duration_source = composition.get("duration")
        if duration_source is not None and range_end_source is not None:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Use composition.duration or composition.range.end, not both",
            )
        duration_frames = (
            self._duration_frame_count(duration_source, "composition.duration")
            if duration_source is not None
            else None
        )
        if duration_frames is not None:
            range_end = range_start + (duration_frames - 1) / self.fps
        elif range_end_source is None and self.comp_end is None:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "composition.duration or composition.range.end is required when no target Comp range is available",
            )
        else:
            range_end = (
                self._duration(range_end_source, "composition.range.end")
                if range_end_source is not None
                else (self.comp_end - self.comp_start) / self.fps
            )
        if range_start < 0 or range_end < range_start:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "composition.range must have a positive duration")
        requested_start_frame = self._frame(range_start)
        requested_end_frame = self._frame(range_end)
        requested_frames = requested_end_frame - requested_start_frame + 1
        if self.comp_end is not None:
            target_frames = self.comp_end - self.comp_start + 1
            if requested_frames != target_frames:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Motion Spec duration does not match the target Fusion composition; the documented API cannot trim the TimelineItem",
                    {
                        "reason": "DURATION_MISMATCH",
                        "requested_frames": requested_frames,
                        "target_frames": target_frames,
                        "target_global_range": [self.comp_start, self.comp_end],
                        "resolution": "Create or trim the timeline item to the requested duration before applying Fusion nodes",
                    },
                )
            if (requested_start_frame, requested_end_frame) != (self.comp_start, self.comp_end):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Motion Spec range does not match the target Fusion GlobalRange",
                    {
                        "reason": "COMP_RANGE_MISMATCH",
                        "requested_global_range": [requested_start_frame, requested_end_frame],
                        "target_global_range": [self.comp_start, self.comp_end],
                        "resolution": "Use a clip-local composition.range.start of 0f for the target Comp",
                    },
                )

        labels = self._resolve_labels(self._mapping(spec.get("labels", {}), "labels"), range_end)
        scenes = self._compile_scenes(
            self._sequence(spec.get("scenes", []), "scenes"),
            labels,
            range_end,
        )
        scenes_by_id = {scene["id"]: scene for scene in scenes}
        layout = self._compile_layout(spec.get("layout"))
        if mode == "create" and layout is None:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"create mode requires layout.style: {LAYOUT_STYLE_08}",
            )
        tools, tool_ids = self._compile_tools(
            self._sequence(spec.get("tools", []), "tools"),
            layout,
            mode=mode,
            spec_path=spec_path,
            range_start_frame=requested_start_frame,
            range_end_frame=requested_end_frame,
            frame_width=frame_width,
            frame_height=frame_height,
        )
        tool_reg_ids = {tool["id"]: tool["reg_id"] for tool in tools}
        design = self._compile_design(spec.get("design"), tool_ids, tool_reg_ids)
        links = self._compile_links(self._sequence(spec.get("links", []), "links"), tool_ids, tool_reg_ids)
        paths = self._compile_paths(
            self._sequence(spec.get("paths", []), "paths"),
            tool_ids,
            tool_reg_ids,
            frame_width=frame_width,
            frame_height=frame_height,
        )
        paths_by_id = {path["id"]: path for path in paths}
        motions = self._compile_motions(
            self._sequence(spec.get("motions", []), "motions"),
            labels,
            range_end,
            tool_ids,
            tool_reg_ids,
            paths_by_id,
            scenes_by_id,
        )
        motions = self._expand_sequences(
            motions,
            self._sequence(spec.get("sequences", []), "sequences"),
            labels,
            range_end,
            tool_ids,
        )
        motions = sorted(motions, key=lambda motion: (motion["start_frame"], motion["target"], motion["id"]))
        self._validate_input_ownership(tools, links, paths, motions)
        conflicts = self._motion_conflicts(motions)
        if conflicts:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Two motions occupy the same Fusion Tool/Input time range",
                {"conflicts": conflicts},
            )
        assertions = self._compile_assertions(
            self._sequence(spec.get("assertions", []), "assertions"),
            labels,
            range_end,
            motions,
            tool_ids,
            tool_reg_ids,
        )
        warnings = self._lint(motions, links, tools, range_end)
        if layout is None and links:
            warnings.append(
                {
                    "code": "LAYOUT_STANDARD_MISSING",
                    "message": "New Fusion graphs should declare layout.style: 08-horizontal",
                }
            )
        unsupported = sorted(
            {
                tool["reg_id"]
                for tool in tools
                if tool["capability"] == "experimental"
            }
        )
        key_count = sum(len(motion["keys"]) for motion in motions)
        capability_requirements = [
            path["capability_requirements"] for path in paths
        ] + [motion["capability_requirements"] for motion in motions]
        capability_requirements.sort(key=lambda item: (item["scope"], item["id"]))
        result = {
            "schema_version": 1,
            "fps": self.fps,
            "frame_format": (
                None
                if frame_width is None
                else {
                    "width": frame_width,
                    "height": frame_height,
                    "pixel_aspect": [1, 1],
                    "source": frame_format_source,
                }
            ),
            "range": {
                "start_seconds": range_start,
                "end_seconds": range_end,
                "start_frame": requested_start_frame,
                "end_frame": requested_end_frame,
                "duration_frames": requested_frames,
                "duration_seconds": requested_frames / self.fps,
            },
            "labels": labels,
            "scenes": scenes,
            "design": design,
            "layout": layout,
            "tools": tools,
            "links": links,
            "paths": paths,
            "motions": motions,
            "assertions": assertions,
            "capability_requirements": capability_requirements,
            "summary": {
                "tool_count": len(tools),
                "link_count": len(links),
                "path_count": len(paths),
                "scene_count": len(scenes),
                "motion_count": len(motions),
                "assertion_count": len(assertions),
                "keyframe_count": key_count,
                "capability_requirement_count": len(capability_requirements),
                "dense_keyframes_generated": False,
            },
            "warnings": [],
            "experimental_reg_ids": unsupported,
            "validated": True,
            "validate_only": validate_only,
        }
        best_practices = lint_motion_best_practices(
            spec,
            result,
            existing_findings=warnings,
            spec_path=spec_path or "<memory>",
        )
        result["warnings"] = best_practices["findings"]
        result["best_practices"] = best_practices
        return json.loads(json.dumps(result, ensure_ascii=False, sort_keys=True))

    def _validate_input_ownership(
        self,
        tools: list[dict[str, Any]],
        links: list[dict[str, str]],
        paths: list[dict[str, Any]],
        motions: list[dict[str, Any]],
    ) -> None:
        """Reject ambiguous Fusion input sources before connecting Resolve."""

        owners: dict[str, dict[str, list[str]]] = {}

        def add(target: str, category: str, source: str) -> None:
            owners.setdefault(target, {}).setdefault(category, []).append(source)

        for tool in tools:
            for input_id in tool.get("inputs", {}):
                add(
                    f"{tool['id']}.{input_id}",
                    "static",
                    f"tools.{tool['id']}.inputs.{input_id}",
                )
        for index, link in enumerate(links):
            add(link["to"], "link", f"links[{index}] from {link['from']}")
        for path in paths:
            add(path["target"], "path", f"path {path['id']}")
        for motion in motions:
            add(motion["target"], "animation", f"motion {motion['id']}")

        conflicts = [
            {
                "target": target,
                "categories": sorted(categories),
                "sources": {
                    category: sources
                    for category, sources in sorted(categories.items())
                },
            }
            for target, categories in sorted(owners.items())
            if len(categories) > 1
        ]
        if conflicts:
            first = conflicts[0]
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Fusion input has conflicting source ownership: {first['target']}",
                {"conflicts": conflicts},
            )

    def _compile_frame_size(self, raw: Any) -> tuple[int | None, int | None, str | None]:
        if raw == "inherit":
            return self.frame_width, self.frame_height, (
                "target_timeline" if self.frame_width is not None else None
            )
        if (
            not isinstance(raw, list)
            or len(raw) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in raw)
        ):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "composition.frame_size must be inherit or [width, height] positive integers",
            )
        width, height = raw
        if self.frame_width is not None and (width, height) != (self.frame_width, self.frame_height):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Motion Spec frame_size does not match target timeline",
                {
                    "motion_spec": [width, height],
                    "target_timeline": [self.frame_width, self.frame_height],
                },
            )
        return width, height, "motion_spec"

    def _compile_scenes(
        self,
        raw_scenes: list[Any],
        labels: dict[str, dict[str, Any]],
        range_end: float,
    ) -> list[dict[str, Any]]:
        scenes: list[dict[str, Any]] = []
        ids: set[str] = set()
        for index, raw in enumerate(raw_scenes):
            field = f"scenes[{index}]"
            scene = self._mapping(raw, field)
            scene_id = self._identifier(scene.get("id"), f"{field}.id")
            if scene_id in ids:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate scene id: {scene_id}")
            ids.add(scene_id)
            start = self._time(scene.get("start"), labels, range_end, f"{field}.start")
            end = self._time(scene.get("end"), labels, range_end, f"{field}.end")
            if end.frames <= start.frames:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.end must be after start")
            if start.frames < 0 or end.frames > self._frame(range_end):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must fit composition.range")
            transition = None
            raw_transition = scene.get("transition")
            if raw_transition is not None:
                transition_value = self._mapping(raw_transition, f"{field}.transition")
                supported = {
                    "strategy",
                    "ownership",
                    "relation",
                    "family",
                    "duration",
                    "direction",
                    "rationale",
                }
                unknown = sorted(set(transition_value) - supported)
                if unknown:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition has unsupported fields: {', '.join(unknown)}",
                    )
                strategy = transition_value.get("strategy")
                if strategy is not None and strategy not in SCENE_TRANSITION_STRATEGIES:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.strategy must be one of {SCENE_TRANSITION_STRATEGIES}",
                    )
                ownership = transition_value.get("ownership")
                if ownership is not None and ownership not in SCENE_TRANSITION_OWNERSHIPS:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.ownership must be one of {SCENE_TRANSITION_OWNERSHIPS}",
                    )
                if strategy is None and ownership is None:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition requires ownership or legacy strategy",
                    )

                family = transition_value.get("family")
                if family is not None and family not in SCENE_TRANSITION_FAMILIES:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.family must be one of {SCENE_TRANSITION_FAMILIES}",
                    )
                legacy_ownership = "transition-owned" if strategy == "cut" else strategy
                legacy_family = "cut" if strategy == "cut" else None
                if ownership is not None and legacy_ownership is not None and ownership != legacy_ownership:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition ownership conflicts with legacy strategy",
                    )
                if family is not None and legacy_family is not None and family != legacy_family:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition family conflicts with legacy cut strategy",
                    )
                ownership = ownership or legacy_ownership
                family = family or legacy_family

                relation = transition_value.get("relation")
                if relation is not None and relation not in SCENE_TRANSITION_RELATIONS:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.relation must be one of {SCENE_TRANSITION_RELATIONS}",
                    )
                direction = transition_value.get("direction")
                if direction is not None and direction not in SCENE_TRANSITION_DIRECTIONS:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.direction must be one of {SCENE_TRANSITION_DIRECTIONS}",
                    )
                rationale = transition_value.get("rationale")
                if rationale is not None and (not isinstance(rationale, str) or not rationale.strip()):
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{field}.transition.rationale must be a non-empty string",
                    )

                raw_duration = transition_value.get("duration")
                duration_frames: int | None = None
                duration_seconds: float | None = None
                if family is None:
                    if raw_duration is not None or direction is not None:
                        raise DavinciError(
                            ErrorCode.INVALID_ARGUMENT,
                            f"{field}.transition duration/direction requires a family",
                        )
                else:
                    if family == "cut":
                        if ownership != "transition-owned":
                            raise DavinciError(
                                ErrorCode.INVALID_ARGUMENT,
                                f"{field}.transition cut must be transition-owned",
                            )
                        if direction is not None:
                            raise DavinciError(
                                ErrorCode.INVALID_ARGUMENT,
                                f"{field}.transition cut cannot declare direction",
                            )
                        if raw_duration is not None and self._duration(raw_duration, f"{field}.transition.duration") != 0:
                            raise DavinciError(
                                ErrorCode.INVALID_ARGUMENT,
                                f"{field}.transition cut duration must be 0",
                            )
                        if not rationale and relation != "disruption":
                            raise DavinciError(
                                ErrorCode.INVALID_ARGUMENT,
                                f"{field}.transition hard cut requires rationale or relation=disruption",
                            )
                        raw_duration = 0 if raw_duration is None else raw_duration
                        duration_frames = 0
                        duration_seconds = 0.0
                    else:
                        if raw_duration is not None:
                            duration_seconds = self._duration(raw_duration, f"{field}.transition.duration")
                            duration_frames = self._round_frame(duration_seconds)
                            if duration_seconds <= 0 or duration_frames <= 0:
                                raise DavinciError(
                                    ErrorCode.INVALID_ARGUMENT,
                                    f"{field}.transition {family} duration must be at least one frame",
                                )

                normalized_strategy = "cut" if family == "cut" else ownership
                transition = {
                    "strategy": normalized_strategy,
                    "ownership": ownership,
                    "relation": relation,
                    "family": family,
                    "duration": raw_duration,
                    "duration_frames": duration_frames,
                    "duration_seconds": duration_seconds,
                    "direction": direction,
                    "rationale": rationale,
                }
            scenes.append(
                {
                    "id": scene_id,
                    "start": scene["start"],
                    "end": scene["end"],
                    "start_frame": start.frames,
                    "end_frame": end.frames,
                    "start_seconds": start.seconds,
                    "end_seconds": end.seconds,
                    "transition": transition,
                }
            )
        scenes.sort(key=lambda scene: (scene["start_frame"], scene["end_frame"], scene["id"]))
        for previous, current in zip(scenes, scenes[1:]):
            if current["start_frame"] < previous["end_frame"]:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Scene ranges cannot overlap",
                    {
                        "scenes": [previous["id"], current["id"]],
                        "overlap_frames": [current["start_frame"], previous["end_frame"]],
                    },
                )
        return scenes

    def _compile_design(
        self,
        raw_design: Any,
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
    ) -> dict[str, Any]:
        if raw_design is None:
            return {}
        design = self._mapping(raw_design, "design")
        supported = {"palette", "focal_points", "layers", "typography", "visual_priority"}
        unknown = sorted(set(design) - supported)
        if unknown:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Unknown design field(s): {', '.join(unknown)}",
            )
        result: dict[str, Any] = {}
        palette = design.get("palette")
        if palette is not None:
            result["palette"] = self._json_value(self._mapping(palette, "design.palette"), "design.palette")
        for field in ("focal_points", "visual_priority"):
            value = design.get(field)
            if value is not None:
                result[field] = self._design_tool_list(value, f"design.{field}", tool_ids)
        layers = design.get("layers")
        if layers is not None:
            raw_layers = self._mapping(layers, "design.layers")
            result["layers"] = {
                str(role): self._design_tool_list(value, f"design.layers.{role}", tool_ids)
                for role, value in raw_layers.items()
            }
        typography = design.get("typography")
        if typography is not None:
            raw_typography = self._mapping(typography, "design.typography")
            compiled_typography: dict[str, Any] = {}
            for role, raw_role in raw_typography.items():
                role_id = self._identifier(role, f"design.typography.{role}")
                role_value = self._mapping(raw_role, f"design.typography.{role_id}")
                role_tools = self._design_tool_list(
                    role_value.get("tools"),
                    f"design.typography.{role_id}.tools",
                    tool_ids,
                )
                non_text = [tool for tool in role_tools if tool_reg_ids.get(tool) != "TextPlus"]
                if non_text:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Typography role {role_id} must reference TextPlus Tools",
                        {"tools": non_text},
                    )
                min_read = role_value.get("min_read_seconds")
                if (
                    isinstance(min_read, bool)
                    or not isinstance(min_read, (int, float))
                    or not math.isfinite(float(min_read))
                    or float(min_read) <= 0
                ):
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"design.typography.{role_id}.min_read_seconds must be positive",
                    )
                compiled_typography[role_id] = {
                    "tools": role_tools,
                    "min_read_seconds": float(min_read),
                }
            result["typography"] = compiled_typography
        return result

    def _design_tool_list(self, value: Any, field: str, tool_ids: set[str]) -> list[str]:
        raw_tools = self._sequence(value, field)
        tools = [self._identifier(tool, f"{field}[{index}]") for index, tool in enumerate(raw_tools)]
        if len(tools) != len(set(tools)):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} cannot contain duplicate Tool ids")
        missing = sorted(set(tools) - tool_ids)
        if missing:
            raise DavinciError(
                ErrorCode.ITEM_NOT_FOUND,
                f"{field} references undeclared Tool(s): {', '.join(missing)}",
            )
        return tools

    def _compile_assertions(
        self,
        raw_assertions: list[Any],
        labels: dict[str, dict[str, Any]],
        range_end: float,
        motions: list[dict[str, Any]],
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
    ) -> list[dict[str, Any]]:
        assertions: list[dict[str, Any]] = []
        ids: set[str] = set()
        motion_ids = {motion["id"] for motion in motions}
        for index, raw in enumerate(raw_assertions):
            field = f"assertions[{index}]"
            assertion = self._mapping(raw, field)
            assertion_id = self._identifier(assertion.get("id"), f"{field}.id")
            if assertion_id in ids:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate assertion id: {assertion_id}")
            ids.add(assertion_id)
            assertion_type = assertion.get("type")
            if assertion_type not in {"appearsBy", "before", "staysInFrame", "keepsMoving"}:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{field}.type must be appearsBy, before, staysInFrame, or keepsMoving",
                )
            record: dict[str, Any] = {"id": assertion_id, "type": assertion_type}
            if assertion_type == "before":
                first = self._identifier(assertion.get("first"), f"{field}.first")
                second = self._identifier(assertion.get("second"), f"{field}.second")
                for motion_id in (first, second):
                    if motion_id not in motion_ids:
                        raise DavinciError(
                            ErrorCode.ITEM_NOT_FOUND,
                            f"Motion referenced by {field} is not compiled: {motion_id}",
                        )
                record.update({"first": first, "second": second})
                assertions.append(record)
                continue

            target = self._endpoint(
                assertion.get("target"),
                f"{field}.target",
                tool_ids,
                tool_reg_ids,
                "input",
            )
            record["target"] = target
            if assertion_type == "appearsBy":
                at = self._time(assertion.get("at"), labels, range_end, f"{field}.at")
                threshold = assertion.get("threshold", 0.01)
                if (
                    isinstance(threshold, bool)
                    or not isinstance(threshold, (int, float))
                    or not math.isfinite(float(threshold))
                ):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.threshold must be finite")
                record.update(
                    {
                        "at": assertion["at"],
                        "at_frame": at.frames,
                        "at_seconds": at.seconds,
                        "threshold": float(threshold),
                    }
                )
            else:
                start = self._time(assertion.get("from", "0s"), labels, range_end, f"{field}.from")
                end = self._time(assertion.get("to", "end"), labels, range_end, f"{field}.to")
                if end.frames <= start.frames:
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.to must be after from")
                record.update(
                    {
                        "from": assertion.get("from", "0s"),
                        "to": assertion.get("to", "end"),
                        "start_frame": start.frames,
                        "end_frame": end.frames,
                        "start_seconds": start.seconds,
                        "end_seconds": end.seconds,
                    }
                )
                if assertion_type == "staysInFrame":
                    margin = assertion.get("margin", 0.0)
                    if (
                        isinstance(margin, bool)
                        or not isinstance(margin, (int, float))
                        or not 0 <= float(margin) < 0.5
                    ):
                        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.margin must be in 0..<0.5")
                    record["margin"] = float(margin)
                else:
                    max_idle = self._duration(assertion.get("max_idle", "0.5s"), f"{field}.max_idle")
                    if max_idle < 0:
                        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.max_idle cannot be negative")
                    record["max_idle_frames"] = self._round_frame(max_idle)
                    record["max_idle_seconds"] = max_idle
            assertions.append(record)
        return assertions

    def _compile_layout(self, raw_layout: Any) -> dict[str, Any] | None:
        if raw_layout is None:
            return None
        layout = self._mapping(raw_layout, "layout")
        style = layout.get("style")
        if style != LAYOUT_STYLE_08:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"layout.style must be {LAYOUT_STYLE_08}",
            )
        origin_x = layout.get("origin_x", -10.0)
        if (
            isinstance(origin_x, bool)
            or not isinstance(origin_x, (int, float))
            or not math.isfinite(float(origin_x))
        ):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "layout.origin_x must be a number")
        centered = layout.get("centered", True)
        if not isinstance(centered, bool):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "layout.centered must be a boolean")
        return {
            "style": LAYOUT_STYLE_08,
            "origin_x": float(origin_x),
            "centered": centered,
            "x_step": LAYOUT_08_X_STEP,
            "rows": dict(LAYOUT_08_ROWS),
            "flow_scale": {
                "x_unit": LAYOUT_08_FLOW_X_UNIT,
                "y_unit": LAYOUT_08_FLOW_Y_UNIT,
            },
        }

    def _compile_tools(
        self,
        raw_tools: list[Any],
        layout: dict[str, Any] | None,
        *,
        mode: str | None,
        spec_path: str | None,
        range_start_frame: int,
        range_end_frame: int,
        frame_width: int | None,
        frame_height: int | None,
    ) -> tuple[list[dict[str, Any]], set[str]]:
        tools: list[dict[str, Any]] = []
        ids: set[str] = set()
        occupied_positions: dict[tuple[float, float], str] = {}
        for index, raw in enumerate(raw_tools):
            tool = self._mapping(raw, f"tools[{index}]")
            tool_id = self._identifier(tool.get("id"), f"tools[{index}].id")
            reg_id = self._identifier(tool.get("reg_id"), f"tools[{index}].reg_id")
            if tool_id in ids:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate tool id: {tool_id}")
            ids.add(tool_id)
            inputs = self._mapping(tool.get("inputs", {}), f"tools[{index}].inputs")
            inputs = dict(inputs)
            placement = self._compile_tool_placement(
                tool.get("placement"),
                reg_id=reg_id,
                inputs=inputs,
                field=f"tools[{index}].placement",
                frame_width=frame_width,
                frame_height=frame_height,
            )
            source = self._compile_tool_source(
                tool.get("source"),
                reg_id=reg_id,
                field=f"tools[{index}].source",
                spec_path=spec_path,
                range_start_frame=range_start_frame,
                range_end_frame=range_end_frame,
            )
            # Target frame-format inputs belong to complete graph creation.
            # Patch mode must modify only fields explicitly declared by the
            # patch Spec; silently injecting raster inputs turns a curve-only
            # patch into an unpromoted static graph mutation.
            if frame_width is not None and mode != "patch":
                if reg_id in {"Background", "TextPlus"}:
                    inputs.setdefault("Width", frame_width)
                    inputs.setdefault("Height", frame_height)
                    inputs.setdefault("UseFrameFormatSettings", 1)
                elif reg_id in {"RectangleMask", "EllipseMask", "PolygonMask"}:
                    inputs.setdefault("MaskWidth", frame_width)
                    inputs.setdefault("MaskHeight", frame_height)
                    inputs.setdefault("UseFrameFormatSettings", 1)
            contract = TOOL_PORTS.get(reg_id)
            if contract is not None:
                unknown_inputs = sorted(set(inputs) - contract["inputs"])
                if unknown_inputs:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Unknown promoted {reg_id} input(s): {', '.join(unknown_inputs)}",
                        {"tool": tool_id, "valid_inputs": sorted(contract["inputs"])},
                    )
            position = tool.get("position")
            node_layout = tool.get("layout")
            compiled_node_layout = None
            if layout is not None:
                if position is not None:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"tools[{index}] cannot use position when layout.style is {LAYOUT_STYLE_08}",
                    )
                node_layout = self._mapping(node_layout, f"tools[{index}].layout")
                column = node_layout.get("column")
                role = node_layout.get("role")
                if isinstance(column, bool) or not isinstance(column, int) or column < 0:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"tools[{index}].layout.column must be a non-negative integer",
                    )
                if role not in LAYOUT_08_ROWS:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"tools[{index}].layout.role must be one of: {', '.join(LAYOUT_08_ROWS)}",
                    )
                logical_position = [
                    layout["origin_x"] + column * layout["x_step"],
                    layout["rows"][role],
                ]
                coordinate = (float(logical_position[0]), float(logical_position[1]))
                if coordinate in occupied_positions:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        "08-horizontal layout cannot stack two Tools at one coordinate",
                        {
                            "tools": [occupied_positions[coordinate], tool_id],
                            "position": list(coordinate),
                        },
                    )
                occupied_positions[coordinate] = tool_id
                position = [
                    logical_position[0] * layout["flow_scale"]["x_unit"],
                    logical_position[1] * layout["flow_scale"]["y_unit"],
                ]
                if _DEFAULT_TOOL_NAME_RE.fullmatch(tool_id):
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Tool name must describe its function instead of using a default name: {tool_id}",
                    )
                compiled_node_layout = {
                    "column": column,
                    "role": role,
                    "logical_position": logical_position,
                }
            elif position is not None:
                if not isinstance(position, list) or len(position) != 2 or not all(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(float(value))
                    for value in position
                ):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"tools[{index}].position must be [x, y]")
            tools.append(
                {
                    "id": tool_id,
                    "reg_id": reg_id,
                    "inputs": self._json_value(inputs, f"tools[{index}].inputs"),
                    "source": source,
                    "placement": placement,
                    "position": position or [0, 0],
                    "layout": compiled_node_layout,
                    "capability": "supported" if reg_id in SUPPORTED_TOOL_REG_IDS else "experimental",
                }
            )
        if layout is not None and layout["centered"] and tools:
            xs = [float(tool["position"][0]) for tool in tools]
            ys = [float(tool["position"][1]) for tool in tools]
            center_x = (min(xs) + max(xs)) / 2.0
            center_y = (min(ys) + max(ys)) / 2.0
            for tool in tools:
                tool["position"] = [
                    float(tool["position"][0]) - center_x,
                    float(tool["position"][1]) - center_y,
                ]
            layout["flow_center_offset"] = [-center_x, -center_y]
            layout["flow_bounds"] = {
                "min_x": min(float(tool["position"][0]) for tool in tools),
                "max_x": max(float(tool["position"][0]) for tool in tools),
                "min_y": min(float(tool["position"][1]) for tool in tools),
                "max_y": max(float(tool["position"][1]) for tool in tools),
            }
        return tools, ids

    def _compile_tool_placement(
        self,
        raw_placement: Any,
        *,
        reg_id: str,
        inputs: dict[str, Any],
        field: str,
        frame_width: int | None,
        frame_height: int | None,
    ) -> dict[str, Any] | None:
        if raw_placement is None:
            return None
        if reg_id != "Transform":
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is only supported on Transform")
        placement = self._mapping(raw_placement, field)
        unknown = sorted(
            set(placement) - {"space", "source_size", "display_width", "pivot", "center"}
        )
        if unknown:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Unknown {field} field(s): {', '.join(unknown)}",
            )
        if placement.get("space", "canvas-pixels-top-left") != "canvas-pixels-top-left":
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"{field}.space supports only canvas-pixels-top-left in v1",
            )
        source_size = self._positive_pair(placement.get("source_size"), f"{field}.source_size")
        pivot = self._finite_pair(placement.get("pivot", [0.5, 0.5]), f"{field}.pivot")
        display_width = placement.get("display_width")
        if (
            isinstance(display_width, bool)
            or not isinstance(display_width, (int, float))
            or not math.isfinite(float(display_width))
            or float(display_width) <= 0
        ):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.display_width must be positive")
        owned_inputs = {"Pivot", "Size"}
        center = placement.get("center")
        fusion_center = None
        if center is not None:
            if frame_width is None or frame_height is None:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{field}.center requires composition.frame_size or a target timeline frame size",
                )
            center_pair = self._finite_pair(center, f"{field}.center")
            fusion_center = [
                center_pair[0] / frame_width,
                1.0 - center_pair[1] / frame_height,
            ]
            owned_inputs.add("Center")
        conflicts = sorted(set(inputs) & owned_inputs)
        if conflicts:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field} owns Transform Input(s): {', '.join(conflicts)}",
            )
        fusion_inputs: dict[str, Any] = {
            "Pivot": list(pivot),
            "Size": float(display_width) / source_size[0],
        }
        if fusion_center is not None:
            fusion_inputs["Center"] = fusion_center
        inputs.update(fusion_inputs)
        return {
            "space": "canvas-pixels-top-left",
            "source_size": list(source_size),
            "display_width": float(display_width),
            "pivot": list(pivot),
            "center": None if center is None else list(center_pair),
            "fusion_inputs": fusion_inputs,
        }

    @staticmethod
    def _finite_pair(raw: Any, field: str) -> tuple[float, float]:
        if (
            not isinstance(raw, list)
            or len(raw) != 2
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                for value in raw
            )
        ):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be two finite numbers")
        return float(raw[0]), float(raw[1])

    @classmethod
    def _positive_pair(cls, raw: Any, field: str) -> tuple[float, float]:
        pair = cls._finite_pair(raw, field)
        if pair[0] <= 0 or pair[1] <= 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} values must be positive")
        return pair

    def _compile_tool_source(
        self,
        raw_source: Any,
        *,
        reg_id: str,
        field: str,
        spec_path: str | None,
        range_start_frame: int,
        range_end_frame: int,
    ) -> dict[str, Any] | None:
        if raw_source is None:
            if reg_id == "Loader":
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{field} is required for Loader; creating an unbound Loader may open a file picker",
                )
            return None
        if reg_id != "Loader":
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field} is only supported on Loader",
            )
        source = self._mapping(raw_source, field)
        unknown = sorted(set(source) - {"type", "path", "timing"})
        if unknown:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Unknown {field} field(s): {', '.join(unknown)}",
            )
        if source.get("type") != "image":
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"{field}.type must be image in v1",
                {"supported": ["image"], "unsupported": source.get("type")},
            )
        if source.get("timing", "still") != "still":
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"{field}.timing must be still in v1",
                {"supported": ["still"], "unsupported": source.get("timing")},
            )
        raw_path = source.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.path must be a non-empty path")
        image_path = Path(raw_path).expanduser()
        if not image_path.is_absolute():
            if spec_path is None or spec_path.startswith("<"):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Relative {field}.path requires a real Motion Spec file path",
                )
            image_path = Path(spec_path).expanduser().resolve().parent / image_path
        image_path = image_path.resolve()
        if not image_path.is_file():
            raise DavinciError(
                ErrorCode.MEDIA_NOT_FOUND,
                f"Loader image does not exist: {image_path}",
                {"field": field, "path": str(image_path)},
            )
        return {
            "type": "image",
            "path": str(image_path),
            "declared_path": raw_path,
            "timing": "still",
            "range": {
                "start_frame": range_start_frame,
                "end_frame": range_end_frame,
            },
        }

    def _compile_links(
        self,
        raw_links: list[Any],
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
    ) -> list[dict[str, str]]:
        links: list[dict[str, str]] = []
        destinations: set[str] = set()
        for index, raw in enumerate(raw_links):
            link = self._mapping(raw, f"links[{index}]")
            source = self._endpoint(link.get("from"), f"links[{index}].from", tool_ids, tool_reg_ids, "output")
            target = self._endpoint(link.get("to"), f"links[{index}].to", tool_ids, tool_reg_ids, "input")
            if target in destinations:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate link destination: {target}")
            destinations.add(target)
            links.append({"from": source, "to": target})
        return links

    def _compile_paths(
        self,
        raw_paths: list[Any],
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
        *,
        frame_width: int | None,
        frame_height: int | None,
    ) -> list[dict[str, Any]]:
        """Compile spatial geometry independently from temporal progress.

        Path points are spatial control data, not timeline keyframes. Keeping
        them in a separate plan collection prevents point-valued curves from
        being mistaken for Fusion Path modifiers merely because their values
        happen to be two-element arrays.
        """
        paths: list[dict[str, Any]] = []
        ids: set[str] = set()
        for index, raw in enumerate(raw_paths):
            path = self._mapping(raw, f"paths[{index}]")
            path_id = self._identifier(path.get("id"), f"paths[{index}].id")
            if path_id in ids:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate path id: {path_id}")
            ids.add(path_id)
            path_tool = self._identifier(path.get("tool"), f"paths[{index}].tool")
            if path_tool not in tool_ids:
                raise DavinciError(
                    ErrorCode.ITEM_NOT_FOUND,
                    f"Tool referenced by paths[{index}].tool is not declared: {path_tool}",
                )
            if tool_reg_ids.get(path_tool) != "Path":
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"paths[{index}].tool must reference a Path Tool",
                )
            target = self._endpoint(
                path.get("target"),
                f"paths[{index}].target",
                tool_ids,
                tool_reg_ids,
                "input",
            )
            geometry = self._mapping(path.get("geometry"), f"paths[{index}].geometry")
            raw_points = self._sequence(geometry.get("points"), f"paths[{index}].geometry.points")
            if len(raw_points) < 2:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"paths[{index}].geometry.points requires at least two points",
                )
            points = [
                self._point_value(point, f"paths[{index}].geometry.points[{point_index}]")
                for point_index, point in enumerate(raw_points)
            ]
            dimensions = {len(point) for point in points}
            if dimensions != {2}:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    f"paths[{index}].geometry supports two-dimensional points only in v1",
                )
            space = geometry.get("space", "normalized-canvas")
            if space == "normalized-canvas":
                normalized_points = points
            elif space == "canvas-pixels-top-left":
                if frame_width is None or frame_height is None:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"paths[{index}].geometry.space requires composition.frame_size or target dimensions",
                    )
                normalized_points = [
                    [point[0] / frame_width, 1.0 - point[1] / frame_height]
                    for point in points
                ]
            else:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    f"paths[{index}].geometry.space is unsupported: {space}",
                    {"supported": ["normalized-canvas", "canvas-pixels-top-left"]},
                )
            fusion_points = [[point[0] - 0.5, point[1] - 0.5] for point in normalized_points]
            closed = geometry.get("closed", False)
            if not isinstance(closed, bool):
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"paths[{index}].geometry.closed must be a boolean",
                )
            requirements = {
                "scope": "path",
                "id": path_id,
                "atom": "path.geometry",
                "preferred": CAPABILITY_PATH_GEOMETRY,
                "all_of": [CAPABILITY_PATH_GEOMETRY],
                "any_of": [],
            }
            paths.append(
                {
                    "id": path_id,
                    "tool": path_tool,
                    "target": target,
                    "atom": "path.geometry",
                    "geometry": {
                        "space": space,
                        "points": points,
                        "normalized_points": normalized_points,
                        "fusion_points": fusion_points,
                        "closed": closed,
                    },
                    "capability_requirements": requirements,
                }
            )
        return paths

    def _compile_motions(
        self,
        raw_motions: list[Any],
        labels: dict[str, dict[str, Any]],
        range_end: float,
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
        paths_by_id: dict[str, dict[str, Any]],
        scenes_by_id: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        motions: list[dict[str, Any]] = []
        ids: set[str] = set()
        for index, raw in enumerate(raw_motions):
            motion = self._mapping(raw, f"motions[{index}]")
            motion_id = self._identifier(motion.get("id"), f"motions[{index}].id")
            if motion_id in ids:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Duplicate motion id: {motion_id}")
            ids.add(motion_id)
            target = self._endpoint(
                motion.get("target"),
                f"motions[{index}].target",
                tool_ids,
                tool_reg_ids,
                "input",
            )
            phase = motion.get("phase", "build")
            if phase not in PHASES:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motions[{index}].phase must be one of {PHASES}")
            raw_scene = motion.get("scene")
            scene_id: str | None = None
            if scenes_by_id:
                scene_id = self._identifier(raw_scene, f"motions[{index}].scene")
                if scene_id not in scenes_by_id:
                    raise DavinciError(
                        ErrorCode.ITEM_NOT_FOUND,
                        f"Scene referenced by motions[{index}] is not declared: {scene_id}",
                    )
            elif raw_scene is not None:
                raise DavinciError(
                    ErrorCode.ITEM_NOT_FOUND,
                    f"motions[{index}].scene requires a top-level scenes declaration",
                )
            repeat = motion.get("repeat", 1)
            if repeat in (-1, "infinite", "forever"):
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Infinite repeats are not deterministic for offline Fusion rendering",
                    {"motion": motion_id},
                )
            if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 1:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motions[{index}].repeat must be a positive integer")
            keys = self._compile_keys(
                self._sequence(motion.get("keys", []), f"motions[{index}].keys"),
                labels,
                range_end,
                f"motions[{index}]",
            )
            if len(keys) < 2:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motions[{index}] requires at least two keys")
            atom = self._curve_atom(motion.get("atom"), keys, f"motions[{index}]")
            path_id: str | None = None
            path_geometry_declared = False
            if atom == "path.progress":
                path_id = self._identifier(motion.get("path"), f"motions[{index}].path")
                path = paths_by_id.get(path_id)
                path_geometry_declared = path is not None
                path_tool = path["tool"] if path is not None else path_id
                if tool_reg_ids.get(path_tool) != "Path":
                    raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Path Tool not found: {path_tool}")
                expected_target = f"{path_tool}.Displacement"
                if target != expected_target:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"motions[{index}] path.progress target must be {expected_target}",
                    )
            if repeat > 1:
                if keys[0]["value"] != keys[-1]["value"]:
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"motions[{index}] repeat requires matching first/last values for a deterministic loop",
                    )
                keys = self._repeat_keys(keys, repeat)
            record = self._motion_record(
                motion_id,
                target,
                phase,
                atom,
                keys,
                path_id,
                path_geometry_declared,
                None,
            )
            record["scene"] = scene_id
            if scene_id is not None:
                scene = scenes_by_id[scene_id]
                if (
                    record["start_frame"] < scene["start_frame"]
                    or record["end_frame"] > scene["end_frame"]
                ):
                    raise DavinciError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"Motion {motion_id} must fit its declared scene range",
                        {
                            "motion_range": [record["start_frame"], record["end_frame"]],
                            "scene": scene_id,
                            "scene_range": [scene["start_frame"], scene["end_frame"]],
                        },
                    )
            stretch = motion.get("stretch")
            if stretch is not None:
                if not isinstance(stretch, dict) or not {"start", "end"}.issubset(stretch):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motion {motion_id}.stretch requires start and end")
                stretch_start = self._time(stretch["start"], labels, range_end, f"motions[{index}].stretch.start")
                stretch_end = self._time(stretch["end"], labels, range_end, f"motions[{index}].stretch.end")
                if stretch_end.frames <= stretch_start.frames:
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motion {motion_id}.stretch end must be after start")
                record["stretch"] = {
                    "start": stretch["start"],
                    "end": stretch["end"],
                    "start_frame": stretch_start.frames,
                    "end_frame": stretch_end.frames,
                }
            motions.append(record)
        return motions

    def _compile_keys(
        self,
        raw_keys: list[Any],
        labels: dict[str, dict[str, Any]],
        range_end: float,
        field: str,
    ) -> list[dict[str, Any]]:
        keys: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_keys):
            key = self._mapping(raw, f"{field}.keys[{index}]")
            if "at" not in key or "value" not in key:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field}.keys[{index}] requires at and value")
            time = self._time(key["at"], labels, range_end, f"{field}.keys[{index}].at")
            value = self._motion_value(key["value"], f"{field}.keys[{index}].value")
            ease = key.get("ease", "linear")
            easing = self._easing(ease, f"{field}.keys[{index}].ease")
            keys.append(
                {
                    "at": key["at"],
                    "seconds": time.seconds,
                    "frame": time.frames,
                    "value": value,
                    "ease": easing["name"],
                    "easing_kind": easing["kind"],
                    "anim_curves": easing.get("anim_curves"),
                    "bezier": easing.get("bezier"),
                }
            )
        keys.sort(key=lambda item: item["frame"])
        frames = [key["frame"] for key in keys]
        if len(frames) != len(set(frames)):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} has multiple keys on the same compiled frame")
        self._assert_same_value_shape(keys, field)
        self._set_sparse_handles(keys)
        return keys

    def _expand_sequences(
        self,
        motions: list[dict[str, Any]],
        sequences: list[Any],
        labels: dict[str, dict[str, Any]],
        range_end: float,
        tool_ids: set[str],
    ) -> list[dict[str, Any]]:
        by_id = {motion["id"]: motion for motion in motions}
        generated: list[dict[str, Any]] = []
        referenced: set[str] = set()
        for index, raw in enumerate(sequences):
            sequence = self._mapping(raw, f"sequences[{index}]")
            base_id = self._identifier(sequence.get("motion"), f"sequences[{index}].motion")
            base = by_id.get(base_id)
            if base is None:
                raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Sequence motion not found: {base_id}")
            if base.get("atom") == "path.progress":
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"Sequence motion {base_id} cannot reuse one path geometry across multiple targets",
                )
            targets = self._sequence(sequence.get("targets", []), f"sequences[{index}].targets")
            if not targets:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"sequences[{index}].targets cannot be empty")
            start = self._time(sequence.get("start", "0s"), labels, range_end, f"sequences[{index}].start")
            if "stagger" in sequence and "overlap" in sequence:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"sequences[{index}] cannot declare both stagger and overlap")
            if "overlap" in sequence:
                overlap = self._duration(sequence["overlap"], f"sequences[{index}].overlap")
                base_duration = (base["end_frame"] - base["start_frame"]) / self.fps
                if overlap < 0 or overlap > base_duration:
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"sequences[{index}].overlap must fit the motion duration")
                stagger = base_duration - overlap
            else:
                stagger = self._duration(sequence.get("stagger", "0s"), f"sequences[{index}].stagger")
            if stagger < 0:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "stagger cannot be negative")
            base_input = base["target"].split(".", 1)[1]
            base_offset = base["start_frame"]
            for target_index, target_tool in enumerate(targets):
                target_tool = self._identifier(target_tool, f"sequences[{index}].targets[{target_index}]")
                if target_tool not in tool_ids:
                    raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Sequence target tool not found: {target_tool}")
                offset = start.frames + self._round_frame(stagger * target_index) - base_offset
                clone = json.loads(json.dumps(base))
                clone["id"] = f"{base_id}__{target_tool}"
                clone["capability_requirements"]["id"] = clone["id"]
                clone["source_motion"] = base_id
                clone["sequence_index"] = target_index
                clone["stagger_seconds"] = stagger
                clone["target"] = f"{target_tool}.{base_input}"
                for key in clone["keys"]:
                    key["frame"] += offset
                    key["seconds"] = self._seconds_for_frame(key["frame"])
                clone["start_frame"] += offset
                clone["end_frame"] += offset
                clone["start_seconds"] = self._seconds_for_frame(clone["start_frame"])
                clone["end_seconds"] = self._seconds_for_frame(clone["end_frame"])
                generated.append(clone)
            referenced.add(base_id)
        return [motion for motion in motions if motion["id"] not in referenced] + generated

    def _motion_record(
        self,
        motion_id: str,
        target: str,
        phase: str,
        atom: str,
        keys: list[dict[str, Any]],
        path_id: str | None,
        path_geometry_declared: bool,
        stretch: Any,
    ) -> dict[str, Any]:
        backend_intent, backend_fallbacks = self._backend_route(keys, motion_id)
        all_of: list[str] = []
        if atom == "path.progress":
            all_of = [CAPABILITY_PATH_PROGRESS]
            if path_geometry_declared:
                all_of.insert(0, CAPABILITY_PATH_GEOMETRY)
        backend_capabilities = {
            "anim_curves": CAPABILITY_ANIM_CURVES,
            "bezier_spline": CAPABILITY_BEZIER_SPLINE,
        }
        requirements = {
            "scope": "motion",
            "id": motion_id,
            "atom": atom,
            "preferred": backend_capabilities[backend_intent],
            "all_of": all_of,
            "any_of": [
                backend_capabilities[backend]
                for backend in [backend_intent, *backend_fallbacks]
            ],
        }
        record = {
            "id": motion_id,
            "target": target,
            "phase": phase,
            "atom": atom,
            "path": path_id,
            # Kept for v1 consumers. New backends must route by atom and
            # backend_intent instead of inferring Path from the value shape.
            "modifier": "Path" if atom == "point.curve" else "BezierSpline",
            "backend_intent": backend_intent,
            "backend_fallbacks": backend_fallbacks,
            "capability_requirements": requirements,
            "keys": keys,
            "start_frame": keys[0]["frame"],
            "end_frame": keys[-1]["frame"],
            "start_seconds": keys[0]["seconds"],
            "end_seconds": keys[-1]["seconds"],
            "stretch": None,
        }
        if stretch is not None:
            if not isinstance(stretch, dict) or not {"start", "end"}.issubset(stretch):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"motion {motion_id}.stretch requires start and end")
            record["stretch"] = stretch
        return record

    def _curve_atom(self, raw_atom: Any, keys: list[dict[str, Any]], field: str) -> str:
        first_value = keys[0]["value"]
        if raw_atom is None:
            # Compatibility default: arrays are point-valued curves, never
            # implicit Path geometry or Path progress.
            return "point.curve" if isinstance(first_value, list) else "number.curve"
        if not isinstance(raw_atom, str) or raw_atom not in CURVE_ATOMS:
            if raw_atom == "path.geometry":
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"{field}.atom path.geometry belongs in the top-level paths collection",
                )
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field}.atom must be one of {tuple(sorted(CURVE_ATOMS))}",
            )
        expects_point = raw_atom == "point.curve"
        if expects_point != isinstance(first_value, list):
            expected = "Point" if expects_point else "Number"
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} {raw_atom} requires {expected} values")
        return raw_atom

    def _backend_route(self, keys: list[dict[str, Any]], motion_id: str) -> tuple[str, list[str]]:
        segments = keys[1:]
        has_explicit_bezier = any(key["easing_kind"] == "cubic_bezier" for key in segments)
        has_named_without_bezier = any(
            key["easing_kind"] == "named" and key.get("bezier") is None
            for key in segments
        )
        if len(keys) > 2:
            if has_named_without_bezier:
                raise DavinciError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    "Multi-key Bounce/Elastic requires multiple Anim Curves and is not promoted",
                    {"motion": motion_id},
                )
            # One Anim Curves modifier describes one normalized easing over a
            # duration; it cannot preserve independent easing and holds across
            # a multi-key artistic curve. Use the native sparse spline.
            return "bezier_spline", []
        if has_explicit_bezier:
            if has_named_without_bezier:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "A curve cannot mix explicit cubic-bezier with Bounce/Elastic named easing",
                    {"motion": motion_id},
                )
            return "bezier_spline", []
        fallbacks = ["bezier_spline"] if all(key.get("bezier") is not None for key in segments) else []
        return "anim_curves", fallbacks

    def _repeat_keys(self, keys: list[dict[str, Any]], repeat: int) -> list[dict[str, Any]]:
        duration = keys[-1]["frame"] - keys[0]["frame"]
        if duration <= 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Repeated motion must have a positive duration")
        repeated: list[dict[str, Any]] = []
        for cycle in range(repeat):
            for key_index, source in enumerate(keys):
                if cycle and key_index == 0:
                    boundary = json.loads(json.dumps(source))
                    boundary["frame"] += duration * cycle
                    if (
                        not repeated
                        or repeated[-1]["frame"] != boundary["frame"]
                        or repeated[-1]["value"] != boundary["value"]
                    ):
                        raise DavinciError(
                            ErrorCode.INVALID_ARGUMENT,
                            "Repeated motion cycle boundary is not continuous",
                        )
                    # The last key of the previous cycle and the first key of
                    # the next cycle are one shared Fusion key.  Keep the
                    # incoming LH already stored on the previous last key, but
                    # inherit the outgoing RH from the next first key.  Dropping
                    # that RH makes Resolve synthesize a default handle on
                    # import and changes the rendered loop boundary.
                    repeated[-1]["rh"] = boundary.get("rh")
                    continue
                key = json.loads(json.dumps(source))
                key["frame"] += duration * cycle
                key["seconds"] = self._seconds_for_frame(key["frame"])
                repeated.append(key)
        return repeated

    def _set_sparse_handles(self, keys: list[dict[str, Any]]) -> None:
        for key in keys:
            key["lh"] = None
            key["rh"] = None
        for index in range(1, len(keys)):
            left, right = keys[index - 1], keys[index]
            bezier = right.get("bezier")
            if bezier is None:
                continue
            x1, y1, x2, y2 = bezier
            duration = right["frame"] - left["frame"]
            # Fusion's Python GetKeyFrames/SetKeyFrames API uses offsets from
            # the owning key. Exported .comp text converts them to absolute
            # Spline Editor coordinates, so the two representations must not
            # be mixed.
            delta = self._subtract(right["value"], left["value"])
            left["rh"] = {"frame": duration * x1, "value": self._scale(delta, y1)}
            right["lh"] = {"frame": -duration * (1 - x2), "value": self._scale(delta, -(1 - y2))}

    def _motion_conflicts(self, motions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        by_target: dict[str, list[dict[str, Any]]] = {}
        for motion in motions:
            for previous in by_target.setdefault(motion["target"], []):
                if motion["start_frame"] < previous["end_frame"] and previous["start_frame"] < motion["end_frame"]:
                    conflicts.append(
                        {
                            "target": motion["target"],
                            "motions": [previous["id"], motion["id"]],
                            "overlap_frames": [
                                max(previous["start_frame"], motion["start_frame"]),
                                min(previous["end_frame"], motion["end_frame"]),
                            ],
                        }
                    )
            by_target[motion["target"]].append(motion)
        return conflicts

    def _lint(
        self,
        motions: list[dict[str, Any]],
        links: list[dict[str, str]],
        tools: list[dict[str, Any]],
        range_end: float,
    ) -> list[dict[str, Any]]:
        warnings: list[dict[str, Any]] = []
        static_targets = {
            f"{tool['id']}.{input_id}"
            for tool in tools
            for input_id in tool.get("inputs", {})
        }
        for motion in motions:
            if motion["target"] in static_targets:
                warnings.append(
                    {
                        "code": "STATIC_AND_ANIMATED_INPUT",
                        "motion": motion["id"],
                        "target": motion["target"],
                        "message": "The declared static value is applied before the Modifier; verify that this is intentional.",
                    }
                )
            if motion["target"].endswith(".Center"):
                risky_keys = [
                    key["frame"]
                    for key in motion["keys"]
                    if isinstance(key["value"], list)
                    and len(key["value"]) >= 2
                    and not (0 <= key["value"][0] <= 1 and 0 <= key["value"][1] <= 1)
                ]
                if risky_keys:
                    warnings.append(
                        {
                            "code": "NORMALIZED_COORDINATE_OFFSCREEN",
                            "motion": motion["id"],
                            "target": motion["target"],
                            "frames": risky_keys,
                        }
                    )
            if motion.get("stagger_seconds", 0) * max(0, motion.get("sequence_index", 0)) > 0.5:
                warnings.append(
                    {
                        "code": "STAGGER_TOTAL_LONG",
                        "motion": motion["id"],
                        "message": "Total stagger exceeds 500ms; re-check visual hierarchy.",
                    }
                )
            if motion["start_frame"] < self._frame(0) or motion["end_frame"] > self._frame(range_end):
                warnings.append(
                    {
                        "code": "KEYFRAME_OUT_OF_RANGE",
                        "motion": motion["id"],
                        "range": [motion["start_frame"], motion["end_frame"]],
                    }
                )
            for left, right in zip(motion["keys"], motion["keys"][1:]):
                if right["frame"] - left["frame"] <= 1:
                    warnings.append(
                        {
                            "code": "KEYFRAMES_TOO_DENSE",
                            "motion": motion["id"],
                            "frames": [left["frame"], right["frame"]],
                        }
                    )
        connected_sources = {link["from"].split(".", 1)[0] for link in links}
        output_tools = {link["to"].split(".", 1)[0] for link in links}
        for tool in tools:
            if (
                tool["reg_id"] not in {"MediaOut", "Path"}
                and tool["id"] not in connected_sources
                and tool["id"] not in output_tools
            ):
                warnings.append({"code": "UNCONNECTED_TOOL", "tool": tool["id"]})
        phase_ranges = {
            phase: [motion for motion in motions if motion["phase"] == phase]
            for phase in PHASES
        }
        occupied = sorted(
            (motion["start_frame"], motion["end_frame"], motion["id"])
            for motion in motions
        )
        for previous, current in zip(occupied, occupied[1:]):
            if current[0] - previous[1] > self._round_frame(0.5):
                warnings.append(
                    {
                        "code": "DEAD_ZONE",
                        "frames": [previous[1], current[0]],
                        "after": previous[2],
                        "before": current[2],
                    }
                )
        if phase_ranges["build"] and phase_ranges["resolve"]:
            build_duration = max(m["end_frame"] - m["start_frame"] for m in phase_ranges["build"])
            resolve_duration = max(m["end_frame"] - m["start_frame"] for m in phase_ranges["resolve"])
            if resolve_duration >= build_duration:
                warnings.append(
                    {
                        "code": "EXIT_NOT_FASTER_THAN_ENTRY",
                        "message": "Resolve motion is usually more cinematic when it is shorter than build motion.",
                    }
                )
        return warnings

    def _resolve_labels(self, raw: dict[str, Any], range_end: float) -> dict[str, dict[str, Any]]:
        resolved: dict[str, dict[str, Any]] = {}
        visiting: set[str] = set()

        def resolve(name: str) -> dict[str, Any]:
            if name in resolved:
                return resolved[name]
            if name in visiting:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Cyclic timeline label: {name}")
            if name not in raw:
                raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline label not found: {name}")
            visiting.add(name)
            time = self._time(raw[name], {key: resolve(key) for key in raw if key in resolved}, range_end, f"labels.{name}", resolve)
            visiting.remove(name)
            result = {"seconds": time.seconds, "frame": time.frames, "source": raw[name]}
            resolved[name] = result
            return result

        for label_name in raw:
            self._identifier(label_name, "label")
            resolve(label_name)
        return resolved

    def _time(
        self,
        value: Any,
        labels: dict[str, dict[str, Any]],
        range_end: float,
        field: str,
        label_resolver: Any | None = None,
    ) -> TimeValue:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            seconds = float(value)
            return TimeValue(seconds, self._frame(seconds), str(value))
        if not isinstance(value, str):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be seconds, frames, or a label expression")
        token = value.strip()
        direct = _NUMBER_TIME_RE.match(token)
        if direct:
            number = float(direct.group("value"))
            seconds = number if direct.group("unit") == "s" else number / self.fps
            return TimeValue(seconds, self._frame(seconds), token)
        match = _TIME_RE.match(token)
        if not match or not match.group("base"):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid time expression for {field}: {token}")
        base_name = match.group("base")
        if base_name == "end":
            seconds = range_end
        else:
            label = labels.get(base_name)
            if label is None and label_resolver is not None:
                label = label_resolver(base_name)
            if label is None:
                raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline label not found: {base_name}")
            seconds = float(label["seconds"])
        if match.group("offset"):
            offset = match.group("offset")
            sign = -1 if offset.startswith("-") else 1
            seconds += sign * self._duration(offset[1:], field)
        return TimeValue(seconds, self._frame(seconds), token)

    def _duration(self, value: Any, field: str) -> float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if not math.isfinite(number):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be finite")
            return number
        if not isinstance(value, str):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a duration")
        match = _NUMBER_TIME_RE.match(value.strip())
        if not match:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid duration for {field}: {value}")
        number = float(match.group("value"))
        return number if match.group("unit") == "s" else number / self.fps

    def _duration_frame_count(self, value: Any, field: str) -> int:
        if isinstance(value, str):
            match = _NUMBER_TIME_RE.match(value.strip())
            if not match:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid duration for {field}: {value}")
            number = float(match.group("value"))
            if match.group("unit") == "f":
                if not number.is_integer():
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} frame duration must be an integer")
                frames = int(number)
            else:
                frames = self._round_frame(number)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if not math.isfinite(number):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be finite")
            frames = self._round_frame(number)
        else:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a duration")
        if frames <= 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be at least one frame")
        return frames

    def _easing(self, value: Any, field: str) -> dict[str, Any]:
        if not isinstance(value, str):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a named easing or cubic-bezier")
        name = value.strip()
        match = _CUBIC_RE.match(name)
        if match:
            points = tuple(float(value) for value in match.groups())
            if not (0 <= points[0] <= 1 and 0 <= points[2] <= 1):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "cubic-bezier x control points must be within 0..1")
            return {"name": name, "kind": "cubic_bezier", "bezier": list(points)}
        anim_curves = ANIM_CURVES_EASINGS.get(name)
        if anim_curves is not None:
            family, direction = anim_curves
            result = {
                "name": name,
                "kind": "named",
                "anim_curves": {"family": family, "direction": direction},
            }
            if name in EASING_BEZIERS:
                result["bezier"] = list(EASING_BEZIERS[name])
            return result
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unknown easing: {name}")

    def _endpoint(
        self,
        value: Any,
        field: str,
        tool_ids: set[str],
        tool_reg_ids: dict[str, str],
        direction: str,
    ) -> str:
        if not isinstance(value, str) or value.count(".") != 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be Tool.InputOrOutput")
        tool, port = value.split(".", 1)
        self._identifier(tool, field)
        self._identifier(port, field)
        if tool not in tool_ids:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Tool referenced by {field} is not declared: {tool}")
        contract = TOOL_PORTS.get(tool_reg_ids[tool])
        if contract is not None and port not in contract[f"{direction}s"]:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Unknown {direction} for promoted {tool_reg_ids[tool]} Tool: {value}",
                {"valid_ports": sorted(contract[f"{direction}s"])},
            )
        return value

    def _motion_value(self, value: Any, field: str) -> float | list[float]:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if not math.isfinite(number):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be finite")
            return number
        if isinstance(value, (list, tuple)) and len(value) in {2, 3} and all(
            isinstance(number, (int, float)) and not isinstance(number, bool) for number in value
        ):
            coordinates = [float(number) for number in value]
            if not all(math.isfinite(number) for number in coordinates):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} point coordinates must be finite")
            return coordinates
        if isinstance(value, dict):
            coordinates = []
            for key in (1, 2, 3):
                candidate = value.get(key, value.get(str(key)))
                if candidate is None:
                    continue
                if isinstance(candidate, bool) or not isinstance(candidate, (int, float)):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} point coordinates must be numbers")
                if not math.isfinite(float(candidate)):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} point coordinates must be finite")
                coordinates.append(float(candidate))
            if len(coordinates) in {2, 3}:
                return coordinates
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a number or a 2D/3D point")

    def _point_value(self, value: Any, field: str) -> list[float]:
        point = self._motion_value(value, field)
        if not isinstance(point, list):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a 2D/3D point")
        return point

    def _assert_same_value_shape(self, keys: list[dict[str, Any]], field: str) -> None:
        first = keys[0]["value"]
        for key in keys[1:]:
            if isinstance(first, list) != isinstance(key["value"], list):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} cannot mix Number and Point values")
            if isinstance(first, list) and len(first) != len(key["value"]):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} point dimensions must match")

    def _frame(self, seconds: float) -> int:
        return self.comp_start + self._round_frame(seconds)

    def _seconds_for_frame(self, frame: int) -> float:
        return (frame - self.comp_start) / self.fps

    def _round_frame(self, seconds: float) -> int:
        # Half away from zero is deterministic across Python versions and avoids
        # banker's rounding changing golden plans at exact half-frame boundaries.
        value = seconds * self.fps
        return math.floor(value + 0.5) if value >= 0 else math.ceil(value - 0.5)

    def _identifier(self, value: Any, field: str) -> str:
        if not isinstance(value, str) or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", value):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be a stable identifier")
        return value

    def _mapping(self, value: Any, field: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an object")
        return value

    def _sequence(self, value: Any, field: str) -> list[Any]:
        if not isinstance(value, list):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an array")
        return value

    def _require_keys(self, value: dict[str, Any], keys: set[str], field: str) -> None:
        missing = keys - value.keys()
        if missing:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is missing: {', '.join(sorted(missing))}")

    def _json_value(self, value: Any, field: str) -> Any:
        try:
            return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
        except Exception as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be JSON serializable") from exc

    def _subtract(self, right: Any, left: Any) -> Any:
        if isinstance(right, list):
            return [r - l for r, l in zip(right, left)]
        return right - left

    def _scale(self, value: Any, factor: float) -> Any:
        if isinstance(value, list):
            return [component * factor for component in value]
        return value * factor

def animation_map(plan: dict[str, Any]) -> dict[str, Any]:
    phases: dict[str, list[dict[str, Any]]] = {phase: [] for phase in PHASES}
    targets: dict[str, list[str]] = {}
    for motion in plan.get("motions", []):
        phases.setdefault(motion["phase"], []).append(
            {
                "id": motion["id"],
                "target": motion["target"],
                "start_frame": motion["start_frame"],
                "end_frame": motion["end_frame"],
                "keyframe_count": len(motion["keys"]),
                "easing": [key["ease"] for key in motion["keys"][1:]],
                "atom": motion.get("atom", "number.curve"),
                "backend_intent": motion.get("backend_intent", "bezier_spline"),
            }
        )
        targets.setdefault(motion["target"], []).append(motion["id"])
    return {
        "fps": plan.get("fps"),
        "range": plan.get("range"),
        "graph": {
            "tools": [{"id": tool["id"], "reg_id": tool["reg_id"]} for tool in plan.get("tools", [])],
            "links": plan.get("links", []),
        },
        "phases": phases,
        "targets": targets,
        "assertions": plan.get("assertions", []),
        "warnings": plan.get("warnings", []),
        "best_practices": plan.get("best_practices"),
        "experimental_reg_ids": plan.get("experimental_reg_ids", []),
        "dense_keyframes_generated": False,
    }


def point_to_fusion(value: float | list[float]) -> float | dict[int, float]:
    if isinstance(value, list):
        coordinates = {index: coordinate for index, coordinate in enumerate(value, start=1)}
        # Resolve normalizes 2D Point inputs to the native XYZ table shape on
        # read-back, with Z fixed at zero. Emit that canonical representation
        # up front so strict verification remains stable.
        if len(value) == 2:
            coordinates[3] = 0.0
        return coordinates
    return value


def iter_plan_inputs(plan: dict[str, Any]) -> Iterable[tuple[str, str, Any]]:
    for tool in plan.get("tools", []):
        for input_id, value in tool.get("inputs", {}).items():
            yield tool["id"], input_id, value
