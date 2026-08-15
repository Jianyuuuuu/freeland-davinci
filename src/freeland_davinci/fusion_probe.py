from __future__ import annotations

from datetime import datetime
from types import MappingProxyType
from typing import Any, Iterable

from freeland_davinci.resolve import DavinciError, ErrorCode


PROBE_DEFINITIONS = MappingProxyType(
    {
        "graph-create": {
            "data_types": ["Tool", "Input", "Output", "Link", "FlowViewPosition"],
            "capabilities": ["graph.tool-input-output-link-layout", "shadow.create-verify-promote"],
        },
        "number-bezier": {
            "data_types": ["Number", "BezierSpline", "LH", "RH"],
            "capabilities": ["curve.number-bezier-sparse"],
        },
        "point-path": {
            "data_types": ["Point", "Path", "Polyline", "Displacement"],
            "capabilities": ["curve.point"],
        },
        "path-geometry-progress": {
            "data_types": ["Path", "Polyline", "Displacement"],
            "capabilities": ["path.geometry-progress"],
        },
        "key-stretcher": {
            "data_types": ["Number", "BezierSpline", "KeyStretcherMod"],
            "capabilities": ["modifier.key-stretcher"],
        },
        "hero-candidate-render": {
            "data_types": ["ActiveFusionComp", "PNG", "RGBPixelReadback"],
            "capabilities": ["render.hero-frames", "shadow.active-comp-render"],
        },
        "anim-curves": {
            "data_types": ["Number", "LUTLookup", "AnimCurves"],
            "capabilities": ["modifier.anim-curves-discovery"],
        },
    }
)

RUNNABLE_PROBES = frozenset(
    {
        "graph-create",
        "number-bezier",
        "point-path",
        "path-geometry-progress",
        "key-stretcher",
        "hero-candidate-render",
        "anim-curves",
    }
)


def probe_request_id(request_id: str, suffix: str, index: int) -> str:
    return f"{request_id[:36]}-{index}-{suffix[:20]}"[:64]


def validate_probe_selection(probe_ids: Iterable[str]) -> list[str]:
    selected = list(probe_ids)
    if not selected:
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one Fusion probe id is required")
    if len(selected) != len(set(selected)):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Fusion probe ids must be unique")
    unknown = sorted(set(selected) - set(PROBE_DEFINITIONS))
    if unknown:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Unknown Fusion probe ids",
            {"unknown": unknown, "available": sorted(PROBE_DEFINITIONS)},
        )
    return selected


def build_probe_evidence_template(
    *,
    request_id: str,
    timeout_seconds: float,
    resolve_version: Any,
    target: dict[str, Any],
    probe_ids: Iterable[str],
) -> dict[str, Any]:
    selected = validate_probe_selection(probe_ids)
    data_types = sorted(
        {
            data_type
            for probe_id in selected
            for data_type in PROBE_DEFINITIONS[probe_id]["data_types"]
        }
    )
    return {
        "schema_version": 1,
        "timestamp_local": datetime.now().astimezone().date().isoformat(),
        "operation": "fusion.probe.run",
        "request_id": request_id,
        "supervised": True,
        "timeout_seconds": float(timeout_seconds),
        "mutation_performed": False,
        "status": "not_run",
        "resolve_version": resolve_version,
        "runtime_mode": "remote_python_isolated_probe_preflight",
        "target": target,
        "data_types": data_types,
        "write_result": None,
        "readback_result": None,
        "cleanup_result": None,
        "error": None,
        "capabilities_promoted": [],
        "next_step": "Run each selected mutation probe serially with settle/readback/cleanup; never retry an unknown-state timeout.",
    }


def probe_plan(probe_ids: Iterable[str]) -> list[dict[str, Any]]:
    selected = validate_probe_selection(probe_ids)
    result = []
    for probe_id in selected:
        steps = ["write", "settle", "export_readback", "verify"]
        if probe_id == "hero-candidate-render":
            steps.extend(["load_active_comp", "render_png", "pixel_readback"])
        elif probe_id == "anim-curves":
            steps.extend(["add_lutlookup", "enumerate_stable_input_ids"])
        elif probe_id == "key-stretcher":
            steps.extend(["runtime_get_set_remove", "runtime_add_get_remove"])
        steps.extend(["cleanup", "cleanup_readback"])
        result.append(
            {
                "id": probe_id,
                **PROBE_DEFINITIONS[probe_id],
                "steps": steps,
                "automatic_retry": False,
            }
        )
    return result


