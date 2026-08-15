from __future__ import annotations

from typing import Any, Mapping


HERO_FRAME_ROLES = (
    "build_complete",
    "breathe",
    "resolve_boundary",
    "transition_boundary",
)

HERO_FRAME_INTENTS = {
    "build_complete": "review_information_hierarchy_after_build",
    "breathe": "review_pixel_readability_during_hold",
    "resolve_boundary": "review_scene_state_before_resolve",
    "transition_boundary": "review_complete_scene_at_transition_handoff",
}


def plan_hero_frames(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Select deterministic structural review frames without rendering pixels."""

    fps = float(plan.get("fps") or 25.0)
    plan_range = plan.get("range", {})
    range_start = int(plan_range.get("start_frame", 0))
    range_end = int(plan_range.get("end_frame", range_start))
    motions = list(plan.get("motions", []))
    scenes = list(plan.get("scenes", [])) or [
        {
            "id": "composition",
            "start_frame": range_start,
            "end_frame": range_end,
        }
    ]
    selected: dict[tuple[str, int], dict[str, Any]] = {}
    required_visual_roles = _required_visual_roles(plan)
    for scene_index, scene in enumerate(scenes):
        scene_id = str(scene["id"])
        start = int(scene["start_frame"])
        end = int(scene["end_frame"])
        duration = max(1, end - start)
        scene_motions = [
            motion
            for motion in motions
            if not plan.get("scenes") or motion.get("scene") == scene_id
        ]
        build = [motion for motion in scene_motions if motion.get("phase") == "build"]
        breathe = [motion for motion in scene_motions if motion.get("phase") == "breathe"]
        resolve = [motion for motion in scene_motions if motion.get("phase") == "resolve"]
        build_frame = (
            max(int(motion["end_frame"]) for motion in build)
            if build
            else start + round(duration * 0.30)
        )
        if breathe:
            breathe_start = min(int(motion["start_frame"]) for motion in breathe)
            breathe_end = max(int(motion["end_frame"]) for motion in breathe)
            breathe_frame = round((breathe_start + breathe_end) / 2)
            breathe_source = "breathe_motion_midpoint"
        else:
            resolve_start = min((int(motion["start_frame"]) for motion in resolve), default=end)
            breathe_frame = round((build_frame + resolve_start) / 2)
            breathe_source = "build_resolve_midpoint"
        resolve_frame = (
            min(int(motion["start_frame"]) for motion in resolve)
            if resolve
            else end
        )
        candidates = [
            ("build_complete", build_frame, "latest_build_key" if build else "scene_30_percent"),
            ("breathe", breathe_frame, breathe_source),
            ("resolve_boundary", resolve_frame, "earliest_resolve_key" if resolve else "scene_end"),
        ]
        if scene_index < len(scenes) - 1 and scene.get("transition") is not None:
            candidates.append(("transition_boundary", end, "scene_transition_boundary"))
        for role, raw_frame, source in candidates:
            frame = min(end, max(start, int(raw_frame)))
            key = (scene_id, frame)
            if key not in selected:
                selected[key] = {
                    "id": f"{scene_id}-{frame}",
                    "scene": scene_id,
                    "frame": frame,
                    "seconds": frame / fps,
                    "roles": [],
                    "sources": [],
                    "intent": [],
                    "required_roles": list(required_visual_roles),
                    "evidence": {
                        "status": "not_run",
                        "artifact_sha256": None,
                        "pixel_readability_review": "not_run",
                    },
                    "required": True,
                }
            selected[key]["roles"].append(role)
            selected[key]["sources"].append(source)
            selected[key]["intent"].append(HERO_FRAME_INTENTS[role])
    frames = sorted(selected.values(), key=lambda item: (item["frame"], item["scene"]))
    return {
        "version": 1,
        "fps": fps,
        "range": {"start_frame": range_start, "end_frame": range_end},
        "role_contract": list(HERO_FRAME_ROLES),
        "scene_count": len(scenes),
        "frame_count": len(frames),
        "frames": frames,
        "rendered": False,
        "status": "planned",
    }


def _required_visual_roles(plan: Mapping[str, Any]) -> list[str]:
    """Return stable semantic roles that each Hero Frame must make reviewable."""

    design = plan.get("design")
    if not isinstance(design, Mapping):
        return ["composition"]
    roles: list[str] = []
    layers = design.get("layers")
    if isinstance(layers, Mapping):
        roles.extend(f"layer:{role}" for role in sorted(str(role) for role in layers))
    typography = design.get("typography")
    if isinstance(typography, Mapping):
        roles.extend(f"typography:{role}" for role in sorted(str(role) for role in typography))
    focal_points = design.get("focal_points")
    if isinstance(focal_points, list) and focal_points:
        roles.append("focal_point")
    return roles or ["composition"]
