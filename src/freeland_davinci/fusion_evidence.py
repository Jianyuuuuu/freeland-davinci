from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Iterable
import uuid

from freeland_davinci.fusion_probe import probe_request_id, validate_probe_selection
from freeland_davinci.resolve import DavinciError, ErrorCode


_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_STATUS = {"not_run", "probe_passed", "probe_failed", "unknown_state"}
GATE0_OPERATION = "fusion_motion.gate0_duration_batch"
GATE0_REQUIRED_FPS = (24, 25, 30)
GATE0_PROMOTED_CAPABILITY = "timeline.exact-duration-provision"
_REQUIRED = {
    "schema_version",
    "timestamp_local",
    "operation",
    "request_id",
    "supervised",
    "timeout_seconds",
    "mutation_performed",
    "status",
    "capabilities_promoted",
    "next_step",
}
_ALLOWED = _REQUIRED | {
    "resolve_version",
    "runtime_mode",
    "target",
    "data_types",
    "write_result",
    "readback_result",
    "cleanup_result",
    "error",
}


@dataclass(frozen=True)
class EvidenceOutputPlan:
    directory: Path
    paths: tuple[Path, ...]
    request_ids: tuple[str, ...]


def plan_probe_evidence_output(
    output_dir: str,
    *,
    request_id: str,
    probe_ids: Iterable[str],
) -> EvidenceOutputPlan:
    selected = validate_probe_selection(probe_ids)
    if not _REQUEST_ID.fullmatch(request_id):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid Fusion probe request id")
    directory = Path(output_dir).expanduser()
    if directory.is_symlink() or not directory.is_dir():
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Fusion probe evidence directory must exist and must not be a symlink",
            {"evidence_output_dir": str(directory)},
        )
    directory = directory.resolve()
    request_ids = tuple(
        probe_request_id(request_id, probe_id, index)
        for index, probe_id in enumerate(selected, start=1)
    )
    paths = tuple(directory / f"{evidence_id}.json" for evidence_id in request_ids)
    collisions = [str(path) for path in paths if path.exists() or path.is_symlink()]
    if collisions:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Fusion probe evidence output refuses to overwrite existing files",
            {"collisions": collisions},
        )
    return EvidenceOutputPlan(directory, paths, request_ids)


def persist_probe_evidence(
    run_result: dict[str, Any],
    plan: EvidenceOutputPlan,
) -> dict[str, Any]:
    if not isinstance(run_result, dict) or run_result.get("operation") != "fusion.probe.run":
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Expected one fusion.probe.run result")
    results = run_result.get("results")
    if not isinstance(results, list) or not results:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "Fusion probe run produced no evidence records to persist",
        )
    if len(results) > len(plan.paths):
        raise DavinciError(ErrorCode.OPERATION_FAILED, "Probe result count exceeds evidence plan")

    payloads: list[tuple[Path, bytes]] = []
    for index, result in enumerate(results):
        if not isinstance(result, dict) or not isinstance(result.get("evidence"), dict):
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Probe result is missing evidence")
        evidence = result["evidence"]
        expected_request = plan.request_ids[index]
        if evidence.get("request_id") != expected_request:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Probe evidence request id does not match the preflighted output plan",
                {"expected": expected_request, "actual": evidence.get("request_id")},
            )
        validate_probe_evidence(evidence)
        payloads.append(
            (
                plan.paths[index],
                (json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
                    "utf-8"
                ),
            )
        )

    collisions = [str(path) for path, _ in payloads if path.exists() or path.is_symlink()]
    if collisions:
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Fusion probe evidence collision appeared after preflight",
            {"collisions": collisions},
        )

    created: list[Path] = []
    temporary: list[Path] = []
    try:
        for final, data in payloads:
            temp = plan.directory / f".{final.name}.{uuid.uuid4().hex}.tmp"
            temporary.append(temp)
            with temp.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temp, final)
            created.append(final)
            temp.unlink()
            temporary.remove(temp)
    except BaseException as exc:
        for path in temporary:
            path.unlink(missing_ok=True)
        for path in created:
            path.unlink(missing_ok=True)
        if isinstance(exc, DavinciError):
            raise
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Failed to persist Fusion probe evidence atomically",
            {"error": str(exc), "created_files_removed": [str(path) for path in created]},
        ) from exc

    return {
        **run_result,
        "evidence_persistence": {
            "directory": str(plan.directory),
            "files": [str(path) for path in created],
            "count": len(created),
            "overwrite": False,
            "atomic": True,
        },
    }


