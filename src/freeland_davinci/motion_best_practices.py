from __future__ import annotations

from collections import Counter
import math
from typing import Any, Iterable, Mapping


BEST_PRACTICES_VERSION = 1


EVALUATED_RULES = (
    "first-motion-offset",
    "phase-structure",
    "phase-timing",
    "easing-direction",
    "entry-exit-duration",
    "stagger-total",
    "property-conflicts",
    "finite-repeat",
    "dead-zone",
    "motion-variety",
    "motion-rhythm",
    "palette-declaration",
    "focal-points",
    "visual-layers",
    "typography-hierarchy",
    "reading-time",
    "data-visual-weight",
    "web-layout-density",
    "assertion-appears-by",
    "assertion-before",
    "assertion-stays-in-frame",
    "assertion-keeps-moving",
)


DEFERRED_RULES = (
    {
        "code": "SCENE_TRANSITION_POLICY",
        "reason": "This Motion Spec does not declare scenes[] and transition strategy.",
        "required_contract": "Declare scenes[].transition.strategy and optional rationale.",
    },
    {
        "code": "STAGGER_VISUAL_PRIORITY",
        "reason": "This Motion Spec does not declare design.visual_priority.",
        "required_contract": "Declare design.visual_priority in highest-to-lowest Tool order.",
    },
    {
        "code": "PIXEL_READABILITY",
        "reason": "Font rasterization and contrast require rendered Hero Frames.",
        "required_contract": "The future snapshot/render check.",
    },
)


_DEFAULT_MESSAGES = {
    "STATIC_AND_ANIMATED_INPUT": "A static input value is also animated.",
    "NORMALIZED_COORDINATE_OFFSCREEN": "A normalized position may move outside the frame.",
    "STAGGER_TOTAL_LONG": "Total stagger exceeds 500ms.",
    "KEYFRAME_OUT_OF_RANGE": "Motion keys extend outside the composition range.",
    "KEYFRAMES_TOO_DENSE": "Adjacent sparse keys compile to one frame or less.",
    "UNCONNECTED_TOOL": "A Tool is not connected to the output graph.",
    "DEAD_ZONE": "No declared motion occurs for more than 500ms.",
    "EXIT_NOT_FASTER_THAN_ENTRY": "Resolve motion is not faster than build motion.",
    "LAYOUT_STANDARD_MISSING": "The graph does not declare the 08-horizontal layout standard.",
}


_DEFAULT_FIXES = {
    "STATIC_AND_ANIMATED_INPUT": "Remove the static value or document it as the intended pre-Modifier base value.",
    "NORMALIZED_COORDINATE_OFFSCREEN": "Keep Center coordinates in 0..1 or explicitly verify the off-screen key in a Hero Frame.",
    "STAGGER_TOTAL_LONG": "Reduce the group stagger so the last target starts within 500ms, or split it into semantic groups.",
    "KEYFRAME_OUT_OF_RANGE": "Move the keys inside composition.range or provision a matching-duration Fusion item first.",
    "KEYFRAMES_TOO_DENSE": "Increase the interval or remove the redundant key; do not replace it with per-frame samples.",
    "UNCONNECTED_TOOL": "Connect the Tool to the main Merge chain or remove it from the spec.",
    "DEAD_ZONE": "Add an intentional breathe motion or shorten the inactive interval.",
    "EXIT_NOT_FASTER_THAN_ENTRY": "Shorten resolve so its primary duration is less than build.",
    "LAYOUT_STANDARD_MISSING": "Declare layout.style: 08-horizontal.",
}


def lint_motion_best_practices(
    spec: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    existing_findings: Iterable[Mapping[str, Any]] = (),
    spec_path: str = "<memory>",
) -> dict[str, Any]:
    """Return deterministic Hyperframes-style design findings for a compiled plan."""

    motions = list(plan.get("motions", []))
    findings = [
        _normalize_existing(finding, motions, plan, spec_path)
        for finding in existing_findings
    ]
    findings.extend(_motion_findings(motions, plan, spec_path))
    findings.extend(_creative_findings(spec, plan, spec_path))
    findings.extend(_scene_findings(plan, spec_path))
    findings.extend(_priority_findings(plan, spec_path))
    findings.extend(_assertion_findings(plan, spec_path))
    findings = _deduplicate(findings)
    findings.sort(key=_finding_sort_key)

    evaluated_rules = list(EVALUATED_RULES)
    deferred_rules = _deferred_rules(plan)
    if plan.get("scenes"):
        evaluated_rules.append("scene-transition-policy")
    if plan.get("design", {}).get("visual_priority"):
        evaluated_rules.append("stagger-visual-priority")
    counts = Counter(finding["severity"] for finding in findings)
    return {
        "version": BEST_PRACTICES_VERSION,
        "status": "error" if counts["error"] else ("warning" if counts["warning"] else "pass"),
        "summary": {
            "error_count": counts["error"],
            "warning_count": counts["warning"],
            "info_count": counts["info"],
            "evaluated_rule_count": len(evaluated_rules),
            "deferred_rule_count": len(deferred_rules),
        },
        "findings": findings,
        "evaluated_rules": evaluated_rules,
        "deferred_rules": deferred_rules,
    }