def probe_motion_spec(probe_id: str, *, duration_frames: int) -> dict[str, Any]:
    """Return one deterministic, internal Motion Spec for an isolated probe."""

    validate_probe_selection([probe_id])
    if probe_id not in RUNNABLE_PROBES:
        raise DavinciError(
            ErrorCode.UNSUPPORTED_OPERATION,
            f"Fusion probe has no serializer: {probe_id}",
            {
                "probe_id": probe_id,
                "status": "capability_unverified",
                "fallback": None,
            },
        )
    if isinstance(duration_frames, bool) or not isinstance(duration_frames, int) or duration_frames < 9:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Fusion probe composition must be at least 9 frames",
            {"duration_frames": duration_frames},
        )
    end = duration_frames - 1
    middle = end // 2
    layout = {"style": "08-horizontal", "origin_x": -10}
    common = {
        "schema_version": 1,
        "composition": {"range": {"start": "0f"}},
        "layout": layout,
        "tools": [],
        "links": [],
        "motions": [],
    }
    if probe_id == "graph-create":
        common["tools"] = [
            {
                "id": "Probe_Background",
                "reg_id": "Background",
                "layout": {"column": 0, "role": "source"},
                "inputs": {"TopLeftRed": 0.125, "TopLeftGreen": 0.25, "TopLeftBlue": 0.5},
            },
            {"id": "Probe_Merge", "reg_id": "Merge", "layout": {"column": 1, "role": "main"}},
            {"id": "Probe_Output", "reg_id": "MediaOut", "layout": {"column": 2, "role": "main"}},
        ]
        common["links"] = [
            {"from": "Probe_Background.Output", "to": "Probe_Merge.Foreground"},
            {"from": "Probe_Merge.Output", "to": "Probe_Output.Input"},
        ]
    elif probe_id == "number-bezier":
        common["tools"] = [
            {"id": "Probe_Number", "reg_id": "Background", "layout": {"column": 0, "role": "source"}},
            {"id": "Probe_Output", "reg_id": "MediaOut", "layout": {"column": 1, "role": "main"}},
        ]
        common["links"] = [{"from": "Probe_Number.Output", "to": "Probe_Output.Input"}]
        common["motions"] = [
            {
                "id": "probe_number",
                "target": "Probe_Number.TopLeftRed",
                "phase": "build",
                "keys": [
                    {"at": "0f", "value": 0},
                    {"at": f"{end}f", "value": 1, "ease": "power3.out"},
                ],
            }
        ]
    elif probe_id == "point-path":
        common["tools"] = [
            {"id": "Probe_Source", "reg_id": "Background", "layout": {"column": 0, "role": "source"}},
            {"id": "Probe_Transform", "reg_id": "Transform", "layout": {"column": 1, "role": "main"}},
            {"id": "Probe_Output", "reg_id": "MediaOut", "layout": {"column": 2, "role": "main"}},
        ]
        common["links"] = [
            {"from": "Probe_Source.Output", "to": "Probe_Transform.Input"},
            {"from": "Probe_Transform.Output", "to": "Probe_Output.Input"},
        ]
        common["motions"] = [
            {
                "id": "probe_point",
                "target": "Probe_Transform.Center",
                "phase": "build",
                "keys": [
                    {"at": "0f", "value": [0.25, 0.5]},
                    {"at": f"{end}f", "value": [0.75, 0.5], "ease": "sine.inOut"},
                ],
            }
        ]
    elif probe_id == "path-geometry-progress":
        common["tools"] = [
            {"id": "Probe_Ball", "reg_id": "EllipseMask", "layout": {"column": 0, "role": "main"}},
            {"id": "Probe_Path", "reg_id": "Path", "layout": {"column": 0, "role": "modifier"}},
            {"id": "Probe_Output", "reg_id": "MediaOut", "layout": {"column": 1, "role": "main"}},
        ]
        common["links"] = [{"from": "Probe_Ball.Mask", "to": "Probe_Output.Input"}]
        common["paths"] = [
            {
                "id": "probe_path",
                "tool": "Probe_Path",
                "target": "Probe_Ball.Center",
                "geometry": {
                    "points": [[0.2, 0.25], [0.5, 0.75], [0.8, 0.25]],
                    "closed": False,
                },
            }
        ]
        common["motions"] = [
            {
                "id": "probe_path_progress",
                "target": "Probe_Path.Displacement",
                "path": "probe_path",
                "atom": "path.progress",
                "phase": "build",
                "keys": [
                    {"at": "0f", "value": 0},
                    {"at": f"{end}f", "value": 1, "ease": "power3.inOut"},
                ],
            }
        ]
    elif probe_id == "key-stretcher":
        common["tools"] = [
            {"id": "Probe_Merge", "reg_id": "Merge", "layout": {"column": 0, "role": "main"}},
            {"id": "Probe_Output", "reg_id": "MediaOut", "layout": {"column": 1, "role": "main"}},
        ]
        common["links"] = [{"from": "Probe_Merge.Output", "to": "Probe_Output.Input"}]
        common["motions"] = [
            {
                "id": "probe_stretch",
                "target": "Probe_Merge.Blend",
                "phase": "build",
                "stretch": {"start": f"{max(1, middle - 1)}f", "end": f"{min(end - 1, middle + 1)}f"},
                "keys": [
                    {"at": "0f", "value": 0},
                    {"at": f"{end}f", "value": 1, "ease": "power3.out"},
                ],
            }
        ]
    elif probe_id == "hero-candidate-render":
        common["tools"] = [
            {
                "id": "Probe_HeroRed",
                "reg_id": "Background",
                "layout": {"column": 0, "role": "source"},
                "inputs": {
                    "TopLeftRed": 1,
                    "TopLeftGreen": 0,
                    "TopLeftBlue": 0,
                    "TopLeftAlpha": 1,
                },
            },
            {
                "id": "Probe_HeroOutput",
                "reg_id": "MediaOut",
                "layout": {"column": 1, "role": "main"},
            },
        ]
        common["links"] = [
            {"from": "Probe_HeroRed.Output", "to": "Probe_HeroOutput.Input"}
        ]
    elif probe_id == "anim-curves":
        common["tools"] = [
            {
                "id": "Probe_AnimSource",
                "reg_id": "Background",
                "layout": {"column": 0, "role": "source"},
            },
            {
                "id": "Probe_AnimOutput",
                "reg_id": "MediaOut",
                "layout": {"column": 1, "role": "main"},
            },
        ]
        common["links"] = [
            {"from": "Probe_AnimSource.Output", "to": "Probe_AnimOutput.Input"}
        ]
    return common