def validate_probe_evidence(evidence: dict[str, Any]) -> None:
    missing = sorted(_REQUIRED - set(evidence))
    extras = sorted(set(evidence) - _ALLOWED)
    if missing or extras:
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Fusion probe evidence violates the top-level schema contract",
            {"missing": missing, "additional_properties": extras},
        )
    request_id = evidence.get("request_id")
    status = evidence.get("status")
    promoted = evidence.get("capabilities_promoted")
    data_types = evidence.get("data_types", [])
    timeout = evidence.get("timeout_seconds")
    timestamp = evidence.get("timestamp_local")
    try:
        parsed_date = date.fromisoformat(timestamp) if isinstance(timestamp, str) else None
    except ValueError:
        parsed_date = None
    promoted_valid = isinstance(promoted, list) and all(
        isinstance(value, str) for value in promoted
    )
    data_types_valid = isinstance(data_types, list) and all(
        isinstance(value, str) for value in data_types
    )
    if (
        evidence.get("schema_version") != 1
        or parsed_date is None
        or not isinstance(evidence.get("operation"), str)
        or not evidence["operation"]
        or evidence.get("supervised") is not True
        or not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not math.isfinite(float(timeout))
        or float(timeout) <= 0
        or not isinstance(evidence.get("mutation_performed"), bool)
        or not isinstance(request_id, str)
        or not _REQUEST_ID.fullmatch(request_id)
        or status not in _STATUS
        or not promoted_valid
        or len(promoted) != len(set(promoted))
        or not data_types_valid
        or len(data_types) != len(set(data_types))
        or not isinstance(evidence.get("next_step"), str)
        or not evidence["next_step"]
        or evidence.get("resolve_version") is not None
        and not isinstance(evidence.get("resolve_version"), (str, list))
        or evidence.get("runtime_mode") is not None
        and not isinstance(evidence.get("runtime_mode"), str)
        or evidence.get("target") is not None
        and not isinstance(evidence.get("target"), dict)
        or any(
            evidence.get(field) is not None and not isinstance(evidence.get(field), dict)
            for field in ("write_result", "readback_result", "cleanup_result")
        )
    ):
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Fusion probe evidence violates the scalar schema contract",
        )
    error = evidence.get("error")
    if error is not None and (
        not isinstance(error, dict)
        or not {"code", "message"} <= set(error)
        or set(error) - {"code", "message", "details"}
        or not isinstance(error.get("code"), str)
        or not isinstance(error.get("message"), str)
    ):
        raise DavinciError(ErrorCode.OPERATION_FAILED, "Fusion probe evidence has invalid error data")
    if status == "probe_passed":
        pass_required = {
            "resolve_version",
            "runtime_mode",
            "target",
            "data_types",
            "write_result",
            "readback_result",
            "cleanup_result",
        }
        write = evidence.get("write_result")
        readback = evidence.get("readback_result")
        cleanup = evidence.get("cleanup_result")
        target = evidence.get("target")
        project_name = target.get("project_name") if isinstance(target, dict) else None
        timeline_name = target.get("timeline_name") if isinstance(target, dict) else None
        if (
            not pass_required <= set(evidence)
            or evidence.get("mutation_performed") is not True
            or not promoted
            or evidence.get("resolve_version") is None
            or not isinstance(evidence.get("runtime_mode"), str)
            or not isinstance(evidence.get("target"), dict)
            or not isinstance(write, dict)
            or write.get("source_write_performed") is not False
            or not isinstance(readback, dict)
            or readback.get("passed") is not True
            or not isinstance(cleanup, dict)
            or cleanup.get("verified") is not True
            or not isinstance(project_name, str)
            or not project_name.startswith("Freeland Fusion Probe")
            or not isinstance(timeline_name, str)
            or not timeline_name.startswith("Freeland Fusion Probe")
        ):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "probe_passed evidence does not satisfy the promotion schema gate",
            )