def _deferred_rules(plan: Mapping[str, Any]) -> list[dict[str, str]]:
    deferred: list[dict[str, str]] = []
    for rule in DEFERRED_RULES:
        if rule["code"] == "SCENE_TRANSITION_POLICY" and plan.get("scenes"):
            continue
        if (
            rule["code"] == "STAGGER_VISUAL_PRIORITY"
            and plan.get("design", {}).get("visual_priority")
        ):
            continue
        deferred.append(dict(rule))
    return deferred


def _motion_findings(
    motions: list[Mapping[str, Any]],
    plan: Mapping[str, Any],
    spec_path: str,
) -> list[dict[str, Any]]:
    if not motions:
        return []
    fps = float(plan.get("fps") or 25.0)
    frame_range = plan.get("range", {})
    range_start = int(frame_range.get("start_frame", 0))
    range_end = int(frame_range.get("end_frame", range_start))
    duration = max(1, range_end - range_start + 1)
    scenes_by_id = {
        str(scene["id"]): scene
        for scene in plan.get("scenes", [])
    }
    findings: list[dict[str, Any]] = []

    first = min(motions, key=lambda motion: int(motion["start_frame"]))
    first_offset = (int(first["start_frame"]) - range_start) / fps
    if first_offset < 0.1 - (0.5 / fps) or first_offset > 0.3 + (0.5 / fps):
        findings.append(
            _finding(
                "FIRST_MOTION_OFFSET",
                "warning",
                "motion",
                spec_path,
                motion=first,
                message=f"First motion begins at {first_offset:.3f}s; the recommended offset is 0.1–0.3s.",
                fix="Move the first build key to 0.1–0.3s unless an intentional hard cut is documented.",
            )
        )

    by_phase = {
        phase: [motion for motion in motions if motion.get("phase") == phase]
        for phase in ("build", "breathe", "resolve")
    }
    for phase in ("build", "breathe", "resolve"):
        if not by_phase[phase]:
            findings.append(
                _finding(
                    f"PHASE_{phase.upper()}_MISSING",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"The composition has no {phase} motion.",
                    fix=f"Add an intentional {phase} phase, or record why this composition omits it.",
                    time_range=_range_dict(range_start, range_end, fps),
                    locator=f"motions[phase={phase}]",
                )
            )

    phase_limits = {
        "build": (None, 0.30),
        "breathe": (0.30, 0.70),
        "resolve": (0.70, None),
    }
    for phase, phase_motions in by_phase.items():
        lower, upper = phase_limits[phase]
        for motion in phase_motions:
            scene_id = motion.get("scene")
            scene = scenes_by_id.get(str(scene_id)) if scene_id is not None else None
            local_start = int(scene["start_frame"]) if scene is not None else range_start
            local_end = int(scene["end_frame"]) if scene is not None else range_end
            local_duration = max(1, local_end - local_start + 1)
            start_ratio = (int(motion["start_frame"]) - local_start) / local_duration
            end_ratio = (int(motion["end_frame"]) - local_start + 1) / local_duration
            outside = (lower is not None and start_ratio < lower) or (upper is not None and end_ratio > upper)
            if outside:
                recommended = {
                    "build": "0–30%",
                    "breathe": "30–70%",
                    "resolve": "70–100%",
                }[phase]
                findings.append(
                    _finding(
                        "PHASE_TIMING_OUTSIDE_GUIDE",
                        "warning",
                        "motion",
                        spec_path,
                        motion=motion,
                        message=(
                            f"{phase} motion falls outside the recommended {recommended} "
                            f"{'scene ' + str(scene_id) if scene is not None else 'composition'} segment."
                        ),
                        fix=f"Retiming this motion into {recommended}, or document the deliberate overlap.",
                    )
                )

            motion_keys = list(motion.get("keys", []))
            for key in motion_keys[1:] if len(motion_keys) == 2 else []:
                ease = str(key.get("ease", "linear"))
                if phase == "build" and _is_in_only(ease):
                    findings.append(
                        _finding(
                            "ENTRANCE_EASING_DIRECTION",
                            "warning",
                            "motion",
                            spec_path,
                            motion=motion,
                            message=f"Build motion uses {ease}; entrances normally decelerate with an .out ease.",
                            fix="Use the matching .out easing or an explicit cubic-bezier that decelerates into rest.",
                        )
                    )
                elif phase == "resolve" and _is_out_only(ease):
                    findings.append(
                        _finding(
                            "EXIT_EASING_DIRECTION",
                            "warning",
                            "motion",
                            spec_path,
                            motion=motion,
                            message=f"Resolve motion uses {ease}; exits normally accelerate with an .in ease.",
                            fix="Use the matching .in easing or an explicit cubic-bezier that accelerates out.",
                        )
                    )
                elif phase == "breathe" and motion.get("atom") == "point.curve" and not _is_in_out(ease):
                    findings.append(
                        _finding(
                            "MOVE_EASING_DIRECTION",
                            "warning",
                            "motion",
                            spec_path,
                            motion=motion,
                            message=f"Breathe position motion uses {ease}; position-to-position moves normally use .inOut.",
                            fix="Use an .inOut easing unless the move intentionally starts or ends at rest outside this segment.",
                        )
                    )

    findings.extend(_variety_findings(motions, spec_path, fps))
    return findings


