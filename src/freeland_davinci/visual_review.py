from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from freeland_davinci.resolve import DavinciError, ErrorCode


OCR_STATUSES = frozenset({"not_run", "skipped", "unsupported", "failed", "pass"})
OCR_RESULT_STATUSES = frozenset({"skipped", "failed", "pass"})


def normalize_ocr_expectations(
    expectations: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Normalize text expectations without selecting an OCR implementation."""

    return [_expectation(expectation, index) for index, expectation in enumerate(expectations)]


def build_optional_ocr_contract(
    images: Sequence[Mapping[str, Any]],
    *,
    expectations: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Describe optional OCR work without choosing or invoking an OCR backend."""

    normalized_images = [_image_identity(image, index) for index, image in enumerate(images)]
    normalized_expectations = normalize_ocr_expectations(expectations)
    request_basis = {
        "images": normalized_images,
        "expectations": normalized_expectations,
    }
    request_id = "ocr-" + hashlib.sha256(
        json.dumps(request_basis, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:20]
    return {
        "contract_version": 1,
        "request_id": request_id,
        "optional": True,
        "blocking": False,
        "status": "not_run",
        "images": normalized_images,
        "expectations": normalized_expectations,
        "executor_policy": {
            "agent_selects_method": True,
            "backend_restriction": None,
            "required_backend": None,
            "required_confidence": False,
            "required_regions": False,
        },
        "completion_impact": "none_when_not_run_or_unsuccessful",
    }


def normalize_optional_ocr_evidence(
    contract: Mapping[str, Any],
    evidence: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Validate one agent-produced OCR result while preserving opaque provenance."""

    if evidence is None:
        return dict(contract)
    if not isinstance(evidence, Mapping):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "OCR evidence must be an object")
    status = str(evidence.get("status") or "").strip()
    if status not in OCR_STATUSES - {"not_run"}:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "OCR evidence status must be skipped, unsupported, failed, or pass",
            {"status": status},
        )
    request_id = str(evidence.get("request_id") or "").strip()
    if request_id != contract.get("request_id"):
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "OCR evidence request_id does not match the visual review contract",
            {"expected": contract.get("request_id"), "actual": request_id},
        )
    results = evidence.get("results", [])
    if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "OCR evidence results must be an array")
    known_images = {
        (str(image["path"]), str(image["sha256"]))
        for image in contract.get("images", [])
    }
    normalized_results = []
    for index, raw in enumerate(results):
        if not isinstance(raw, Mapping):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"OCR evidence results[{index}] must be an object",
            )
        result_status = str(raw.get("status") or "").strip()
        if result_status not in OCR_RESULT_STATUSES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"OCR evidence results[{index}].status must be skipped, failed, or pass",
            )
        path = str(raw.get("path") or "").strip()
        sha256 = str(raw.get("sha256") or "").strip().lower()
        if (path, sha256) not in known_images:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "OCR evidence references an unknown or changed image",
                {"index": index, "path": path, "sha256": sha256},
            )
        text = raw.get("text")
        if text is not None and not isinstance(text, str):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"OCR evidence results[{index}].text must be a string or null",
            )
        normalized = {
            "path": path,
            "sha256": sha256,
            "status": result_status,
            "text": text,
        }
        for optional in ("matches", "regions", "languages", "elapsed_ms", "raw"):
            if optional in raw:
                normalized[optional] = raw[optional]
        normalized_results.append(normalized)
    return {
        **dict(contract),
        "status": status,
        "reason": evidence.get("reason"),
        "executor": evidence.get("executor"),
        "provenance": evidence.get("provenance"),
        "results": normalized_results,
    }


def build_visual_review_summary(
    quick_look: Mapping[str, Any],
    *,
    ocr_expectations: Sequence[Mapping[str, Any]] = (),
    ocr_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    frames = quick_look.get("frames", [])
    if not isinstance(frames, Sequence) or isinstance(frames, (str, bytes)):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Quick-look frames must be an array")
    pixel_passed = bool(quick_look.get("verified")) and bool(frames)
    contract = build_optional_ocr_contract(frames, expectations=ocr_expectations)
    ocr = normalize_optional_ocr_evidence(contract, ocr_evidence)
    return {
        "contract_version": 1,
        "pixel": {
            "required": True,
            "status": "pass" if pixel_passed else "failed",
            "frame_count": len(frames),
        },
        "ocr": ocr,
        "completion": {
            "status": "pass" if pixel_passed else "failed",
            "required_checks": ["pixel"],
            "optional_checks": ["ocr"],
            "ocr_affects_completion": False,
        },
    }


def _image_identity(image: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(image, Mapping):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"images[{index}] must be an object")
    file_info = image.get("file") if isinstance(image.get("file"), Mapping) else image
    path = str(image.get("path") or "").strip()
    sha256 = str(file_info.get("sha256") or "").strip().lower()
    if not path or len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "OCR image identity requires path and SHA256",
            {"index": index, "path": path, "sha256": sha256},
        )
    return {
        "path": path,
        "sha256": sha256,
        "clip_local_frame": image.get("clip_local_frame"),
        "width": file_info.get("width"),
        "height": file_info.get("height"),
    }


def _expectation(expectation: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(expectation, Mapping):
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"expectations[{index}] must be an object")
    identifier = str(expectation.get("id") or f"text-{index + 1}").strip()
    text = str(expectation.get("text") or "").strip()
    mode = str(expectation.get("mode") or "contains").strip()
    if not identifier or not text:
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "OCR expectation id and text are required")
    if mode not in {"contains", "exact"}:
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, "OCR expectation mode must be contains or exact")
    return {
        "id": identifier,
        "text": text,
        "mode": mode,
        "case_sensitive": bool(expectation.get("case_sensitive", False)),
        "required": bool(expectation.get("required", False)),
    }