def validate_gate0_evidence(evidence: dict[str, Any]) -> None:
    """Validate one FPS-specific Gate 0 live evidence record.

    The record deliberately embeds normalized summaries of the real command
    results.  This prevents an unrelated capability probe or acceptance run
    from promoting the scalable-duration gate by capability name alone.
    """

    validate_probe_evidence(evidence)
    if evidence.get("operation") != GATE0_OPERATION:
        raise DavinciError(ErrorCode.OPERATION_FAILED, "Evidence is not a Gate 0 duration batch record")
    if evidence.get("status") != "probe_passed":
        if evidence.get("capabilities_promoted"):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Non-passing Gate 0 evidence cannot promote capabilities",
            )
        return

    issues: list[str] = []
    target = _object(evidence.get("target"), "target", issues)
    fps = _integer(target.get("fps"), "target.fps", issues)
    width = _positive_integer(target.get("width"), "target.width", issues)
    height = _positive_integer(target.get("height"), "target.height", issues)
    if fps not in GATE0_REQUIRED_FPS:
        issues.append("target.fps must be one of 24, 25, 30")
    if target.get("project_name") != f"Freeland Fusion Probe {fps}fps":
        issues.append("target.project_name must match the isolated FPS project")
    if target.get("timeline_name") != f"Freeland Fusion Probe Timeline {fps}fps":
        issues.append("target.timeline_name must match the isolated FPS timeline")
    if target.get("isolated") is not True:
        issues.append("target.isolated must be true")
    if evidence.get("capabilities_promoted") != [GATE0_PROMOTED_CAPABILITY]:
        issues.append(f"capabilities_promoted must equal [{GATE0_PROMOTED_CAPABILITY!r}]")

    write = _object(evidence.get("write_result"), "write_result", issues)
    carrier = _object(write.get("carrier"), "write_result.carrier", issues)
    generated = _object(carrier.get("generated"), "write_result.carrier.generated", issues)
    reused = _object(carrier.get("reused"), "write_result.carrier.reused", issues)
    _validate_gate0_carrier_run(generated, fps, width, height, created=True, issues=issues)
    _validate_gate0_carrier_run(reused, fps, width, height, created=False, issues=issues)
    if generated.get("path") != reused.get("path"):
        issues.append("generated and reused carrier paths must be identical")
    generated_size = (generated.get("measurements") or {}).get("file_size_bytes")
    reused_size = (reused.get("measurements") or {}).get("file_size_bytes")
    if generated_size != reused_size:
        issues.append("generated and reused carrier file sizes must be identical")

    readback = _object(evidence.get("readback_result"), "readback_result", issues)
    _validate_gate0_batch(
        readback.get("append_batch"),
        "readback_result.append_batch",
        [fps * seconds for seconds in range(1, 21)],
        expected_count=20,
        require_append_call=True,
        issues=issues,
    )
    provision = _validate_gate0_batch(
        readback.get("provision_batch"),
        "readback_result.provision_batch",
        [fps * seconds for seconds in (1, 8, 20, 300)],
        expected_count=4,
        require_append_call=True,
        issues=issues,
    )
    page = _object(provision.get("page_stability"), "provision_batch.page_stability", issues)
    if (
        page.get("verification") != "fusion-page-batch-range-stability"
        or page.get("target_count") != 4
        or page.get("transition_count") != 4
        or page.get("context_restored") is not True
        or page.get("passed") is not True
    ):
        issues.append("provision_batch.page_stability must pass all four UI transitions and restore context")
    comparisons = page.get("comparisons")
    if not isinstance(comparisons, list) or len(comparisons) != 4 or any(
        not isinstance(entry, dict) or entry.get("stable") is not True for entry in comparisons
    ):
        issues.append("provision_batch.page_stability requires four stable before/after comparisons")
    _validate_gate0_batch(
        readback.get("apply_batch"),
        "readback_result.apply_batch",
        [fps * 20, fps * 300],
        expected_count=2,
        require_append_call=False,
        issues=issues,
    )
    _validate_raster_consistency(readback.get("raster_consistency"), width, height, issues)

    cleanup = _object(evidence.get("cleanup_result"), "cleanup_result", issues)
    created_ids = cleanup.get("created_item_ids")
    deleted_ids = cleanup.get("deleted_item_ids")
    if cleanup.get("verified") is not True or cleanup.get("unknown_state") is not False:
        issues.append("cleanup_result must be verified with unknown_state=false")
    if (
        not _unique_strings(created_ids)
        or not _unique_strings(deleted_ids)
        or set(created_ids) != set(deleted_ids)
    ):
        issues.append("cleanup_result must delete exactly the unique item ids created by this Gate 0 run")
    if cleanup.get("remaining_item_ids") != [] or cleanup.get("unknown_item_ids_deleted") != []:
        issues.append("cleanup_result must leave no batch items and delete no unknown items")

    if issues:
        raise DavinciError(
            ErrorCode.OPERATION_FAILED,
            "Gate 0 evidence does not satisfy the scalable-duration contract",
            {"issues": issues},
        )