def _variety_findings(
    motions: list[Mapping[str, Any]], spec_path: str, fps: float
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for phase in ("build", "breathe", "resolve"):
        members = [motion for motion in motions if motion.get("phase") == phase]
        if len(members) < 3:
            continue
        easings = [_primary_easing(motion) for motion in members]
        durations = [int(motion["end_frame"]) - int(motion["start_frame"]) for motion in members]
        directions = [_direction(motion) for motion in members]
        phase_range = _motions_range(members, fps)
        if len(set(easings)) == 1:
            findings.append(
                _finding(
                    "MOTION_EASING_HOMOGENEOUS",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"All {len(members)} {phase} motions use {easings[0]}.",
                    fix="Vary easing by visual role; reserve the strongest curve for the primary element.",
                    time_range=phase_range,
                    locator=f"motions[phase={phase}]",
                )
            )
        if max(durations) - min(durations) <= 1:
            findings.append(
                _finding(
                    "MOTION_DURATION_HOMOGENEOUS",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"All {len(members)} {phase} motions have effectively the same duration.",
                    fix="Use distinct primary, secondary, and accent durations.",
                    time_range=phase_range,
                    locator=f"motions[phase={phase}]",
                )
            )
        known_directions = [direction for direction in directions if direction is not None]
        if len(known_directions) >= 3 and len(set(known_directions)) == 1:
            findings.append(
                _finding(
                    "MOTION_DIRECTION_HOMOGENEOUS",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"All directional {phase} motions enter from {known_directions[0]}.",
                    fix="Vary direction by hierarchy or keep secondary elements stationary and reveal them by mask/opacity.",
                    time_range=phase_range,
                    locator=f"motions[phase={phase}]",
                )
            )
    all_durations = [
        int(motion["end_frame"]) - int(motion["start_frame"])
        for motion in motions
        if int(motion["end_frame"]) > int(motion["start_frame"])
    ]
    if len(all_durations) >= 3 and max(all_durations) < min(all_durations) * 3:
        findings.append(
            _finding(
                "MOTION_RHYTHM_FLAT",
                "warning",
                "motion",
                spec_path,
                message="The slowest primary motion is less than 3× the fastest motion.",
                fix="Create a clearer rhythm by separating primary and accent durations to at least a 3:1 ratio.",
                time_range=_motions_range(motions, fps),
                locator="motions",
            )
        )
    return findings


def _creative_findings(
    spec: Mapping[str, Any], plan: Mapping[str, Any], spec_path: str
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    design = plan.get("design") if isinstance(plan.get("design"), Mapping) else {}
    tools = list(plan.get("tools", []))
    text_tools = [tool for tool in tools if tool.get("reg_id") == "TextPlus"]

    palette = design.get("palette") if isinstance(design.get("palette"), Mapping) else {}
    missing_colors = [role for role in ("background", "foreground", "accent") if role not in palette]
    if missing_colors:
        findings.append(
            _finding(
                "PALETTE_DECLARATION_MISSING",
                "warning",
                "creative",
                spec_path,
                message=f"The design palette is missing: {', '.join(missing_colors)}.",
                fix="Declare design.palette.background, foreground, and accent as reusable color roles.",
                locator="design.palette",
            )
        )

    focal_points = design.get("focal_points")
    if not isinstance(focal_points, list) or len(focal_points) < 2:
        findings.append(
            _finding(
                "FOCAL_POINTS_INSUFFICIENT",
                "warning",
                "creative",
                spec_path,
                message="The composition does not declare at least two visual focal points.",
                fix="Declare design.focal_points with a primary subject and a secondary/accent target.",
                locator="design.focal_points",
            )
        )

    layers = design.get("layers") if isinstance(design.get("layers"), Mapping) else {}
    missing_layers = [role for role in ("background", "content", "accent") if not layers.get(role)]
    if missing_layers:
        findings.append(
            _finding(
                "VISUAL_LAYERS_MISSING",
                "warning",
                "creative",
                spec_path,
                message=f"The design layer roles are missing: {', '.join(missing_layers)}.",
                fix="Map Tool ids under design.layers.background, content, and accent.",
                locator="design.layers",
            )
        )

    typography = design.get("typography") if isinstance(design.get("typography"), Mapping) else {}
    if len(text_tools) >= 2 and len(typography) < 2:
        findings.append(
            _finding(
                "TYPOGRAPHY_HIERARCHY_MISSING",
                "warning",
                "creative",
                spec_path,
                message="Multiple TextPlus Tools have no declared typography hierarchy.",
                fix="Declare at least two design.typography roles such as headline and body/data_label.",
                locator="design.typography",
            )
        )

    for tool in text_tools:
        text = tool.get("inputs", {}).get("StyledText")
        if not isinstance(text, str) or not text.strip():
            continue
        role = _typography_role_for_tool(typography, str(tool["id"]))
        if role is None:
            findings.append(
                _finding(
                    "TEXT_READING_TIME_UNDECLARED",
                    "warning",
                    "creative",
                    spec_path,
                    tool=str(tool["id"]),
                    message=f"Text Tool {tool['id']} has no typography role with min_read_seconds.",
                    fix="Assign the Tool under design.typography.<role>.tools and declare min_read_seconds.",
                    locator=f"tools[id={tool['id']}].inputs.StyledText",
                )
            )
            continue
        min_read = role[1].get("min_read_seconds")
        estimated = max(0.8, len(text.strip()) / 12.0)
        if not isinstance(min_read, (int, float)) or isinstance(min_read, bool):
            findings.append(
                _finding(
                    "TEXT_READING_TIME_UNDECLARED",
                    "warning",
                    "creative",
                    spec_path,
                    tool=str(tool["id"]),
                    message=f"Typography role {role[0]} has no numeric min_read_seconds.",
                    fix=f"Set min_read_seconds to at least {estimated:.2f}s for the current text.",
                    locator=f"design.typography.{role[0]}.min_read_seconds",
                )
            )
        elif float(min_read) < estimated:
            findings.append(
                _finding(
                    "TEXT_READING_TIME_SHORT",
                    "warning",
                    "creative",
                    spec_path,
                    tool=str(tool["id"]),
                    message=f"Declared read time {float(min_read):.2f}s is below the {estimated:.2f}s structural estimate.",
                    fix="Increase min_read_seconds, shorten the copy, or split it across scenes.",
                    locator=f"design.typography.{role[0]}.min_read_seconds",
                )
            )

    numeric_texts = [
        tool for tool in text_tools
        if any(character.isdigit() for character in str(tool.get("inputs", {}).get("StyledText", "")))
    ]
    visual_shapes = [
        tool for tool in tools
        if tool.get("reg_id") in {"Background", "EllipseMask", "RectangleMask", "PolygonMask"}
    ]
    if numeric_texts and not visual_shapes:
        findings.append(
            _finding(
                "DATA_VISUAL_WEIGHT_MISSING",
                "warning",
                "creative",
                spec_path,
                message="Numeric TextPlus content has no declared shape, bar, ring, or mask visual weight.",
                fix="Pair the data with a Background/Mask visual encoding instead of presenting only a number.",
                locator="tools",
            )
        )

    panel_count = sum(tool.get("reg_id") == "RectangleMask" for tool in tools)
    centered_count = sum(
        tool.get("inputs", {}).get("Center") in ([0.5, 0.5], (0.5, 0.5))
        for tool in tools
    )
    if panel_count >= 6 or (len(tools) >= 6 and centered_count >= 6):
        findings.append(
            _finding(
                "WEB_LAYOUT_DENSITY",
                "warning",
                "creative",
                spec_path,
                message="The graph resembles a dense card/dashboard layout rather than a video composition.",
                fix="Reduce panels, vary scale/position, and establish one dominant video focal point.",
                locator="tools",
            )
        )
    return findings


def _scene_findings(plan: Mapping[str, Any], spec_path: str) -> list[dict[str, Any]]:
    scenes = list(plan.get("scenes", []))
    if not scenes:
        return []
    fps = float(plan.get("fps") or 25.0)
    motions = list(plan.get("motions", []))
    findings: list[dict[str, Any]] = []
    for index, scene in enumerate(scenes):
        scene_id = str(scene["id"])
        transition = scene.get("transition")
        scene_range = _range_dict(int(scene["start_frame"]), int(scene["end_frame"]), fps)
        locator = f"scenes[id={scene_id}].transition"
        is_final = index == len(scenes) - 1
        scene_motions = [motion for motion in motions if motion.get("scene") == scene_id]
        resolve_motions = [motion for motion in scene_motions if motion.get("phase") == "resolve"]
        if is_final:
            continue
        if transition is None:
            findings.append(
                _finding(
                    "SCENE_TRANSITION_MISSING",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"Non-final scene {scene_id} does not declare a transition strategy.",
                    fix="Declare transition.strategy as transition-owned, explicit-exit, or cut.",
                    time_range=scene_range,
                    locator=locator,
                )
            )
            continue
        strategy = transition["strategy"]
        ownership = transition.get("ownership") or (
            "transition-owned" if strategy == "cut" else strategy
        )
        family = transition.get("family") or ("cut" if strategy == "cut" else None)
        relation = transition.get("relation")
        rationale = transition.get("rationale")
        if ownership == "explicit-exit" and not rationale:
            findings.append(
                _finding(
                    "SCENE_TRANSITION_RATIONALE_MISSING",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"Scene {scene_id} selects {ownership} without recording why.",
                    fix="Add a concise transition.rationale explaining the intentional non-default strategy.",
                    time_range=scene_range,
                    locator=locator,
                )
            )
        if family == "cut" and not rationale and relation != "disruption":
            findings.append(
                _finding(
                    "SCENE_TRANSITION_RATIONALE_MISSING",
                    "error",
                    "motion",
                    spec_path,
                    message=f"Scene {scene_id} selects a hard cut without rationale or disruption relation.",
                    fix="Add transition.rationale or set transition.relation to disruption.",
                    time_range=scene_range,
                    locator=locator,
                )
            )
        if ownership == "transition-owned" and resolve_motions:
            findings.append(
                _finding(
                    "SCENE_TRANSITION_DOUBLE_EXIT",
                    "error",
                    "motion",
                    spec_path,
                    motion=resolve_motions[0],
                    message=(
                        f"Scene {scene_id} delegates exit to the transition but also declares "
                        f"{len(resolve_motions)} resolve motion(s)."
                    ),
                    fix="Remove the scene-local resolve motions or change strategy to explicit-exit with rationale.",
                    time_range=scene_range,
                    locator=locator,
                )
            )
        if ownership == "explicit-exit" and not resolve_motions:
            findings.append(
                _finding(
                    "SCENE_EXPLICIT_EXIT_MISSING",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"Scene {scene_id} selects explicit-exit but has no resolve motion.",
                    fix="Add scene-local resolve motion(s), or use transition-owned.",
                    time_range=scene_range,
                    locator=locator,
                )
            )
    for previous, current in zip(scenes, scenes[1:]):
        if int(current["start_frame"]) > int(previous["end_frame"]):
            findings.append(
                _finding(
                    "SCENE_TIMELINE_GAP",
                    "warning",
                    "motion",
                    spec_path,
                    message=f"Scenes {previous['id']} and {current['id']} leave an uncovered timeline gap.",
                    fix="Close the scene boundary or explicitly cover the interval with a transition scene.",
                    time_range=_range_dict(
                        int(previous["end_frame"]), int(current["start_frame"]), fps
                    ),
                    locator=f"scenes[id={current['id']}].start",
                )
            )
    return findings


def _priority_findings(plan: Mapping[str, Any], spec_path: str) -> list[dict[str, Any]]:
    priority = list(plan.get("design", {}).get("visual_priority", []))
    if not priority:
        return []
    priority_index = {tool: index for index, tool in enumerate(priority)}
    fps = float(plan.get("fps") or 25.0)
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for motion in plan.get("motions", []):
        source = motion.get("source_motion")
        if source is not None:
            groups.setdefault(str(source), []).append(motion)
    findings: list[dict[str, Any]] = []
    for source, motions in groups.items():
        if len(motions) < 2:
            continue
        ordered = sorted(motions, key=lambda motion: int(motion.get("sequence_index", 0)))
        target_tools = [str(motion["target"]).split(".", 1)[0] for motion in ordered]
        undeclared = [tool for tool in target_tools if tool not in priority_index]
        motion_range = _motions_range(ordered, fps)
        if undeclared:
            findings.append(
                _finding(
                    "STAGGER_PRIORITY_UNDECLARED",
                    "warning",
                    "motion",
                    spec_path,
                    motion=ordered[0],
                    message=f"Sequence {source} contains Tool(s) absent from design.visual_priority: {', '.join(undeclared)}.",
                    fix="Add every stagger target to design.visual_priority in highest-to-lowest importance order.",
                    time_range=motion_range,
                    locator="design.visual_priority",
                )
            )
            continue
        expected = sorted(target_tools, key=lambda tool: priority_index[tool])
        if target_tools != expected:
            findings.append(
                _finding(
                    "STAGGER_PRIORITY_ORDER",
                    "warning",
                    "motion",
                    spec_path,
                    motion=ordered[0],
                    message=f"Sequence {source} order {target_tools} does not follow visual priority {expected}.",
                    fix="Reorder sequence.targets so the most important declared Tool moves first.",
                    time_range=motion_range,
                    locator=f"sequences[motion={source}].targets",
                )
            )
    return findings


def _assertion_findings(
    plan: Mapping[str, Any], spec_path: str
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    motions = list(plan.get("motions", []))
    by_id = {str(motion["id"]): motion for motion in motions}
    tools = list(plan.get("tools", []))
    fps = float(plan.get("fps") or 25.0)
    for assertion in plan.get("assertions", []):
        assertion_id = str(assertion["id"])
        assertion_type = assertion["type"]
        locator = f"assertions[id={assertion_id}]"
        if assertion_type == "before":
            first = by_id[assertion["first"]]
            second = by_id[assertion["second"]]
            if int(first["end_frame"]) > int(second["start_frame"]):
                findings.append(
                    _finding(
                        "ASSERTION_BEFORE_FAILED",
                        "error",
                        "assertion",
                        spec_path,
                        motion=first,
                        message=(
                            f"Motion {first['id']} ends at frame {first['end_frame']}, after "
                            f"{second['id']} starts at frame {second['start_frame']}."
                        ),
                        fix="Retime the first motion to finish on or before the second motion starts.",
                        time_range=_range_dict(
                            int(first["start_frame"]), int(second["end_frame"]), fps
                        ),
                        locator=locator,
                    )
                )
            continue

        target = str(assertion["target"])
        target_motions = [motion for motion in motions if motion.get("target") == target]
        tool, input_id = _split_target(target)
        if assertion_type == "appearsBy":
            at_frame = int(assertion["at_frame"])
            value = _planned_value_at(target, at_frame, target_motions, tools)
            if not _appears(value, float(assertion["threshold"])):
                findings.append(
                    _finding(
                        "ASSERTION_APPEARS_BY_FAILED",
                        "error",
                        "assertion",
                        spec_path,
                        tool=tool,
                        input_id=input_id,
                        message=f"{target} is not structurally visible by frame {at_frame}.",
                        fix="Add a visible key on or before the deadline, or correct the assertion target/threshold.",
                        time_range=_range_dict(at_frame, at_frame, fps),
                        locator=locator,
                    )
                )
            continue

        start = int(assertion["start_frame"])
        end = int(assertion["end_frame"])
        assertion_range = _range_dict(start, end, fps)
        if assertion_type == "staysInFrame":
            margin = float(assertion["margin"])
            points = _point_controls_in_range(target_motions, start, end)
            static_value = _static_target_value(target, tools)
            if not points and isinstance(static_value, list):
                points.append(static_value)
            invalid = [point for point in points if not _point_in_frame(point, margin)]
            if not points or invalid:
                reason = "cannot be evaluated as a Point curve" if not points else f"has {len(invalid)} out-of-frame key/control points"
                findings.append(
                    _finding(
                        "ASSERTION_STAYS_IN_FRAME_FAILED",
                        "error",
                        "assertion",
                        spec_path,
                        tool=tool,
                        input_id=input_id,
                        message=f"{target} {reason} in the asserted range.",
                        fix="Keep Center keys and Bezier controls inside the declared margin, or target a Point input.",
                        time_range=assertion_range,
                        locator=locator,
                    )
                )
            continue

        moving_intervals = _moving_intervals(target_motions, start, end)
        max_gap = _maximum_gap(moving_intervals, start, end)
        if max_gap > int(assertion["max_idle_frames"]):
            findings.append(
                _finding(
                    "ASSERTION_KEEPS_MOVING_FAILED",
                    "error",
                    "assertion",
                    spec_path,
                    tool=tool,
                    input_id=input_id,
                    message=(
                        f"{target} has an idle gap of {max_gap} frames; the allowed maximum is "
                        f"{assertion['max_idle_frames']} frames."
                    ),
                    fix="Extend or overlap non-flat motion segments, shorten the assertion range, or increase max_idle explicitly.",
                    time_range=assertion_range,
                    locator=locator,
                )
            )
    return findings


def _planned_value_at(
    target: str,
    frame: int,
    motions: list[Mapping[str, Any]],
    tools: list[Mapping[str, Any]],
) -> Any:
    candidates: list[tuple[int, Any]] = []
    for motion in motions:
        for key in motion.get("keys", []):
            if int(key["frame"]) <= frame:
                candidates.append((int(key["frame"]), key.get("value")))
    if candidates:
        return max(candidates, key=lambda candidate: candidate[0])[1]
    return _static_target_value(target, tools)


def _static_target_value(target: str, tools: list[Mapping[str, Any]]) -> Any:
    tool_id, input_id = _split_target(target)
    for tool in tools:
        if tool.get("id") == tool_id:
            return tool.get("inputs", {}).get(input_id)
    return None


def _appears(value: Any, threshold: float) -> bool:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) > threshold
    if isinstance(value, list) and len(value) >= 2:
        return _point_in_frame(value, 0.0)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def _point_controls_in_range(
    motions: list[Mapping[str, Any]], start: int, end: int
) -> list[list[float]]:
    points: list[list[float]] = []
    for motion in motions:
        keys = list(motion.get("keys", []))
        for key in keys:
            frame = int(key["frame"])
            value = key.get("value")
            if start <= frame <= end and isinstance(value, list):
                points.append([float(component) for component in value])
        for left, right in zip(keys, keys[1:]):
            if int(right["frame"]) < start or int(left["frame"]) > end:
                continue
            left_value = left.get("value")
            right_value = right.get("value")
            if not isinstance(left_value, list) or not isinstance(right_value, list):
                continue
            rh = left.get("rh")
            lh = right.get("lh")
            if isinstance(rh, Mapping) and isinstance(rh.get("value"), list):
                points.append([
                    float(value) + float(delta)
                    for value, delta in zip(left_value, rh["value"])
                ])
            if isinstance(lh, Mapping) and isinstance(lh.get("value"), list):
                points.append([
                    float(value) + float(delta)
                    for value, delta in zip(right_value, lh["value"])
                ])
    return points


def _point_in_frame(point: list[Any], margin: float) -> bool:
    if len(point) < 2:
        return False
    return all(margin <= float(component) <= 1.0 - margin for component in point[:2])


def _moving_intervals(
    motions: list[Mapping[str, Any]], start: int, end: int
) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for motion in motions:
        keys = list(motion.get("keys", []))
        for left, right in zip(keys, keys[1:]):
            if left.get("value") == right.get("value"):
                continue
            interval_start = max(start, int(left["frame"]))
            interval_end = min(end, int(right["frame"]))
            if interval_end > interval_start:
                intervals.append((interval_start, interval_end))
    intervals.sort()
    merged: list[tuple[int, int]] = []
    for interval in intervals:
        if merged and interval[0] <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], interval[1]))
        else:
            merged.append(interval)
    return merged


def _maximum_gap(intervals: list[tuple[int, int]], start: int, end: int) -> int:
    cursor = start
    maximum = 0
    for interval_start, interval_end in intervals:
        maximum = max(maximum, interval_start - cursor)
        cursor = max(cursor, interval_end)
    return max(maximum, end - cursor)


def _normalize_existing(
    raw: Mapping[str, Any],
    motions: list[Mapping[str, Any]],
    plan: Mapping[str, Any],
    spec_path: str,
) -> dict[str, Any]:
    code = str(raw.get("code", "UNKNOWN_FINDING"))
    motion_id = raw.get("motion")
    motion = next((candidate for candidate in motions if candidate.get("id") == motion_id), None)
    target = str(raw.get("target") or (motion or {}).get("target") or "")
    tool, input_id = _split_target(target)
    if raw.get("tool") is not None:
        tool = str(raw["tool"])
    fps = float(plan.get("fps") or 25.0)
    time_range = _raw_time_range(raw, motion, fps)
    normalized = dict(raw)
    normalized.update(
        {
            "code": code,
            "severity": str(raw.get("severity", "warning")),
            "category": str(raw.get("category", "structure")),
            "spec_path": spec_path,
            "locator": str(raw.get("locator") or _locator(motion_id, tool, input_id)),
            "motion": motion_id,
            "tool": tool,
            "input": input_id,
            "time_range": time_range,
            "message": str(raw.get("message") or _DEFAULT_MESSAGES.get(code, code.replace("_", " ").title())),
            "fix": str(raw.get("fix") or _DEFAULT_FIXES.get(code, "Review this finding and update the Motion Spec explicitly.")),
        }
    )
    return normalized