def _validate_gate0_carrier_run(
    run: dict[str, Any],
    fps: int,
    width: int,
    height: int,
    *,
    created: bool,
    issues: list[str],
) -> None:
    label = "generated" if created else "reused"
    carrier_frames = fps * 600
    source_frames = carrier_frames + 1
    expected = {
        "fps": fps,
        "width": width,
        "height": height,
        "target_width": width,
        "target_height": height,
        "carrier_seconds": 600,
        "carrier_frames": carrier_frames,
        "source_frames": source_frames,
        "encoded_frames": source_frames,
        "storage": "constant_frame_rate_qtrle",
        "cache_scope": "one-per-fps-and-resolution",
        "created": created,
        "reused": not created,
    }
    for field, value in expected.items():
        if run.get(field) != value:
            issues.append(f"carrier.{label}.{field} must equal {value!r}")
    if not isinstance(run.get("path"), str) or not run["path"]:
        issues.append(f"carrier.{label}.path must be non-empty")
    probe = _object(run.get("probe"), f"carrier.{label}.probe", issues)
    if (
        probe.get("codec_name") != "qtrle"
        or probe.get("pix_fmt") != "argb"
        or probe.get("width") != width
        or probe.get("height") != height
        or probe.get("nb_read_frames") != source_frames
        or not _fps_equal(probe.get("r_frame_rate"), fps)
    ):
        issues.append(f"carrier.{label}.probe must prove full-raster CFR QTRLE/ARGB with every frame present")
    measurements = _object(run.get("measurements"), f"carrier.{label}.measurements", issues)
    if not _positive_number(measurements.get("file_size_bytes")):
        issues.append(f"carrier.{label}.measurements.file_size_bytes must be positive")
    generation_seconds = measurements.get("generation_seconds")
    if created and not _positive_number(generation_seconds):
        issues.append("carrier.generated.measurements.generation_seconds must be a real positive measurement")
    if not created and generation_seconds is not None:
        issues.append("carrier.reused.measurements.generation_seconds must be null")
    if not _positive_number(measurements.get("verification_seconds")):
        issues.append(f"carrier.{label}.measurements.verification_seconds must be positive")
    decode = _object(measurements.get("decode"), f"carrier.{label}.measurements.decode", issues)
    checkpoints = decode.get("checkpoints")
    expected_frames = [0, carrier_frames // 2, carrier_frames]
    if (
        decode.get("method") != "ffmpeg-exact-seek-frame-sha256"
        or decode.get("passed") is not True
        or decode.get("checkpoint_count") != 3
        or not isinstance(checkpoints, list)
        or [entry.get("frame") for entry in checkpoints if isinstance(entry, dict)] != expected_frames
        or any(
            not isinstance(entry, dict)
            or entry.get("decoded") is not True
            or not isinstance(entry.get("sha256"), str)
            or re.fullmatch(r"[0-9a-fA-F]{64}", entry["sha256"]) is None
            for entry in checkpoints or []
        )
    ):
        issues.append(f"carrier.{label} must decode and hash exact first/middle/last frames")


def _validate_gate0_batch(
    value: Any,
    label: str,
    expected_durations: list[int],
    *,
    expected_count: int,
    require_append_call: bool,
    issues: list[str],
) -> dict[str, Any]:
    batch = _object(value, label, issues)
    count_fields = ("clip_count", "verified_count") if require_append_call else ("job_count", "applied_count")
    if (
        batch.get("verified") is not True
        or batch.get("unknown_state") is not False
        or batch.get("connected_sessions") != 1
        or batch.get("durations_frames") != expected_durations
        or any(batch.get(field) != expected_count for field in count_fields)
    ):
        issues.append(f"{label} must verify {expected_count} exact durations in one connected session")
    if require_append_call and batch.get("append_call_count") != 1:
        issues.append(f"{label}.append_call_count must equal 1")
    return batch


def _validate_raster_consistency(value: Any, width: int, height: int, issues: list[str]) -> None:
    raster = _object(value, "readback_result.raster_consistency", issues)
    expected = {"width": width, "height": height}
    if (
        raster.get("passed") is not True
        or raster.get("timeline") != expected
        or raster.get("carrier") != expected
        or raster.get("fusion_canvas") != expected
    ):
        issues.append("raster_consistency must match timeline, carrier, and Fusion canvas dimensions")
    node_count = raster.get("image_domain_node_count")
    if (
        not isinstance(node_count, int)
        or isinstance(node_count, bool)
        or node_count < 1
        or raster.get("verified_image_domain_node_count") != node_count
    ):
        issues.append("raster_consistency must re-export every image-domain node at the target resolution")


def _object(value: Any, label: str, issues: list[str]) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    issues.append(f"{label} must be an object")
    return {}


def _integer(value: Any, label: str, issues: list[str]) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    issues.append(f"{label} must be an integer")
    return -1


def _positive_integer(value: Any, label: str, issues: list[str]) -> int:
    parsed = _integer(value, label, issues)
    if parsed <= 0:
        issues.append(f"{label} must be positive")
    return parsed


def _positive_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    )


def _fps_equal(value: Any, expected: int) -> bool:
    try:
        return abs(float(Fraction(str(value))) - expected) <= 1e-6
    except (TypeError, ValueError, ZeroDivisionError):
        return False


def _unique_strings(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and item for item in value)
        and len(value) == len(set(value))
    )