def _finding(
    code: str,
    severity: str,
    category: str,
    spec_path: str,
    *,
    message: str,
    fix: str,
    motion: Mapping[str, Any] | None = None,
    tool: str | None = None,
    input_id: str | None = None,
    time_range: dict[str, Any] | None = None,
    locator: str | None = None,
) -> dict[str, Any]:
    motion_id = str(motion["id"]) if motion is not None else None
    if motion is not None:
        motion_tool, motion_input = _split_target(str(motion.get("target", "")))
        tool = tool or motion_tool
        input_id = input_id or motion_input
        time_range = time_range or _range_dict(
            int(motion["start_frame"]),
            int(motion["end_frame"]),
            _motion_fps(motion),
        )
    return {
        "code": code,
        "severity": severity,
        "category": category,
        "spec_path": spec_path,
        "locator": locator or _locator(motion_id, tool, input_id),
        "motion": motion_id,
        "tool": tool,
        "input": input_id,
        "time_range": time_range,
        "message": message,
        "fix": fix,
    }


def _motion_fps(motion: Mapping[str, Any]) -> float:
    frame_duration = int(motion["end_frame"]) - int(motion["start_frame"])
    second_duration = float(motion["end_seconds"]) - float(motion["start_seconds"])
    return frame_duration / second_duration if second_duration > 0 else 25.0


def _raw_time_range(
    raw: Mapping[str, Any], motion: Mapping[str, Any] | None, fps: float
) -> dict[str, Any] | None:
    if motion is not None:
        return _range_dict(int(motion["start_frame"]), int(motion["end_frame"]), fps)
    raw_range = raw.get("range") or raw.get("frames")
    if isinstance(raw_range, list) and len(raw_range) == 2 and all(isinstance(value, int) for value in raw_range):
        return _range_dict(raw_range[0], raw_range[1], fps)
    return None


def _range_dict(start: int, end: int, fps: float) -> dict[str, Any]:
    return {
        "start_frame": start,
        "end_frame": end,
        "start_seconds": start / fps,
        "end_seconds": end / fps,
    }


def _motions_range(motions: list[Mapping[str, Any]], fps: float) -> dict[str, Any]:
    return _range_dict(
        min(int(motion["start_frame"]) for motion in motions),
        max(int(motion["end_frame"]) for motion in motions),
        fps,
    )


def _primary_easing(motion: Mapping[str, Any]) -> str:
    keys = list(motion.get("keys", []))
    return str(keys[1].get("ease", "linear")) if len(keys) > 1 else "linear"


def _direction(motion: Mapping[str, Any]) -> str | None:
    keys = list(motion.get("keys", []))
    if len(keys) < 2:
        return None
    start = keys[0].get("value")
    end = keys[-1].get("value")
    if isinstance(start, list) and isinstance(end, list) and len(start) >= 2 and len(end) >= 2:
        dx = float(end[0]) - float(start[0])
        dy = float(end[1]) - float(start[1])
        if math.isclose(dx, 0.0) and math.isclose(dy, 0.0):
            return None
        if abs(dx) >= abs(dy):
            return "right" if dx > 0 else "left"
        return "down" if dy > 0 else "up"
    return None


def _is_in_only(ease: str) -> bool:
    return ease.endswith(".in") or ease in {"back.in", "bounce.in", "elastic.in"}


def _is_out_only(ease: str) -> bool:
    return ease.endswith(".out") or ease in {"back.out", "bounce.out", "elastic.out"}


def _is_in_out(ease: str) -> bool:
    return ease == "linear" or ease.endswith(".inOut") or ease.startswith("cubic-bezier(")


def _typography_role_for_tool(
    typography: Mapping[str, Any], tool_id: str
) -> tuple[str, Mapping[str, Any]] | None:
    for name, raw_role in typography.items():
        if not isinstance(raw_role, Mapping):
            continue
        tools = raw_role.get("tools", [])
        if isinstance(tools, list) and tool_id in tools:
            return str(name), raw_role
    return None


def _split_target(target: str) -> tuple[str | None, str | None]:
    if "." not in target:
        return (target or None), None
    tool, input_id = target.split(".", 1)
    return tool or None, input_id or None


def _locator(motion: Any, tool: Any, input_id: Any) -> str:
    if motion:
        return f"motions[id={motion}]"
    if tool and input_id:
        return f"tools[id={tool}].inputs.{input_id}"
    if tool:
        return f"tools[id={tool}]"
    return "$"


def _deduplicate(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for finding in findings:
        time_range = finding.get("time_range") or {}
        key = (
            finding["code"],
            finding.get("motion"),
            finding.get("tool"),
            finding.get("input"),
            time_range.get("start_frame"),
            time_range.get("end_frame"),
        )
        unique.setdefault(key, finding)
    return list(unique.values())


def _finding_sort_key(finding: Mapping[str, Any]) -> tuple[Any, ...]:
    severity_order = {"error": 0, "warning": 1, "info": 2}
    time_range = finding.get("time_range") or {}
    return (
        severity_order.get(str(finding.get("severity")), 9),
        time_range.get("start_frame", -1),
        str(finding.get("code", "")),
        str(finding.get("motion") or finding.get("tool") or ""),
    )
