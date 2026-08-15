from __future__ import annotations

from dataclasses import dataclass
import ast
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable, Mapping, Sequence


_NUMBER_RE = re.compile(r"-?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_FORBIDDEN_KEYWORDS = {
    "break",
    "do",
    "else",
    "elseif",
    "end",
    "for",
    "function",
    "goto",
    "if",
    "local",
    "repeat",
    "return",
    "then",
    "until",
    "while",
}

# Resolve's public/runtime Tool ids and their serialized .comp constructors are
# not always identical. Keep the Motion Spec/CLI surface stable while emitting
# and reading the constructors Resolve 21 actually accepts.
_TOOL_REG_ID_TO_COMP_KIND = {
    "MediaOut": "Saver",
    "PolygonMask": "PolylineMask",
}
_COMP_KIND_TO_TOOL_REG_ID = {value: key for key, value in _TOOL_REG_ID_TO_COMP_KIND.items()}


class CompFormatError(ValueError):
    """The input is outside the deliberately small, non-executable .comp grammar."""


@dataclass(frozen=True)
class BezierHandle:
    """An absolute Spline Editor coordinate, not a segment-relative offset."""

    time: float
    value: float


FlagValue = bool | float | str


@dataclass(frozen=True)
class BezierKeyframe:
    frame: int | float
    value: float
    flags: tuple[tuple[str, FlagValue], ...] = ()
    lh: BezierHandle | None = None
    rh: BezierHandle | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.frame, bool)
            or not isinstance(self.frame, (int, float))
            or not math.isfinite(float(self.frame))
        ):
            raise CompFormatError("Bezier keyframe frame must be a finite number")
        _finite(self.value, "Bezier keyframe value")
        if self.lh is not None:
            _finite(self.lh.time, "Bezier LH time")
            _finite(self.lh.value, "Bezier LH value")
        if self.rh is not None:
            _finite(self.rh.time, "Bezier RH time")
            _finite(self.rh.value, "Bezier RH value")
        names: set[str] = set()
        for name, value in self.flags:
            if not _IDENT_RE.fullmatch(name):
                raise CompFormatError(f"Invalid Bezier flag name: {name!r}")
            if name in names:
                raise CompFormatError(f"Duplicate Bezier flag: {name}")
            names.add(name)
            _validate_scalar(value, f"Bezier flag {name}")


@dataclass(frozen=True)
class BezierSpline:
    name: str
    keyframes: tuple[BezierKeyframe, ...]


@dataclass(frozen=True)
class ToolPosition:
    tool_name: str
    x: float
    y: float

    def __post_init__(self) -> None:
        _require_exact_name(self.tool_name, "tool name")
        _finite(self.x, f"{self.tool_name} position x")
        _finite(self.y, f"{self.tool_name} position y")


@dataclass(frozen=True)
class ToolPositionChange:
    tool_name: str
    before: ToolPosition | None
    after: ToolPosition

    def __post_init__(self) -> None:
        _require_exact_name(self.tool_name, "tool name")
        if self.before is not None and not isinstance(self.before, ToolPosition):
            raise CompFormatError("ToolPositionChange before must be ToolPosition or None")
        if not isinstance(self.after, ToolPosition):
            raise CompFormatError("ToolPositionChange after must be ToolPosition")
        if self.before is not None and self.before.tool_name != self.tool_name:
            raise CompFormatError("ToolPositionChange before name does not match tool_name")
        if self.after.tool_name != self.tool_name:
            raise CompFormatError("ToolPositionChange after name does not match tool_name")


@dataclass(frozen=True)
class ToolPositionUpdate:
    text: str
    changes: tuple[ToolPositionChange, ...]


@dataclass(frozen=True)
class StaticInputChange:
    target: str
    before_exists: bool
    before_value: Any
    after_value: Any

    def __post_init__(self) -> None:
        _split_target(self.target)
        if not isinstance(self.before_exists, bool):
            raise CompFormatError("StaticInputChange before_exists must be Boolean")
        if self.before_exists:
            _validated_graph_value(self.before_value, f"{self.target} before value")
        elif self.before_value is not None:
            raise CompFormatError("Missing static Input must use before_value=None")
        _validated_graph_value(self.after_value, f"{self.target} after value")


@dataclass(frozen=True)
class StaticInputUpdate:
    text: str
    changes: tuple[StaticInputChange, ...]


@dataclass(frozen=True)
class GraphInput:
    input_id: str
    kind: str
    value: Any = None
    source_op: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        _require_exact_name(self.input_id, "input id")
        if self.kind == "value":
            if self.source_op is not None or self.source is not None:
                raise CompFormatError("Static graph Input cannot also declare a source")
            _validated_graph_value(self.value, f"Input {self.input_id} value")
        elif self.kind == "source":
            if self.value is not None:
                raise CompFormatError("Connected graph Input cannot also declare a static value")
            _require_exact_name(self.source_op or "", "source Tool/Modifier name")
            _require_exact_name(self.source or "", "source output id")
        else:
            raise CompFormatError("Graph Input kind must be value or source")


@dataclass(frozen=True)
class ExternalImageSource:
    path: str
    global_start: int
    global_end: int

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path or not Path(self.path).is_absolute():
            raise CompFormatError("External image source path must be absolute")
        if (
            isinstance(self.global_start, bool)
            or not isinstance(self.global_start, int)
            or isinstance(self.global_end, bool)
            or not isinstance(self.global_end, int)
            or self.global_end < self.global_start
        ):
            raise CompFormatError("External image source range must be increasing integer frames")


@dataclass(frozen=True)
class GraphTool:
    name: str
    reg_id: str
    inputs: tuple[GraphInput, ...]
    position: ToolPosition
    external_source: ExternalImageSource | None = None

    def __post_init__(self) -> None:
        _require_exact_name(self.name, "tool name")
        _require_exact_name(self.reg_id, "Tool reg_id")
        if self.position.tool_name != self.name:
            raise CompFormatError("Graph Tool position name must match Tool name")
        input_ids = [item.input_id for item in self.inputs]
        if len(input_ids) != len(set(input_ids)):
            raise CompFormatError(f"Duplicate graph Input on {self.name}")
        for item in self.inputs:
            if not isinstance(item, GraphInput):
                raise CompFormatError("Graph Tool inputs must contain GraphInput values")
            if isinstance(item.value, StaticPolyline) and not (
                self.reg_id == "PolygonMask" and item.input_id == "Polyline"
            ):
                raise CompFormatError(
                    "Static Polyline is only valid on PolygonMask.Polyline"
                )
        if self.external_source is not None:
            if self.reg_id != "Loader":
                raise CompFormatError("External image source is only valid on Loader")
            if not isinstance(self.external_source, ExternalImageSource):
                raise CompFormatError("Graph Tool external_source must be ExternalImageSource")


@dataclass(frozen=True)
class KeyStretcher:
    name: str
    curve_name: str
    stretch_start: int
    stretch_end: int

    def __post_init__(self) -> None:
        _require_exact_name(self.name, "KeyStretcher name")
        _require_exact_name(self.curve_name, "KeyStretcher curve name")
        if (
            isinstance(self.stretch_start, bool)
            or not isinstance(self.stretch_start, int)
            or isinstance(self.stretch_end, bool)
            or not isinstance(self.stretch_end, int)
            or self.stretch_end <= self.stretch_start
        ):
            raise CompFormatError("KeyStretcher range must be increasing integer frames")


@dataclass(frozen=True)
class PolylinePoint:
    x: float
    y: float
    lx: float | None = None
    ly: float | None = None
    rx: float | None = None
    ry: float | None = None
    linear: bool = True
    lock_y: bool = True

    def __post_init__(self) -> None:
        for field_name in ("x", "y", "lx", "ly", "rx", "ry"):
            value = getattr(self, field_name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise CompFormatError(f"PolylinePoint.{field_name} must be a finite Number")
        if (self.lx is None) != (self.ly is None) or (self.rx is None) != (self.ry is None):
            raise CompFormatError("PolylinePoint tangent coordinates must be paired")
        if not isinstance(self.linear, bool) or not isinstance(self.lock_y, bool):
            raise CompFormatError("PolylinePoint flags must be booleans")


@dataclass(frozen=True)
class StaticPolyline:
    """A restricted native Polyline value for ``PolygonMask.Polyline``."""

    points: tuple[PolylinePoint, ...]
    closed: bool = False

    def __post_init__(self) -> None:
        if len(self.points) < 2 or any(
            not isinstance(point, PolylinePoint) for point in self.points
        ):
            raise CompFormatError(
                "StaticPolyline requires at least two PolylinePoint values"
            )
        if not isinstance(self.closed, bool):
            raise CompFormatError("StaticPolyline.closed must be a boolean")
        if self.closed and len({(point.x, point.y) for point in self.points}) < 3:
            raise CompFormatError(
                "Closed StaticPolyline requires at least three distinct points"
            )


@dataclass(frozen=True)
class PathModifier:
    name: str
    curve_name: str
    points: tuple[PolylinePoint, ...]

    def __post_init__(self) -> None:
        _require_exact_name(self.name, "Path name")
        _require_exact_name(self.curve_name, "Path displacement curve name")
        if len(self.points) < 2 or any(not isinstance(point, PolylinePoint) for point in self.points):
            raise CompFormatError("Path requires at least two PolylinePoint values")


@dataclass(frozen=True)
class CompGraph:
    tools: tuple[GraphTool, ...]
    curves: tuple[BezierSpline, ...]
    stretchers: tuple[KeyStretcher, ...] = ()
    paths: tuple[PathModifier, ...] = ()


@dataclass(frozen=True)
class GraphReplacement:
    source_constructor_names: tuple[str, ...]
    expected_graph: CompGraph


@dataclass(frozen=True)
class StaticNumberBezierChange:
    target: str
    curve_name: str
    original_value: float


@dataclass(frozen=True)
class BezierSplineAttachment:
    target: str
    curve_name: str
    original_value: float
    text: str
    content_sha256: str


@dataclass(frozen=True)
class CompScan:
    content_sha256: str
    normalized_text: str
    normalized_sha256: str
    curves: tuple[BezierSpline, ...]


@dataclass(frozen=True)
class CompSnapshot:
    source_comp_name: str
    request_id: str
    snapshot_name: str
    text: str
    content_sha256: str
    normalized_sha256: str
    curve_names: tuple[str, ...]

    @classmethod
    def create(cls, source_comp_name: str, request_id: str, text: str) -> "CompSnapshot":
        scan = scan_comp_text(text)
        name = _artifact_name(source_comp_name, request_id, "snapshot", scan.content_sha256)
        return cls(
            source_comp_name=source_comp_name,
            request_id=request_id,
            snapshot_name=name,
            text=text,
            content_sha256=scan.content_sha256,
            normalized_sha256=scan.normalized_sha256,
            curve_names=tuple(curve.name for curve in scan.curves),
        )


@dataclass(frozen=True)
class CompCandidate:
    source_snapshot_name: str
    source_content_sha256: str
    request_id: str
    candidate_name: str
    text: str
    content_sha256: str
    normalized_sha256: str
    expected_curve_changes: tuple[str, ...]
    expected_structural_changes: tuple[StaticNumberBezierChange, ...] = ()
    expected_static_input_changes: tuple[StaticInputChange, ...] = ()
    expected_layout_changes: tuple[ToolPositionChange, ...] = ()
    expected_graph_replacement: GraphReplacement | None = None
    expected_comp_range: tuple[int, int] | None = None

    @classmethod
    def create(
        cls,
        snapshot: CompSnapshot,
        text: str,
        *,
        expected_curve_changes: Iterable[str],
        expected_structural_changes: Iterable[StaticNumberBezierChange] = (),
        expected_static_input_changes: Iterable[StaticInputChange] = (),
        expected_layout_changes: Iterable[ToolPositionChange] = (),
        expected_graph_replacement: GraphReplacement | None = None,
        expected_comp_range: tuple[int, int] | None = None,
    ) -> "CompCandidate":
        _assert_snapshot_integrity(snapshot)
        scan = scan_comp_text(text)
        changes = _exact_names(expected_curve_changes, "expected curve change")
        structural_changes = _validated_structural_changes(expected_structural_changes)
        static_input_changes = _validated_static_input_changes(expected_static_input_changes)
        layout_changes = tuple(expected_layout_changes)
        if any(not isinstance(change, ToolPositionChange) for change in layout_changes):
            raise CompFormatError("expected_layout_changes must contain ToolPositionChange")
        layout_names = [change.tool_name for change in layout_changes]
        if len(layout_names) != len(set(layout_names)):
            raise CompFormatError("expected_layout_changes contains duplicate Tool names")
        overlap = set(changes) & {change.curve_name for change in structural_changes}
        if overlap:
            raise CompFormatError(
                "A curve cannot be both an existing curve change and a structural addition: "
                + ", ".join(sorted(overlap))
            )
        if expected_graph_replacement is not None:
            if not isinstance(expected_graph_replacement, GraphReplacement):
                raise CompFormatError("expected_graph_replacement must be GraphReplacement or None")
            if changes or structural_changes or static_input_changes or layout_changes:
                raise CompFormatError(
                    "A full graph replacement cannot be mixed with patch input/curve/layout changes"
                )
            if not expected_graph_replacement.expected_graph.tools:
                raise CompFormatError("A full graph replacement must contain at least one Tool")
        if expected_comp_range is not None:
            if (
                not isinstance(expected_comp_range, tuple)
                or len(expected_comp_range) != 2
                or any(isinstance(value, bool) or not isinstance(value, int) for value in expected_comp_range)
                or expected_comp_range[1] < expected_comp_range[0]
            ):
                raise CompFormatError("expected_comp_range must be an inclusive integer (start, end) tuple")
            if read_comp_range(text) != expected_comp_range:
                raise CompFormatError("Candidate GlobalRange does not match expected_comp_range")
        name = _artifact_name(snapshot.source_comp_name, snapshot.request_id, "candidate", scan.content_sha256)
        return cls(
            source_snapshot_name=snapshot.snapshot_name,
            source_content_sha256=snapshot.content_sha256,
            request_id=snapshot.request_id,
            candidate_name=name,
            text=text,
            content_sha256=scan.content_sha256,
            normalized_sha256=scan.normalized_sha256,
            expected_curve_changes=changes,
            expected_structural_changes=structural_changes,
            expected_static_input_changes=static_input_changes,
            expected_layout_changes=layout_changes,
            expected_graph_replacement=expected_graph_replacement,
            expected_comp_range=expected_comp_range,
        )


@dataclass(frozen=True)
class CompVerification:
    snapshot_name: str
    candidate_name: str
    source_preservation: bool
    expected_change: bool
    normalized_roundtrip: bool
    layout_change: bool
    layout_roundtrip: bool
    passed: bool
    differences: tuple[str, ...]
    field_differences: tuple[dict[str, Any], ...] = ()
    normalizations: tuple[dict[str, Any], ...] = ()


_LEGACY_SEMANTIC_DEFAULTS: dict[str, dict[str, Any]] = {
    "Background": {
        "TopLeftRed": 0.0,
        "TopLeftGreen": 0.0,
        "TopLeftBlue": 0.0,
        "TopLeftAlpha": 1.0,
    },
    "TextPlus": {
        "Red1": 1.0,
        "Green1": 1.0,
        "Blue1": 1.0,
        "Alpha1": 1.0,
    },
    "EllipseMask": {
        "Center": (0.5, 0.5),
        "MotionBlur": 1.0,
        "CornerRadius": 0.0,
        "SoftEdge": 0.0,
    },
    "RectangleMask": {
        "Center": (0.5, 0.5),
        "MotionBlur": 1.0,
        "CornerRadius": 0.0,
        "SoftEdge": 0.0,
    },
    "Transform": {"Pivot": (0.5, 0.5), "MotionBlur": 1.0, "Quality": 8.0},
}


def load_resolve_default_profile(
    resolve_version: Any,
    *,
    registry_root: str | Path | None = None,
) -> dict[str, Any]:
    """Load exact-version Tool/Input defaults used by Shadow verification.

    Unknown or malformed versions intentionally return an empty profile.  A
    default omission can therefore never be approved by a nearby or guessed
    Resolve version.
    """

    if isinstance(resolve_version, str):
        version = resolve_version.strip()
    elif isinstance(resolve_version, (list, tuple)):
        fields = [str(value) for value in resolve_version[:4]]
        version = ".".join(fields) if fields and all(field.isdigit() for field in fields) else ""
    else:
        version = ""
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", version):
        return {
            "resolve_version": version or None,
            "registry_path": None,
            "tools": {},
            "input_normalizations": {},
        }

    root = (
        Path(registry_root).expanduser().resolve()
        if registry_root is not None
        else Path(__file__).resolve().parents[2] / "registry" / "fusion-motion" / "resolve-defaults"
    )
    profile_path = (root / f"{version}.json").resolve()
    if profile_path.parent != root.resolve() or not profile_path.is_file():
        return {
            "resolve_version": version,
            "registry_path": None,
            "tools": {},
            "input_normalizations": {},
        }
    try:
        payload = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CompFormatError(f"Resolve default profile is unreadable: {profile_path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("resolve_version") != version:
        raise CompFormatError(f"Resolve default profile version mismatch: {profile_path}")
    raw_tools = payload.get("tools")
    if not isinstance(raw_tools, dict):
        raise CompFormatError(f"Resolve default profile tools must be an object: {profile_path}")
    tools: dict[str, dict[str, Any]] = {}
    for reg_id, raw_inputs in raw_tools.items():
        if not isinstance(reg_id, str) or not reg_id or not isinstance(raw_inputs, dict):
            raise CompFormatError(f"Resolve default profile contains an invalid Tool entry: {profile_path}")
        tools[reg_id] = {
            input_id: _validated_graph_value(value, f"{reg_id}.{input_id} default")
            for input_id, value in raw_inputs.items()
            if isinstance(input_id, str) and input_id
        }
        if len(tools[reg_id]) != len(raw_inputs):
            raise CompFormatError(f"Resolve default profile contains an invalid Input id: {profile_path}")
    raw_normalizations = payload.get("input_normalizations", {})
    if not isinstance(raw_normalizations, dict):
        raise CompFormatError(
            f"Resolve default profile input_normalizations must be an object: {profile_path}"
        )
    input_normalizations: dict[str, dict[str, dict[str, Any]]] = {}
    for reg_id, raw_inputs in raw_normalizations.items():
        if not isinstance(reg_id, str) or not reg_id or not isinstance(raw_inputs, dict):
            raise CompFormatError(
                f"Resolve default profile contains an invalid normalization Tool entry: {profile_path}"
            )
        normalized_inputs: dict[str, dict[str, Any]] = {}
        for input_id, raw_rule in raw_inputs.items():
            if not isinstance(input_id, str) or not input_id or not isinstance(raw_rule, dict):
                raise CompFormatError(
                    f"Resolve default profile contains an invalid normalization Input entry: {profile_path}"
                )
            if set(raw_rule) != {"kind", "minimum", "maximum"} or raw_rule.get("kind") != "clamp":
                raise CompFormatError(
                    f"Resolve default profile normalization must be an exact clamp rule: "
                    f"{reg_id}.{input_id}: {profile_path}"
                )
            minimum = _validated_graph_value(
                raw_rule["minimum"],
                f"{reg_id}.{input_id} normalization minimum",
            )
            maximum = _validated_graph_value(
                raw_rule["maximum"],
                f"{reg_id}.{input_id} normalization maximum",
            )
            if (
                isinstance(minimum, bool)
                or not isinstance(minimum, (int, float))
                or isinstance(maximum, bool)
                or not isinstance(maximum, (int, float))
                or float(minimum) > float(maximum)
            ):
                raise CompFormatError(
                    f"Resolve default profile clamp bounds are invalid: "
                    f"{reg_id}.{input_id}: {profile_path}"
                )
            normalized_inputs[input_id] = {
                "kind": "clamp",
                "minimum": float(minimum),
                "maximum": float(maximum),
            }
        input_normalizations[reg_id] = normalized_inputs
    return {
        "resolve_version": version,
        "registry_path": str(profile_path),
        "tools": tools,
        "input_normalizations": input_normalizations,
    }


@dataclass(frozen=True)
class _Token:
    kind: str
    value: str
    start: int
    end: int


@dataclass(frozen=True)
class _KeyframeRecord:
    keyframe: BezierKeyframe
    unknown_fields: tuple[str, ...]


@dataclass(frozen=True)
class _CurveRecord:
    curve: BezierSpline
    keyframes_open: int
    keyframes_close: int
    records: Mapping[int, _KeyframeRecord]


@dataclass(frozen=True)
class _ToolPositionRecord:
    position: ToolPosition | None
    pos_open: int | None = None
    pos_close: int | None = None


@dataclass(frozen=True)
class _Constructor:
    name: str
    kind: str
    open_index: int
    close_index: int


@dataclass(frozen=True)
class _Document:
    text: str
    tokens: tuple[_Token, ...]
    matching: Mapping[int, int]
    constructors: Mapping[str, _Constructor]
    curves: Mapping[str, _CurveRecord]


def scan_comp_text(text: str) -> CompScan:
    """Validate and scan a .comp without evaluating any Lua code."""

    document = _parse_document(text)
    normalized = _normalize_tokens(document.tokens)
    return CompScan(
        content_sha256=_sha256(text),
        normalized_text=normalized,
        normalized_sha256=_sha256(normalized),
        curves=tuple(document.curves[name].curve for name in sorted(document.curves)),
    )


def normalize_comp_text(text: str) -> str:
    return scan_comp_text(text).normalized_text


def source_stable_sha256(text: str) -> str:
    """Hash source design bytes while excluding root playhead/UI state.

    Loading a Fusion Comp may move its composition playhead even when the
    graph, curves, ranges, and node layout are untouched. Rendering can also
    resize Fusion's root ``Frames`` panel tree or toggle its editor snapping
    preferences. Those root UI records are not Tool ``ViewInfo`` positions and
    do not describe the design graph. Whitespace and every other field remain
    byte-significant.
    """

    return _sha256(_source_stable_text(text))


def source_stable_normalized_text(text: str) -> str:
    """Normalize only version-proven import/re-export presentation changes."""

    prepared = _canonicalize_tools_order(
        _strip_resolve_editor_metadata(_source_stable_text(text))
    )
    return "|".join(_roundtrip_token_signatures(prepared))


def _canonicalize_bound_bezier_names(expected_text: str, actual_text: str) -> str:
    """Rename only structurally identical direct Tool/Input curve bindings.

    Resolve localizes or rewrites anonymous ``BezierSpline`` constructor names
    on re-export.  A name alone is not identity: the stable identity is the
    exact ordinary ``Tool.Input`` whose ``SourceOp`` points at that curve.

    This helper deliberately rewrites only the actual constructor key and its
    sole ``SourceOp`` reference.  It refuses shared, orphaned, ambiguous, or
    indirect modifiers.  The caller must still perform the full strict token
    comparison afterwards; this function does not approve curve payload or
    unknown-field changes.
    """

    try:
        expected = _parse_document(expected_text)
        actual = _parse_document(actual_text)
        expected_bindings = _direct_tool_bezier_bindings(expected)
        actual_bindings = _direct_tool_bezier_bindings(actual)
        expected_references = _source_op_string_tokens(expected)
        actual_references = _source_op_string_tokens(actual)

        actual_to_expected: dict[str, str] = {}
        expected_names: set[str] = set()
        for locator, expected_name in expected_bindings.items():
            actual_name = actual_bindings.get(locator)
            if actual_name is None or actual_name == expected_name:
                continue
            prior = actual_to_expected.get(actual_name)
            if prior is not None and prior != expected_name:
                return actual_text
            if expected_name in expected_names:
                return actual_text
            actual_to_expected[actual_name] = expected_name
            expected_names.add(expected_name)

        if not actual_to_expected:
            return actual_text

        for actual_name, expected_name in actual_to_expected.items():
            # A direct curve binding is canonical only when it is one-to-one
            # on both sides. This rejects shared and hidden secondary uses.
            if len(expected_references.get(expected_name, ())) != 1:
                return actual_text
            if len(actual_references.get(actual_name, ())) != 1:
                return actual_text

        edits: list[tuple[int, int, str]] = []
        for actual_name, expected_name in actual_to_expected.items():
            key_start, key_end = _constructor_key_span(actual, actual_name)
            edits.append((key_start, key_end, _render_field_name(expected_name)))
            source_token = actual_references[actual_name][0]
            edits.append(
                (
                    source_token.start,
                    source_token.end,
                    json.dumps(expected_name, ensure_ascii=False),
                )
            )

        canonical = actual_text
        for start, end, replacement in sorted(edits, reverse=True):
            canonical = canonical[:start] + replacement + canonical[end:]
        _parse_document(canonical)
        return canonical
    except CompFormatError:
        # Verification remains fail-closed through the unchanged actual text.
        return actual_text


def _direct_tool_bezier_bindings(document: _Document) -> dict[tuple[str, str], str]:
    """Return exact ordinary Tool/Input -> direct BezierSpline bindings."""

    bindings: dict[tuple[str, str], str] = {}
    for tool_name, constructor in document.constructors.items():
        if not _is_standard_tool_constructor(constructor):
            continue
        inputs_fields = _named_field_values(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        if not inputs_fields:
            continue
        if len(inputs_fields) != 1:
            raise CompFormatError(f"{tool_name} must contain at most one Inputs table")
        inputs_open, inputs_close = _direct_table(
            document,
            inputs_fields[0],
            f"{tool_name}.Inputs",
        )
        seen_inputs: set[str] = set()
        for start, end in _split_entries(document.tokens, inputs_open, inputs_close):
            input_id, raw_input = _parse_named_entry(document.tokens, start, end)
            if input_id in seen_inputs:
                raise CompFormatError(f"{tool_name} contains duplicate Input {input_id}")
            seen_inputs.add(input_id)
            input_open, input_close = _direct_constructor(
                document,
                raw_input,
                "Input",
                f"{tool_name}.{input_id}",
            )
            source_ops = _named_field_values(
                document,
                input_open,
                input_close,
                "SourceOp",
            )
            if not source_ops:
                continue
            sources = _named_field_values(
                document,
                input_open,
                input_close,
                "Source",
            )
            if len(source_ops) != 1 or len(sources) != 1:
                raise CompFormatError(
                    f"{tool_name}.{input_id} must contain one SourceOp and Source"
                )
            source_name = _single_string(source_ops[0], f"{tool_name}.{input_id}.SourceOp")
            source_kind = _single_string(sources[0], f"{tool_name}.{input_id}.Source")
            if source_kind == "Value" and source_name in document.curves:
                bindings[(tool_name, input_id)] = source_name
    return bindings


def _single_string(tokens: Sequence[_Token], label: str) -> str:
    if len(tokens) != 1 or tokens[0].kind != "STRING":
        raise CompFormatError(f"{label} must be one String")
    return _decode_string(tokens[0].value)


def _source_op_string_tokens(document: _Document) -> dict[str, tuple[_Token, ...]]:
    """Index every syntactic SourceOp string, including modifier internals."""

    references: dict[str, list[_Token]] = {}
    tokens = document.tokens
    for index, token in enumerate(tokens):
        value_index: int | None = None
        if (
            token.kind == "IDENT"
            and token.value == "SourceOp"
            and index + 2 < len(tokens)
            and tokens[index + 1].kind == "="
            and tokens[index + 2].kind == "STRING"
        ):
            value_index = index + 2
        elif (
            token.kind == "["
            and index + 4 < len(tokens)
            and tokens[index + 1].kind == "STRING"
            and _decode_string(tokens[index + 1].value) == "SourceOp"
            and tokens[index + 2].kind == "]"
            and tokens[index + 3].kind == "="
            and tokens[index + 4].kind == "STRING"
        ):
            value_index = index + 4
        if value_index is None:
            continue
        source_token = tokens[value_index]
        references.setdefault(_decode_string(source_token.value), []).append(source_token)
    return {name: tuple(items) for name, items in references.items()}


def _constructor_key_span(document: _Document, constructor_name: str) -> tuple[int, int]:
    tools_open, tools_close = _tools_table(document, _root_tools_values(document))
    matches: list[tuple[int, int]] = []
    for start, end in _split_entries(document.tokens, tools_open, tools_close):
        name, _ = _parse_named_entry(document.tokens, start, end)
        if name != constructor_name:
            continue
        if document.tokens[start].kind == "IDENT":
            equal_index = start + 1
        else:
            equal_index = start + 3
        matches.append(
            (document.tokens[start].start, document.tokens[equal_index].start)
        )
    if len(matches) != 1:
        raise CompFormatError(
            f"Expected exactly one constructor key for {constructor_name}, found {len(matches)}"
        )
    return matches[0]


def source_stable_token_differences(
    expected_text: str,
    actual_text: str,
    *,
    limit: int = 12,
) -> tuple[dict[str, Any], ...]:
    """Report bounded exact token edits after masking proven root UI state."""

    expected = _roundtrip_token_signatures(
        _canonicalize_tools_order(
            _strip_resolve_editor_metadata(_source_stable_text(expected_text))
        )
    )
    actual = _roundtrip_token_signatures(
        _canonicalize_tools_order(
            _strip_resolve_editor_metadata(_source_stable_text(actual_text))
        )
    )
    differences: list[dict[str, Any]] = []
    for operation, expected_start, expected_end, actual_start, actual_end in SequenceMatcher(
        None,
        expected,
        actual,
        autojunk=False,
    ).get_opcodes():
        if operation == "equal":
            continue
        differences.append(
            {
                "category": "serialization",
                "locator": f"tokens[{expected_start}:{expected_end}]",
                "kind": operation,
                "expected": list(expected[expected_start:expected_end]),
                "actual": list(actual[actual_start:actual_end]),
                "actual_locator": f"tokens[{actual_start}:{actual_end}]",
            }
        )
        if len(differences) >= limit:
            break
    return tuple(differences)


def _source_stable_text(text: str) -> str:
    document = _parse_document(text)
    root_open, root_close = _root_table(document.tokens, document.matching)
    values = _named_field_values(document, root_open, root_close, "CurrentTime")
    masked = text
    if values:
        if len(values) != 1 or len(values[0]) != 1 or values[0][0].kind != "NUMBER":
            raise CompFormatError("Root CurrentTime must be one Number when present")
        token = values[0][0]
        masked = masked[: token.start] + "0" + masked[token.end :]

    document = _parse_document(masked)
    root_open, root_close = _root_table(document.tokens, document.matching)
    volatile_fields = {"Frames", "Views", "SpellCheck", "CurrentID", "CtrlWZoom"}
    retained: list[str] = []
    seen_volatile: set[str] = set()
    for start, end in _split_entries(document.tokens, root_open, root_close):
        name, _ = _parse_named_entry(document.tokens, start, end)
        if name in volatile_fields:
            if name in seen_volatile:
                raise CompFormatError(f"Root {name} must appear at most once")
            seen_volatile.add(name)
            continue
        retained.append(
            document.text[
                document.tokens[start].start : document.tokens[end - 1].end
            ]
        )
    open_token = document.tokens[root_open]
    close_token = document.tokens[root_close]
    stable = (
        document.text[: open_token.end]
        + ",\n".join(retained)
        + document.text[close_token.start :]
    )
    return _strip_comp_prefs_editor_fields(stable)


def _strip_comp_prefs_editor_fields(text: str) -> str:
    """Strip only ``Prefs.Comp.Views`` and ``Prefs.Comp.SpellCheck`` UI state."""

    document = _parse_document(text)
    root_open, root_close = _root_table(document.tokens, document.matching)
    prefs_values = _named_field_values(document, root_open, root_close, "Prefs")
    if not prefs_values:
        return text
    if len(prefs_values) != 1:
        raise CompFormatError("Root Prefs must appear at most once")
    prefs_open, prefs_close = _direct_table(document, prefs_values[0], "Prefs")
    comp_values = _named_field_values(document, prefs_open, prefs_close, "Comp")
    if not comp_values:
        return text
    if len(comp_values) != 1:
        raise CompFormatError("Prefs.Comp must appear at most once")
    comp_open, comp_close = _direct_table(document, comp_values[0], "Prefs.Comp")
    ignored = {"Views", "SpellCheck"}
    retained: list[str] = []
    seen: set[str] = set()
    changed = False
    for start, end in _split_entries(document.tokens, comp_open, comp_close):
        name, _ = _parse_named_entry(document.tokens, start, end)
        if name in ignored:
            if name in seen:
                raise CompFormatError(f"Prefs.Comp.{name} must appear at most once")
            seen.add(name)
            changed = True
            continue
        retained.append(
            document.text[
                document.tokens[start].start : document.tokens[end - 1].end
            ]
        )
    if not changed:
        return text
    open_token = document.tokens[comp_open]
    close_token = document.tokens[comp_close]
    return (
        document.text[: open_token.end]
        + ",\n".join(retained)
        + document.text[close_token.start :]
    )


def _canonicalize_tools_order(text: str) -> str:
    """Sort only direct ``Tools`` entries while retaining every entry token."""

    document = _parse_document(text)
    tools_value = _root_tools_values(document)
    tools_open, tools_close = _tools_table(document, tools_value)
    entries: list[tuple[str, str]] = []
    for start, end in _split_entries(document.tokens, tools_open, tools_close):
        name, _ = _parse_named_entry(document.tokens, start, end)
        fragment = document.text[
            document.tokens[start].start : document.tokens[end - 1].end
        ]
        entries.append((name, fragment))
    names = [name for name, _ in entries]
    if len(names) != len(set(names)):
        raise CompFormatError("Tools table contains duplicate constructor names")
    rendered = ",\n".join(fragment for _, fragment in sorted(entries))
    open_token = document.tokens[tools_open]
    close_token = document.tokens[tools_close]
    return document.text[: open_token.end] + rendered + document.text[close_token.start :]


def _strip_resolve_editor_metadata(text: str) -> str:
    """Remove only whitelisted non-rendering editor fields regenerated by Resolve."""

    document = _parse_document(text)
    edits: list[tuple[int, int, str]] = []
    for constructor in document.constructors.values():
        if not _is_standard_tool_constructor(constructor):
            ignored = {"SplineColor", "NameSet", "CtrlWZoom"}
        elif constructor.kind == "TextPlus":
            ignored = {"Views", "SpellCheck"}
        else:
            continue
        retained: list[str] = []
        changed = False
        for start, end in _split_entries(
            document.tokens,
            constructor.open_index,
            constructor.close_index,
        ):
            name, _ = _parse_named_entry(document.tokens, start, end)
            if name in ignored:
                changed = True
                continue
            retained.append(
                document.text[
                    document.tokens[start].start : document.tokens[end - 1].end
                ]
            )
        if changed:
            open_token = document.tokens[constructor.open_index]
            close_token = document.tokens[constructor.close_index]
            edits.append(
                (
                    open_token.end,
                    close_token.start,
                    ",\n".join(retained),
                )
            )
    result = text
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def read_bezier_splines(text: str) -> tuple[BezierSpline, ...]:
    return scan_comp_text(text).curves


def read_comp_range(text: str) -> tuple[int, int]:
    """Read the exact root-level GlobalRange as inclusive integer frames.

    GlobalRange is mandatory. This intentionally does not fall back to
    RenderRange, so callers cannot silently compile against a different range.
    """

    document = _parse_document(text)
    root_open, root_close = _root_table(document.tokens, document.matching)
    raw_range = _unique_named_field(document, root_open, root_close, "GlobalRange")
    range_open, range_close = _direct_table(document, raw_range, "GlobalRange")
    entries = _split_entries(document.tokens, range_open, range_close)
    if len(entries) != 2:
        raise CompFormatError("GlobalRange must contain exactly start and end")
    frames: list[int] = []
    for index, (start, end) in enumerate(entries):
        if end - start != 1 or document.tokens[start].kind != "NUMBER":
            label = "start" if index == 0 else "end"
            raise CompFormatError(f"GlobalRange {label} must be one finite integer")
        value = _number(document.tokens[start])
        if not value.is_integer():
            label = "start" if index == 0 else "end"
            raise CompFormatError(f"GlobalRange {label} must be one finite integer")
        frames.append(int(value))
    if frames[1] < frames[0]:
        raise CompFormatError("GlobalRange end must be greater than or equal to start")
    return frames[0], frames[1]


def set_comp_range(text: str, start_frame: int, end_frame: int) -> str:
    """Set root GlobalRange and RenderRange to one exact inclusive range.

    This changes only the two documented composition-range fields.  It does
    not trim or extend the Edit/Cut timeline item, and callers must verify the
    timeline-item duration independently before using the result.
    """

    if (
        isinstance(start_frame, bool)
        or not isinstance(start_frame, int)
        or isinstance(end_frame, bool)
        or not isinstance(end_frame, int)
        or end_frame < start_frame
    ):
        raise CompFormatError("Comp range must be inclusive integer start/end frames")
    document = _parse_document(text)
    root_open, root_close = _root_table(document.tokens, document.matching)
    edits: list[tuple[int, int, str]] = []
    for field in ("GlobalRange", "RenderRange"):
        raw_range = _unique_named_field(document, root_open, root_close, field)
        _direct_table(document, raw_range, field)
        edits.append(
            (
                raw_range[0].start,
                raw_range[-1].end,
                f"{{ {start_frame}, {end_frame} }}",
            )
        )
    updated = text
    for edit_start, edit_end, replacement in sorted(edits, reverse=True):
        updated = updated[:edit_start] + replacement + updated[edit_end:]
    if read_comp_range(updated) != (start_frame, end_frame):
        raise CompFormatError("Generated Comp range failed exact parser readback")
    return updated


def is_provisioned_loader_skeleton(text: str) -> bool:
    """Return whether text is the exact fresh Loader-to-Saver provision shape."""

    return _is_provisioned_loader_skeleton(_parse_document(text))


def read_tool_positions(
    text: str,
    tool_names: Iterable[str] | None = None,
) -> tuple[ToolPosition, ...]:
    """Read FlowView positions from exact top-level ordinary Tools.

    Tools without ``ViewInfo`` are omitted. Explicitly requested missing Tools,
    BezierSpline/Modifier constructors, and malformed layout records are
    rejected instead of being guessed or partially returned.
    """

    document = _parse_document(text)
    if tool_names is None:
        names = tuple(
            name
            for name, constructor in document.constructors.items()
            if _is_standard_tool_constructor(constructor)
        )
    else:
        if isinstance(tool_names, (str, bytes)):
            raise CompFormatError("tool_names must be an iterable of exact Tool names")
        names = _exact_names(tool_names, "tool name")
        for name in names:
            _standard_tool_constructor(document, name)

    result: list[ToolPosition] = []
    for name in names:
        record = _read_tool_position_record(document, name)
        if record.position is not None:
            result.append(record.position)
    return tuple(result)


def read_comp_graph(text: str) -> CompGraph:
    """Read the exact ordinary Tool graph emitted by the restricted serializer.

    This reader deliberately accepts only static JSON-like Input values, the
    restricted native ``PolygonMask.Polyline`` value, Resolve 21's exact
    ``Merge.ApplyMode = Text { Value = ... }`` wrapper, the exact
    ``Blur/Glow.Filter = FuID { "..." }`` readback shape, and SourceOp/Source
    connections. FuID on every other Tool/Input remains outside the create-v1
    graph contract and fails closed instead of being guessed or executed.
    """

    document = _parse_document(text)
    _, global_end = read_comp_range(text)
    tools: list[GraphTool] = []
    for name, constructor in document.constructors.items():
        if not _is_standard_tool_constructor(constructor):
            continue
        external_source = (
            _read_loader_external_source(document, name, constructor)
            if constructor.kind == "Loader"
            else None
        )
        inputs_value = _unique_named_field(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(
            document,
            inputs_value,
            f"{name}.Inputs",
        )
        inputs: list[GraphInput] = []
        for start, end in _split_entries(document.tokens, inputs_open, inputs_close):
            input_id, raw_input = _parse_named_entry(document.tokens, start, end)
            input_open, input_close = _direct_constructor(
                document,
                raw_input,
                "Input",
                f"{name}.{input_id}",
            )
            fields = {
                field_name: field_value
                for field_name, field_value in (
                    _parse_named_entry(document.tokens, field_start, field_end)
                    for field_start, field_end in _split_entries(
                        document.tokens,
                        input_open,
                        input_close,
                    )
                )
            }
            if len(fields) != len(
                _split_entries(document.tokens, input_open, input_close)
            ):
                raise CompFormatError(f"{name}.{input_id} contains duplicate fields")
            if (
                external_source is not None
                and constructor.kind == "Loader"
                and _is_resolve_loader_metadata_input(
                    document,
                    input_id,
                    fields,
                    f"{name}.{input_id}",
                )
            ):
                continue
            if _is_resolve_disabled_polygon_aux_input(
                document,
                constructor.kind,
                input_id,
                fields,
                f"{name}.{input_id}",
            ):
                continue
            if set(fields) == {"Value"}:
                if (
                    _COMP_KIND_TO_TOOL_REG_ID.get(constructor.kind, constructor.kind)
                    == "PolygonMask"
                    and input_id == "Polyline"
                    and fields["Value"]
                    and fields["Value"][0].kind == "IDENT"
                    and fields["Value"][0].value == "Polyline"
                ):
                    value = _read_restricted_polyline(
                        document,
                        raw_input,
                        name,
                        input_id="Polyline",
                    )
                elif constructor.kind == "Merge" and input_id == "ApplyMode":
                    value = _parse_merge_apply_mode_value(
                        document,
                        fields["Value"],
                        f"{name}.{input_id}.Value",
                    )
                elif (
                    _COMP_KIND_TO_TOOL_REG_ID.get(constructor.kind, constructor.kind)
                    in {"Blur", "Glow"}
                    and input_id == "Filter"
                    and fields["Value"]
                    and fields["Value"][0].kind == "IDENT"
                    and fields["Value"][0].value == "FuID"
                ):
                    value = _parse_filter_fuid_value(
                        document,
                        fields["Value"],
                        f"{name}.{input_id}.Value",
                    )
                else:
                    value = _parse_graph_value(
                        document,
                        fields["Value"],
                        f"{name}.{input_id}.Value",
                    )
                inputs.append(GraphInput(input_id, "value", value=value))
            elif set(fields) == {"SourceOp", "Source"}:
                source_op = _parse_graph_string(fields["SourceOp"], f"{name}.{input_id}.SourceOp")
                source = _parse_graph_string(fields["Source"], f"{name}.{input_id}.Source")
                inputs.append(
                    GraphInput(
                        input_id,
                        "source",
                        source_op=source_op,
                        source=source,
                    )
                )
            else:
                raise CompFormatError(
                    f"{name}.{input_id} must contain exactly Value or SourceOp/Source"
                )
        if constructor.kind == "Saver":
            index_inputs = [item for item in inputs if item.input_id == "Index"]
            if (
                len(index_inputs) != 1
                or index_inputs[0].kind != "value"
                or index_inputs[0].value != "0"
            ):
                raise CompFormatError(f"{name} Saver requires implicit Index = \"0\"")
            inputs = [item for item in inputs if item.input_id != "Index"]
        inputs = [
            item
            for item in inputs
            if not (
                item.input_id == "GlobalOut"
                and item.kind == "value"
                and isinstance(item.value, float)
                and item.value == float(global_end)
            )
        ]
        if external_source is not None:
            implicit_loader_inputs = {
                "GlobalIn": float(external_source.global_start),
                "GlobalOut": float(external_source.global_end),
                "ClipTimeStart": 0.0,
                "ClipTimeEnd": 0.0,
                "HoldFirstFrame": float(external_source.global_end - external_source.global_start),
                "HoldLastFrame": float(external_source.global_end - external_source.global_start),
                "Loop": 1.0,
                "MissingFrames": 1.0,
            }
            inputs = [
                item
                for item in inputs
                if not (
                    item.kind == "value"
                    and item.input_id in implicit_loader_inputs
                    and item.value == implicit_loader_inputs[item.input_id]
                )
            ]
        if constructor.kind in {"EllipseMask", "RectangleMask"}:
            # Resolve 21 materializes these image-domain defaults when an
            # EllipseMask is imported, even though they were absent from the
            # candidate and do not describe the mask geometry.  Hide only the
            # exact observed defaults; any changed value remains visible and
            # therefore fails semantic verification.
            implicit_mask_inputs = {
                "MaskWidth": 320.0,
                "MaskHeight": 240.0,
                "PixelAspect": (1.0, 1.0),
            }
            inputs = [
                item
                for item in inputs
                if not (
                    item.kind == "value"
                    and item.input_id in implicit_mask_inputs
                    and item.value == implicit_mask_inputs[item.input_id]
                )
            ]
        if constructor.kind == "PolylineMask":
            # Resolve 21.0.0.48 materializes this neutral image-domain value
            # on imported PolygonMask tools.  Keep the normalization exact:
            # any other PixelAspect remains part of the graph and fails the
            # semantic round-trip check.
            inputs = [
                item
                for item in inputs
                if not (
                    item.kind == "value"
                    and item.input_id == "PixelAspect"
                    and item.value == (1.0, 1.0)
                )
            ]
        if constructor.kind == "TextPlus":
            # Resolve 21 materializes these TextPlus alignment defaults on
            # import/re-export. Hide only the exact observed neutral value 3;
            # all other TextPlus inputs and non-default values remain strict.
            implicit_text_inputs = {
                "HorizontalJustificationNew": 3.0,
                "VerticalJustificationNew": 3.0,
            }
            inputs = [
                item
                for item in inputs
                if not (
                    item.kind == "value"
                    and item.input_id in implicit_text_inputs
                    and item.value == implicit_text_inputs[item.input_id]
                )
            ]
        position_record = _read_tool_position_record(document, name)
        if position_record.position is None:
            raise CompFormatError(f"Generated graph Tool is missing ViewInfo.Pos: {name}")
        tools.append(
            GraphTool(
                name=name,
                reg_id=_COMP_KIND_TO_TOOL_REG_ID.get(constructor.kind, constructor.kind),
                inputs=tuple(inputs),
                position=position_record.position,
                external_source=external_source,
            )
        )
    curves = tuple(record.curve for record in document.curves.values())
    curve_names = {curve.name for curve in curves}
    stretchers: list[KeyStretcher] = []
    for name, constructor in document.constructors.items():
        if constructor.kind != "KeyStretcherMod":
            continue
        inputs_value = _unique_named_field(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(document, inputs_value, f"{name}.Inputs")
        input_entries = [
            _parse_named_entry(document.tokens, start, end)
            for start, end in _split_entries(document.tokens, inputs_open, inputs_close)
        ]
        records = {
            input_id: _read_restricted_graph_input(document, input_id, raw, name)
            for input_id, raw in input_entries
        }
        if len(records) != len(input_entries):
            raise CompFormatError(f"KeyStretcher {name} contains duplicate Inputs")
        if set(records) != {"Keyframes", "StretchStart", "StretchEnd"}:
            raise CompFormatError(
                f"{name}.Inputs must contain exactly Keyframes, StretchStart, and StretchEnd"
            )
        keyframes_input = records["Keyframes"]
        start_input = records["StretchStart"]
        end_input = records["StretchEnd"]
        if (
            keyframes_input.kind != "source"
            or keyframes_input.source != "Value"
            or keyframes_input.source_op not in curve_names
        ):
            raise CompFormatError(f"{name}.Keyframes must reference one readable BezierSpline")
        if (
            start_input.kind != "value"
            or end_input.kind != "value"
            or not isinstance(start_input.value, float)
            or not isinstance(end_input.value, float)
            or not start_input.value.is_integer()
            or not end_input.value.is_integer()
        ):
            raise CompFormatError(f"{name} stretch range must use integer Number Inputs")
        references = [
            (tool.name, graph_input.input_id)
            for tool in tools
            for graph_input in tool.inputs
            if graph_input.kind == "source"
            and graph_input.source_op == name
            and graph_input.source == "Result"
        ]
        if len(references) != 1:
            raise CompFormatError(f"{name} must drive exactly one Tool Input through Result")
        stretchers.append(
            KeyStretcher(
                name,
                keyframes_input.source_op,
                int(start_input.value),
                int(end_input.value),
            )
        )
    paths: list[PathModifier] = []
    for name, constructor in document.constructors.items():
        if constructor.kind != "Path":
            continue
        inputs_value = _unique_named_field(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(document, inputs_value, f"{name}.Inputs")
        path_entries = [
            _parse_named_entry(document.tokens, start, end)
            for start, end in _split_entries(document.tokens, inputs_open, inputs_close)
        ]
        path_inputs = {input_id: raw for input_id, raw in path_entries}
        if len(path_inputs) != len(path_entries):
            raise CompFormatError(f"Path {name} contains duplicate Inputs")
        if set(path_inputs) != {"Displacement", "PolyLine"}:
            raise CompFormatError(f"{name}.Inputs must contain exactly Displacement and PolyLine")
        displacement = _read_restricted_graph_input(
            document,
            "Displacement",
            path_inputs["Displacement"],
            name,
        )
        if (
            displacement.kind != "source"
            or displacement.source != "Value"
            or displacement.source_op not in curve_names
        ):
            raise CompFormatError(f"{name}.Displacement must reference one readable BezierSpline")
        polyline = _read_restricted_polyline(document, path_inputs["PolyLine"], name)
        if polyline.closed:
            raise CompFormatError(f"{name}.PolyLine closed Path geometry is unsupported")
        points = polyline.points
        references = [
            (tool.name, graph_input.input_id)
            for tool in tools
            for graph_input in tool.inputs
            if graph_input.kind == "source"
            and graph_input.source_op == name
            and graph_input.source == "Position"
        ]
        if len(references) != 1:
            raise CompFormatError(f"{name} must drive exactly one Tool Input through Position")
        paths.append(PathModifier(name, displacement.source_op, points))
    return CompGraph(tuple(tools), curves, tuple(stretchers), tuple(paths))


def _read_loader_external_source(
    document: _Document,
    tool_name: str,
    constructor: _Constructor,
) -> ExternalImageSource | None:
    clips_values = _named_field_values(
        document,
        constructor.open_index,
        constructor.close_index,
        "Clips",
    )
    if not clips_values:
        return None
    if len(clips_values) != 1:
        raise CompFormatError(f"{tool_name} must contain at most one Clips table")
    clips_open, clips_close = _direct_table(document, clips_values[0], f"{tool_name}.Clips")
    entries = _split_entries(document.tokens, clips_open, clips_close)
    if len(entries) != 1:
        raise CompFormatError(f"{tool_name}.Clips must contain exactly one still Clip")
    start, end = entries[0]
    clip_open, clip_close = _direct_constructor(
        document,
        document.tokens[start:end],
        "Clip",
        f"{tool_name}.Clips[0]",
    )
    field_entries = [
        _parse_named_entry(document.tokens, field_start, field_end)
        for field_start, field_end in _split_entries(document.tokens, clip_open, clip_close)
    ]
    fields = {name: value for name, value in field_entries}
    if len(fields) != len(field_entries):
        raise CompFormatError(f"{tool_name}.Clips[0] contains duplicate fields")
    for required in ("Filename", "GlobalEnd"):
        if required not in fields:
            raise CompFormatError(f"{tool_name}.Clips[0] is missing {required}")
    filename_value = fields["Filename"]
    if len(filename_value) != 1 or filename_value[0].kind != "STRING":
        raise CompFormatError(f"{tool_name}.Clips[0].Filename must be one String")
    filename = _decode_string(filename_value[0].value)
    # Resolve 21 omits GlobalStart when the still begins at the composition's
    # zero frame.  Treat only that omitted zero as an implicit default;
    # GlobalEnd remains required so a truncated/malformed still range still
    # fails closed during candidate verification.
    global_start = (
        _parse_graph_value(
            document,
            fields["GlobalStart"],
            f"{tool_name}.Clips[0].GlobalStart",
        )
        if "GlobalStart" in fields
        else 0.0
    )
    global_end = _parse_graph_value(
        document,
        fields["GlobalEnd"],
        f"{tool_name}.Clips[0].GlobalEnd",
    )
    if (
        not isinstance(global_start, float)
        or not global_start.is_integer()
        or not isinstance(global_end, float)
        or not global_end.is_integer()
    ):
        raise CompFormatError(f"{tool_name}.Clips[0] range must use integer numbers")
    return ExternalImageSource(filename, int(global_start), int(global_end))


def _apply_registered_input_normalization(
    reg_id: str,
    input_id: str,
    value: Any,
    input_normalizations: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> Any:
    tool_rules = input_normalizations.get(reg_id)
    if not isinstance(tool_rules, Mapping):
        return value
    rule = tool_rules.get(input_id)
    if not isinstance(rule, Mapping) or rule.get("kind") != "clamp":
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    minimum = rule.get("minimum")
    maximum = rule.get("maximum")
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, (int, float))
        or isinstance(maximum, bool)
        or not isinstance(maximum, (int, float))
    ):
        return value
    return min(max(float(value), float(minimum)), float(maximum))


def comp_graphs_semantically_equal(
    left: CompGraph,
    right: CompGraph,
    *,
    default_inputs: Mapping[str, Mapping[str, Any]] | None = None,
    input_normalizations: Mapping[
        str, Mapping[str, Mapping[str, Any]]
    ] | None = None,
) -> bool:
    """Compare expected/actual graph identity while ignoring table order.

    ``input_normalizations`` is directional: a registered Resolve readback
    rule is applied only to ``left`` (the requested graph).  The actual graph
    must contain the resulting canonical value; an arbitrary out-of-range
    actual value is never normalized into acceptance.
    """

    semantic_defaults = (
        _LEGACY_SEMANTIC_DEFAULTS if default_inputs is None else default_inputs
    )
    semantic_input_normalizations = input_normalizations or {}

    def semantic_number(value: float) -> float:
        # Resolve may shorten an IEEE-754 representation on re-export (for
        # example 52.894999999999996 -> 52.895).  Twelve decimal places are
        # well below Fusion's practical frame/value precision while retaining
        # deterministic rejection of meaningful handle changes.
        return round(float(value), 12)

    def semantic_position_number(value: float) -> float:
        # FlowView positions are serialized at a lower practical precision
        # than animation/input values (for example 2001.999999999999 -> 2002).
        # Keep this normalization scoped to layout so curve verification stays
        # at the stricter twelve-decimal gate.
        return round(float(value), 9)

    def semantic_scalar(value: FlagValue) -> FlagValue:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return semantic_number(value)
        return value

    def semantic_value(value: Any) -> Any:
        """Normalize harmless numeric reformatting in ordinary Tool inputs."""

        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return semantic_number(value)
        if isinstance(value, StaticPolyline):
            return ("StaticPolyline", value.closed, points_signature(value.points))
        if isinstance(value, (tuple, list)):
            return tuple(semantic_value(item) for item in value)
        if isinstance(value, Mapping):
            return tuple(
                (name, semantic_value(item))
                for name, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            )
        return value

    def handle_signature(handle: BezierHandle | None) -> tuple[float, float] | None:
        if handle is None:
            return None
        return semantic_number(handle.time), semantic_number(handle.value)

    def keyframe_signature(
        keyframe: BezierKeyframe,
        *,
        ignore_implicit_path_locked_y: bool = False,
    ) -> tuple[Any, ...]:
        flags = tuple((name, semantic_scalar(value)) for name, value in keyframe.flags)
        if ignore_implicit_path_locked_y:
            flags = tuple((name, value) for name, value in flags if not (name == "LockedY" and value is True))
        return (
            keyframe.frame,
            semantic_number(keyframe.value),
            flags,
            handle_signature(keyframe.lh),
            handle_signature(keyframe.rh),
        )

    def curve_signature(
        curve: BezierSpline,
        *,
        ignore_implicit_path_locked_y: bool = False,
        ignore_implicit_path_fractional_keys: bool = False,
    ) -> tuple[tuple[Any, ...], ...]:
        keys = tuple(
            keyframe
            for keyframe in curve.keyframes
            if not (
                ignore_implicit_path_fractional_keys
                and not float(keyframe.frame).is_integer()
            )
        )
        signatures: list[tuple[Any, ...]] = []
        for index, keyframe in enumerate(keys):
            signature = list(
                keyframe_signature(
                    keyframe,
                    ignore_implicit_path_locked_y=ignore_implicit_path_locked_y,
                )
            )
            if index > 0 and semantic_number(keys[index - 1].value) == semantic_number(keyframe.value):
                signature[3] = None
            if index + 1 < len(keys) and semantic_number(keys[index + 1].value) == semantic_number(keyframe.value):
                signature[4] = None
            signatures.append(tuple(signature))
        return tuple(signatures)

    def path_curve_signature(curve: BezierSpline) -> tuple[Any, ...]:
        """Compare the timing curve Resolve renders, not its split storage.

        Resolve 21 preserves an imported Path displacement curve by splitting
        the same cubic at geometry boundaries.  That changes endpoint handles
        and adds fractional-time keys, but evaluating the piecewise curve gives
        the same values.  A small deterministic sample is verification only;
        it never creates or bakes animation keys.
        """

        keys = curve.keyframes
        if len(keys) < 2:
            return ("PathCurve", curve_signature(curve, ignore_implicit_path_locked_y=True))

        def cubic(a: float, b: float, c: float, d: float, t: float) -> float:
            inverse = 1.0 - t
            return (
                inverse**3 * a
                + 3.0 * inverse**2 * t * b
                + 3.0 * inverse * t**2 * c
                + t**3 * d
            )

        def segment_value(left: BezierKeyframe, right: BezierKeyframe, frame: float) -> float:
            start = float(left.frame)
            end = float(right.frame)
            span = end - start
            left_time = left.rh.time if left.rh is not None else start + span / 3.0
            right_time = right.lh.time if right.lh is not None else end - span / 3.0
            left_value = (
                left.rh.value
                if left.rh is not None
                else left.value + (right.value - left.value) / 3.0
            )
            right_value = (
                right.lh.value
                if right.lh is not None
                else right.value - (right.value - left.value) / 3.0
            )
            low = 0.0
            high = 1.0
            for _ in range(64):
                midpoint = (low + high) / 2.0
                time_value = cubic(start, left_time, right_time, end, midpoint)
                if time_value < frame:
                    low = midpoint
                else:
                    high = midpoint
            parameter = (low + high) / 2.0
            return cubic(left.value, left_value, right_value, right.value, parameter)

        def value_at(frame: float) -> float:
            if frame <= float(keys[0].frame):
                return keys[0].value
            for left_key, right_key in zip(keys, keys[1:]):
                if frame <= float(right_key.frame):
                    return segment_value(left_key, right_key, frame)
            return keys[-1].value

        start = float(keys[0].frame)
        end = float(keys[-1].frame)
        samples = tuple(
            round(value_at(start + (end - start) * index / 32.0), 4)
            for index in range(33)
        )
        return (
            "PathCurve",
            semantic_number(start),
            semantic_number(end),
            samples,
        )

    def optional_number(value: float | None) -> float | None:
        return None if value is None else semantic_number(value)

    def points_signature(points: tuple[PolylinePoint, ...]) -> tuple[tuple[Any, ...], ...]:
        return tuple(
            (
                semantic_number(point.x),
                semantic_number(point.y),
                # Resolve 21 generates tangent handles for Linear points on
                # PolygonMask import.  Those handles are not consumed while
                # Linear=true, so compare them only for non-linear points.
                None if point.linear is True else optional_number(point.lx),
                None if point.linear is True else optional_number(point.ly),
                None if point.linear is True else optional_number(point.rx),
                None if point.linear is True else optional_number(point.ry),
                point.linear,
                point.lock_y,
            )
            for point in points
        )

    def tool_map(
        graph: CompGraph,
        *,
        normalize_requested_inputs: bool,
    ) -> dict[str, tuple[Any, ...]]:
        curves = {curve.name: curve for curve in graph.curves}
        stretchers = {stretcher.name: stretcher for stretcher in graph.stretchers}
        paths = {path.name: path for path in graph.paths}

        def input_signature(
            reg_id: str,
            graph_input: GraphInput,
        ) -> tuple[Any, ...]:
            if graph_input.kind == "value":
                value = graph_input.value
                if normalize_requested_inputs:
                    value = _apply_registered_input_normalization(
                        reg_id,
                        graph_input.input_id,
                        value,
                        semantic_input_normalizations,
                    )
                return ("value", semantic_value(value))
            if graph_input.source == "Value" and graph_input.source_op in curves:
                return ("BezierSpline", curve_signature(curves[graph_input.source_op]))
            if graph_input.source == "Result" and graph_input.source_op in stretchers:
                stretcher = stretchers[graph_input.source_op]
                return (
                    "KeyStretcherMod",
                    curve_signature(curves[stretcher.curve_name]),
                    stretcher.stretch_start,
                    stretcher.stretch_end,
                )
            if graph_input.source == "Position" and graph_input.source_op in paths:
                path = paths[graph_input.source_op]
                return (
                    "Path",
                    path_curve_signature(curves[path.curve_name]),
                    points_signature(path.points),
                )
            return ("link", graph_input.source_op, graph_input.source)

        result: dict[str, tuple[Any, ...]] = {}
        for tool in graph.tools:
            inputs = {
                graph_input.input_id: input_signature(tool.reg_id, graph_input)
                for graph_input in tool.inputs
            }
            defaults = semantic_defaults.get(tool.reg_id, {})
            for input_id, value in defaults.items():
                if inputs.get(input_id) == ("value", semantic_value(value)):
                    inputs.pop(input_id)
            result[tool.name] = (
                tool.reg_id,
                (
                    semantic_position_number(tool.position.x),
                    semantic_position_number(tool.position.y),
                ),
                inputs,
                (
                    None
                    if tool.external_source is None
                    else (
                        tool.external_source.path,
                        tool.external_source.global_start,
                        tool.external_source.global_end,
                    )
                ),
            )
        return result

    return (
        tool_map(left, normalize_requested_inputs=True)
        == tool_map(right, normalize_requested_inputs=False)
        and Counter(
            path_curve_signature(curve)
            if curve.name in {path.curve_name for path in left.paths}
            else curve_signature(curve)
            for curve in left.curves
        )
        == Counter(
            path_curve_signature(curve)
            if curve.name in {path.curve_name for path in right.paths}
            else curve_signature(curve)
            for curve in right.curves
        )
        and Counter(
            (
                curve_signature(
                    {curve.name: curve for curve in left.curves}[stretcher.curve_name]
                ),
                stretcher.stretch_start,
                stretcher.stretch_end,
            )
            for stretcher in left.stretchers
        )
        == Counter(
            (
                curve_signature(
                    {curve.name: curve for curve in right.curves}[stretcher.curve_name]
                ),
                stretcher.stretch_start,
                stretcher.stretch_end,
            )
            for stretcher in right.stretchers
        )
        and Counter(
            (
                path_curve_signature(
                    {curve.name: curve for curve in left.curves}[path.curve_name]
                ),
                points_signature(path.points),
            )
            for path in left.paths
        )
        == Counter(
            (
                path_curve_signature(
                    {curve.name: curve for curve in right.curves}[path.curve_name]
                ),
                points_signature(path.points),
            )
            for path in right.paths
        )
    )


def comp_graph_field_differences(
    expected: CompGraph,
    actual: CompGraph,
    *,
    default_inputs: Mapping[str, Mapping[str, Any]] | None = None,
    input_normalizations: Mapping[
        str, Mapping[str, Mapping[str, Any]]
    ] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Return stable, category-specific diagnostics for a graph mismatch.

    This report does not relax the semantic gate.  It explains a failure in
    the same categories production operators need to act on: Tool, Input,
    Link, Curve, Path, Layout, and Loader range.
    """

    differences: list[dict[str, Any]] = []
    expected_tools = {tool.name: tool for tool in expected.tools}
    actual_tools = {tool.name: tool for tool in actual.tools}

    def add(category: str, locator: str, kind: str, expected_value: Any, actual_value: Any) -> None:
        differences.append(
            {
                "category": category,
                "locator": locator,
                "kind": kind,
                "expected": expected_value,
                "actual": actual_value,
            }
        )

    def input_value(value: GraphInput | None) -> Any:
        if value is None:
            return None
        if value.kind == "value":
            return {"kind": "value", "value": value.value}
        return {
            "kind": "source",
            "source_op": value.source_op,
            "source": value.source,
        }

    def dependency_value(graph: CompGraph, value: GraphInput) -> dict[str, Any]:
        """Explain the referenced native modifier, not only its SourceOp.

        A stable SourceOp string can still point at a curve whose keys or
        handles changed during Resolve import/re-export.  Production failures
        must expose that semantic delta so operators can distinguish harmless
        normalization from a real animation change.
        """

        result = dict(input_value(value))

        def curve_payload(curve: BezierSpline) -> dict[str, Any]:
            def handle_payload(handle: BezierHandle | None) -> list[float] | None:
                return None if handle is None else [handle.time, handle.value]

            return {
                "name": curve.name,
                "keyframes": [
                    {
                        "frame": key.frame,
                        "value": key.value,
                        "flags": [[name, flag] for name, flag in key.flags],
                        "lh": handle_payload(key.lh),
                        "rh": handle_payload(key.rh),
                    }
                    for key in curve.keyframes
                ],
            }

        curves = {curve.name: curve for curve in graph.curves}
        if value.source_op in curves:
            result["curve"] = curve_payload(curves[value.source_op])
            return result
        stretchers = {stretcher.name: stretcher for stretcher in graph.stretchers}
        if value.source_op in stretchers:
            stretcher = stretchers[value.source_op]
            result["key_stretcher"] = {
                "name": stretcher.name,
                "stretch_start": stretcher.stretch_start,
                "stretch_end": stretcher.stretch_end,
                "curve": curve_payload(curves[stretcher.curve_name]),
            }
            return result
        paths = {path.name: path for path in graph.paths}
        if value.source_op in paths:
            path = paths[value.source_op]
            result["path"] = {
                "name": path.name,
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
                    for point in path.points
                ],
                "curve": curve_payload(curves[path.curve_name]),
            }
        return result

    def dependency_category(graph: CompGraph, value: GraphInput) -> str:
        if value.kind != "source":
            return "input"
        if value.source_op in {path.name for path in graph.paths}:
            return "path"
        if value.source_op in {curve.name for curve in graph.curves} or value.source_op in {
            stretcher.name for stretcher in graph.stretchers
        }:
            return "curve"
        return "link"

    def dependency_graph(graph: CompGraph, tool: GraphTool) -> CompGraph:
        source_ops = {
            value.source_op
            for value in tool.inputs
            if value.kind == "source" and value.source_op is not None
        }
        stretchers = tuple(item for item in graph.stretchers if item.name in source_ops)
        paths = tuple(item for item in graph.paths if item.name in source_ops)
        curve_names = source_ops | {item.curve_name for item in stretchers} | {
            item.curve_name for item in paths
        }
        curves = tuple(item for item in graph.curves if item.name in curve_names)
        positionless = GraphTool(
            tool.name,
            tool.reg_id,
            tool.inputs,
            ToolPosition(tool.name, 0.0, 0.0),
            tool.external_source,
        )
        return CompGraph((positionless,), curves, stretchers, paths)

    for name in sorted(expected_tools.keys() - actual_tools.keys()):
        add("tool", name, "missing", expected_tools[name].reg_id, None)
    for name in sorted(actual_tools.keys() - expected_tools.keys()):
        add("tool", name, "unexpected", None, actual_tools[name].reg_id)

    for name in sorted(expected_tools.keys() & actual_tools.keys()):
        left = expected_tools[name]
        right = actual_tools[name]
        if left.reg_id != right.reg_id:
            add("tool", name, "reg_id_mismatch", left.reg_id, right.reg_id)
        if (round(left.position.x, 9), round(left.position.y, 9)) != (
            round(right.position.x, 9),
            round(right.position.y, 9),
        ):
            add(
                "layout",
                f"{name}.ViewInfo.Pos",
                "value_mismatch",
                [left.position.x, left.position.y],
                [right.position.x, right.position.y],
            )
        if left.external_source != right.external_source:
            left_source = left.external_source
            right_source = right.external_source
            if (
                left_source is not None
                and right_source is not None
                and left_source.path == right_source.path
            ):
                add(
                    "loader_range",
                    f"{name}.Clips[0]",
                    "range_mismatch",
                    [left_source.global_start, left_source.global_end],
                    [right_source.global_start, right_source.global_end],
                )
            else:
                add(
                    "input",
                    f"{name}.Clips[0].Filename",
                    "source_mismatch",
                    None if left_source is None else left_source.path,
                    None if right_source is None else right_source.path,
                )

        if comp_graphs_semantically_equal(
            dependency_graph(expected, left),
            dependency_graph(actual, right),
            default_inputs=default_inputs,
            input_normalizations=input_normalizations,
        ):
            continue
        left_inputs = {value.input_id: value for value in left.inputs}
        right_inputs = {value.input_id: value for value in right.inputs}
        for input_id in sorted(left_inputs.keys() | right_inputs.keys()):
            expected_input = left_inputs.get(input_id)
            actual_input = right_inputs.get(input_id)
            if (
                expected_input is not None
                and actual_input is not None
                and expected_input.kind == actual_input.kind == "source"
            ):
                expected_dependency = GraphTool(
                    left.name,
                    left.reg_id,
                    (expected_input,),
                    ToolPosition(left.name, 0.0, 0.0),
                )
                actual_dependency = GraphTool(
                    right.name,
                    right.reg_id,
                    (actual_input,),
                    ToolPosition(right.name, 0.0, 0.0),
                )
                if comp_graphs_semantically_equal(
                    dependency_graph(expected, expected_dependency),
                    dependency_graph(actual, actual_dependency),
                    default_inputs=default_inputs,
                    input_normalizations=input_normalizations,
                ):
                    # Resolve may localize or regenerate Modifier names while
                    # preserving the exact consumed curve/path semantics.
                    continue
            if expected_input == actual_input:
                # The serialized SourceOp name may remain stable while the
                # referenced curve/path semantics changed.
                if expected_input is None or expected_input.kind != "source":
                    continue
                category = dependency_category(expected, expected_input)
                if category not in {"curve", "path"}:
                    continue
                add(
                    category,
                    f"{name}.{input_id}",
                    "semantic_mismatch",
                    dependency_value(expected, expected_input),
                    dependency_value(actual, actual_input),
                )
                continue
            category = dependency_category(
                expected if expected_input is not None else actual,
                expected_input if expected_input is not None else actual_input,  # type: ignore[arg-type]
            )
            kind = "value_mismatch"
            if expected_input is None:
                kind = "unexpected"
            elif actual_input is None:
                kind = "missing"
            add(
                category,
                f"{name}.{input_id}",
                kind,
                input_value(expected_input),
                input_value(actual_input),
            )

    if not differences and not comp_graphs_semantically_equal(
        expected,
        actual,
        default_inputs=default_inputs,
        input_normalizations=input_normalizations,
    ):
        add(
            "curve",
            "Composition.Tools.modifiers",
            "collection_mismatch",
            {
                "curves": len(expected.curves),
                "stretchers": len(expected.stretchers),
                "paths": len(expected.paths),
            },
            {
                "curves": len(actual.curves),
                "stretchers": len(actual.stretchers),
                "paths": len(actual.paths),
            },
        )
    return tuple(differences)


def _default_equivalent_omissions(
    expected: CompGraph,
    actual: CompGraph,
    profile: Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    tools = profile.get("tools")
    if not isinstance(tools, Mapping) or not tools:
        return ()
    actual_tools = {tool.name: tool for tool in actual.tools}
    records: list[dict[str, Any]] = []
    for expected_tool in expected.tools:
        actual_tool = actual_tools.get(expected_tool.name)
        if actual_tool is None or actual_tool.reg_id != expected_tool.reg_id:
            continue
        defaults = tools.get(expected_tool.reg_id)
        if not isinstance(defaults, Mapping):
            continue
        expected_inputs = {item.input_id: item for item in expected_tool.inputs}
        actual_inputs = {item.input_id: item for item in actual_tool.inputs}
        for expected_input in expected_tool.inputs:
            if expected_input.input_id in actual_inputs or expected_input.kind != "value":
                continue
            if expected_input.input_id not in defaults:
                continue
            default_value = _validated_graph_value(
                defaults[expected_input.input_id],
                f"{expected_tool.reg_id}.{expected_input.input_id} default",
            )
            if expected_input.value != default_value:
                continue
            records.append(
                {
                    "category": "input",
                    "locator": f"{expected_tool.name}.{expected_input.input_id}",
                    "kind": "default_equivalent",
                    "tool_reg_id": expected_tool.reg_id,
                    "expected": {"kind": "value", "value": expected_input.value},
                    "actual": None,
                    "resolve_version": profile.get("resolve_version"),
                    "registry_path": profile.get("registry_path"),
                }
            )
        for actual_input in actual_tool.inputs:
            if actual_input.input_id in expected_inputs or actual_input.kind != "value":
                continue
            if actual_input.input_id not in defaults:
                continue
            default_value = _validated_graph_value(
                defaults[actual_input.input_id],
                f"{actual_tool.reg_id}.{actual_input.input_id} default",
            )
            if actual_input.value != default_value:
                continue
            records.append(
                {
                    "category": "input",
                    "locator": f"{actual_tool.name}.{actual_input.input_id}",
                    "kind": "default_equivalent",
                    "tool_reg_id": actual_tool.reg_id,
                    "expected": None,
                    "actual": {"kind": "value", "value": actual_input.value},
                    "resolve_version": profile.get("resolve_version"),
                    "registry_path": profile.get("registry_path"),
                }
            )
    return tuple(records)


def _registered_input_normalizations(
    expected: CompGraph,
    actual: CompGraph,
    profile: Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    """Audit directional, exact-version native readback normalizations."""

    raw_rules = profile.get("input_normalizations")
    if not isinstance(raw_rules, Mapping) or not raw_rules:
        return ()
    actual_tools = {tool.name: tool for tool in actual.tools}
    records: list[dict[str, Any]] = []
    for expected_tool in expected.tools:
        actual_tool = actual_tools.get(expected_tool.name)
        if actual_tool is None or actual_tool.reg_id != expected_tool.reg_id:
            continue
        tool_rules = raw_rules.get(expected_tool.reg_id)
        if not isinstance(tool_rules, Mapping):
            continue
        actual_inputs = {item.input_id: item for item in actual_tool.inputs}
        for expected_input in expected_tool.inputs:
            rule = tool_rules.get(expected_input.input_id)
            actual_input = actual_inputs.get(expected_input.input_id)
            if (
                not isinstance(rule, Mapping)
                or expected_input.kind != "value"
                or actual_input is None
                or actual_input.kind != "value"
            ):
                continue
            normalized_expected = _apply_registered_input_normalization(
                expected_tool.reg_id,
                expected_input.input_id,
                expected_input.value,
                raw_rules,
            )
            if normalized_expected == expected_input.value:
                continue
            if (
                isinstance(normalized_expected, bool)
                or not isinstance(normalized_expected, (int, float))
                or isinstance(actual_input.value, bool)
                or not isinstance(actual_input.value, (int, float))
                or round(float(normalized_expected), 12)
                != round(float(actual_input.value), 12)
            ):
                continue
            records.append(
                {
                    "category": "input",
                    "locator": f"{expected_tool.name}.{expected_input.input_id}",
                    "kind": "clamp_equivalent",
                    "tool_reg_id": expected_tool.reg_id,
                    "expected": {"kind": "value", "value": expected_input.value},
                    "actual": {"kind": "value", "value": actual_input.value},
                    "normalization": dict(rule),
                    "resolve_version": profile.get("resolve_version"),
                    "registry_path": profile.get("registry_path"),
                }
            )
    return tuple(records)


def make_graph_candidate(
    snapshot: CompSnapshot,
    tool_specs: Sequence[Mapping[str, Any]],
    links: Sequence[Mapping[str, str]],
    replacements: Mapping[str, Sequence[BezierKeyframe]],
    stretcher_specs: Mapping[str, Mapping[str, Any]] | None = None,
    path_specs: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    allow_provisioned_loader_skeleton: bool = False,
    comp_range: tuple[int, int] | None = None,
) -> CompCandidate:
    """Replace an empty Fusion skeleton with one complete declarative graph.

    Only an actually empty Tools table, or Resolve's untouched default
    ``MediaInN``/``MediaOutN`` skeleton, may be replaced. Resolve 21 exports a
    freshly provisioned media-backed Comp as ``MediaInN = Loader`` and
    ``MediaOutN = Saver``; that exact direct-link skeleton is accepted only
    when the caller explicitly attests that the item was just provisioned.
    Existing designed graphs are never interpreted as create targets.
    """

    _assert_snapshot_integrity(snapshot)
    document = _parse_document(snapshot.text)
    source_names = tuple(document.constructors)
    empty_saver = _is_empty_saver_skeleton(document)
    provisioned_loader = (
        allow_provisioned_loader_skeleton
        and _is_provisioned_loader_skeleton(document)
    )
    for name, constructor in document.constructors.items():
        is_default = (
            (constructor.kind == "MediaIn" and re.fullmatch(r"MediaIn\d+", name))
            or (constructor.kind == "MediaOut" and re.fullmatch(r"MediaOut\d+", name))
        )
        if not is_default and not empty_saver and not provisioned_loader:
            raise CompFormatError(
                "Full graph create requires an empty/default Fusion skeleton; "
                f"found {name} ({constructor.kind})"
            )

    raw_tools = list(tool_specs)
    if not raw_tools:
        raise CompFormatError("Full graph create requires at least one Tool")
    tool_order: list[str] = []
    tool_reg_ids: dict[str, str] = {}
    tool_positions: dict[str, ToolPosition] = {}
    tool_sources: dict[str, ExternalImageSource | None] = {}
    static_inputs: dict[str, dict[str, GraphInput]] = {}
    for index, raw in enumerate(raw_tools):
        if not isinstance(raw, Mapping):
            raise CompFormatError(f"tool_specs[{index}] must be a mapping")
        name = raw.get("id")
        reg_id = raw.get("reg_id")
        _require_exact_name(name, f"tool_specs[{index}].id")
        _require_exact_name(reg_id, f"tool_specs[{index}].reg_id")
        if name in tool_reg_ids:
            raise CompFormatError(f"Duplicate graph Tool: {name}")
        position = raw.get("position")
        if (
            not isinstance(position, list)
            or len(position) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in position
            )
        ):
            raise CompFormatError(f"{name}.position must be two finite numbers")
        tool_position = ToolPosition(name, float(position[0]), float(position[1]))
        raw_inputs = raw.get("inputs", {})
        if not isinstance(raw_inputs, Mapping):
            raise CompFormatError(f"{name}.inputs must be a mapping")
        raw_source = raw.get("source")
        external_source = None
        if raw_source is not None:
            if reg_id != "Loader" or not isinstance(raw_source, Mapping):
                raise CompFormatError(f"{name}.source is only valid as a mapping on Loader")
            if raw_source.get("type") != "image" or raw_source.get("timing") != "still":
                raise CompFormatError(f"{name}.source supports only image/still in v1")
            source_path = raw_source.get("path")
            source_range = raw_source.get("range")
            if not isinstance(source_path, str) or not isinstance(source_range, Mapping):
                raise CompFormatError(f"{name}.source requires path and range")
            resolved_source = Path(source_path)
            if not resolved_source.is_absolute() or not resolved_source.is_file():
                raise CompFormatError(f"{name}.source path must be an existing absolute file")
            external_source = ExternalImageSource(
                str(resolved_source.resolve()),
                source_range.get("start_frame"),
                source_range.get("end_frame"),
            )
            reserved_loader_inputs = {
                "GlobalIn", "GlobalOut", "ClipTimeStart", "ClipTimeEnd",
                "HoldFirstFrame", "HoldLastFrame", "Loop", "MissingFrames",
            }
            conflicts = sorted(set(raw_inputs) & reserved_loader_inputs)
            if conflicts:
                raise CompFormatError(
                    f"{name}.source owns Loader timing Input(s): {', '.join(conflicts)}"
                )
        compiled_inputs: dict[str, GraphInput] = {}
        for input_id in sorted(raw_inputs):
            _require_exact_name(input_id, f"{name} input id")
            compiled_inputs[input_id] = GraphInput(
                input_id,
                "value",
                value=_compile_tool_static_value(
                    raw_inputs[input_id],
                    f"{name}.{input_id}",
                    reg_id=reg_id,
                    input_id=input_id,
                ),
            )
        tool_order.append(name)
        tool_reg_ids[name] = reg_id
        tool_positions[name] = tool_position
        tool_sources[name] = external_source
        static_inputs[name] = compiled_inputs

    for index, link in enumerate(links):
        if not isinstance(link, Mapping):
            raise CompFormatError(f"links[{index}] must be a mapping")
        source_tool, source_output = _split_target(link.get("from"))
        target_tool, target_input = _split_target(link.get("to"))
        if source_tool not in tool_reg_ids or target_tool not in tool_reg_ids:
            raise CompFormatError(f"links[{index}] references a missing Tool")
        if target_input in static_inputs[target_tool]:
            raise CompFormatError(
                f"Graph target has both a static value and a link: {target_tool}.{target_input}"
            )
        static_inputs[target_tool][target_input] = GraphInput(
            target_input,
            "source",
            source_op=source_tool,
            source=source_output,
        )

    raw_stretchers = dict(stretcher_specs or {})
    raw_paths = dict(path_specs or {})
    overlapping_path_targets = sorted(set(raw_paths) & set(replacements))
    if overlapping_path_targets:
        raise CompFormatError(
            "Path targets cannot also have direct scalar curves: "
            + ", ".join(overlapping_path_targets)
        )
    extra_stretchers = sorted(set(raw_stretchers) - set(replacements))
    if extra_stretchers:
        raise CompFormatError(
            "KeyStretcher targets must also have sparse curves: " + ", ".join(extra_stretchers)
        )
    curves: list[BezierSpline] = []
    stretchers: list[KeyStretcher] = []
    paths: list[PathModifier] = []
    for target in sorted(replacements):
        tool_name, input_id = _split_target(target)
        if tool_name not in tool_reg_ids:
            raise CompFormatError(f"Animation target Tool is missing: {tool_name}")
        if input_id in static_inputs[tool_name]:
            raise CompFormatError(
                f"Graph target is occupied by a static value or link: {target}"
            )
        keys = _validated_keyframes(replacements[target])
        curve_name = _new_graph_curve_name(snapshot, target, keys)
        curves.append(BezierSpline(curve_name, keys))
        raw_stretcher = raw_stretchers.get(target)
        if raw_stretcher is None:
            static_inputs[tool_name][input_id] = GraphInput(
                input_id,
                "source",
                source_op=curve_name,
                source="Value",
            )
            continue
        if not isinstance(raw_stretcher, Mapping):
            raise CompFormatError(f"KeyStretcher spec for {target} must be a mapping")
        stretch_start = raw_stretcher.get("start_frame")
        stretch_end = raw_stretcher.get("end_frame")
        stretcher_name = f"{curve_name}_Stretch"
        stretcher = KeyStretcher(stretcher_name, curve_name, stretch_start, stretch_end)
        if stretcher_name in tool_reg_ids:
            raise CompFormatError(f"KeyStretcher name conflicts with Tool: {stretcher_name}")
        stretchers.append(stretcher)
        static_inputs[tool_name][input_id] = GraphInput(
            input_id,
            "source",
            source_op=stretcher_name,
            source="Result",
        )

    for target in sorted(raw_paths):
        tool_name, input_id = _split_target(target)
        if tool_name not in tool_reg_ids:
            raise CompFormatError(f"Path animation target Tool is missing: {tool_name}")
        if input_id in static_inputs[tool_name]:
            raise CompFormatError(
                f"Graph target is occupied by a static value or link: {target}"
            )
        raw_path = raw_paths[target]
        if not isinstance(raw_path, Mapping):
            raise CompFormatError(f"Path spec for {target} must be a mapping")
        raw_points = raw_path.get("points")
        if not isinstance(raw_points, Sequence) or isinstance(raw_points, (str, bytes)):
            raise CompFormatError(f"Path spec for {target} requires PolylinePoint values")
        points = tuple(raw_points)
        if any(not isinstance(point, PolylinePoint) for point in points):
            raise CompFormatError(f"Path spec for {target} requires PolylinePoint values")
        keys = _validated_keyframes(raw_path.get("keys", ()))
        curve_name = _new_graph_curve_name(snapshot, f"{target}.Displacement", keys)
        path_name = raw_path.get("name", f"{curve_name}_Path")
        _require_exact_name(path_name, f"Path name for {target}")
        if path_name in tool_reg_ids or any(path.name == path_name for path in paths):
            raise CompFormatError(f"Path name conflicts with Tool/Modifier: {path_name}")
        curves.append(BezierSpline(curve_name, keys))
        paths.append(PathModifier(path_name, curve_name, points))
        static_inputs[tool_name][input_id] = GraphInput(
            input_id,
            "source",
            source_op=path_name,
            source="Position",
        )

    graph_tools = tuple(
        GraphTool(
            name=name,
            reg_id=tool_reg_ids[name],
            inputs=tuple(static_inputs[name][input_id] for input_id in sorted(static_inputs[name])),
            position=tool_positions[name],
            external_source=tool_sources[name],
        )
        for name in tool_order
    )
    curves_by_name = {curve.name: curve for curve in curves}
    stretchers_by_name = {stretcher.name: stretcher for stretcher in stretchers}
    paths_by_name = {path.name: path for path in paths}
    ordered_curve_names = [
        (
            graph_input.source_op
            if graph_input.source == "Value"
            else (
                stretchers_by_name[graph_input.source_op].curve_name
                if graph_input.source == "Result"
                else paths_by_name[graph_input.source_op].curve_name
            )
        )
        for tool in graph_tools
        for graph_input in tool.inputs
        if graph_input.kind == "source"
        and (
            (graph_input.source == "Value" and graph_input.source_op in curves_by_name)
            or (
                graph_input.source == "Result"
                and graph_input.source_op in stretchers_by_name
            )
            or (
                graph_input.source == "Position"
                and graph_input.source_op in paths_by_name
            )
        )
    ]
    ordered_stretcher_names = [
        graph_input.source_op
        for tool in graph_tools
        for graph_input in tool.inputs
        if graph_input.kind == "source"
        and graph_input.source == "Result"
        and graph_input.source_op in stretchers_by_name
    ]
    ordered_path_names = [
        graph_input.source_op
        for tool in graph_tools
        for graph_input in tool.inputs
        if graph_input.kind == "source"
        and graph_input.source == "Position"
        and graph_input.source_op in paths_by_name
    ]
    graph = CompGraph(
        graph_tools,
        tuple(curves_by_name[name] for name in ordered_curve_names if name is not None),
        tuple(
            stretchers_by_name[name]
            for name in ordered_stretcher_names
            if name is not None
        ),
        tuple(paths_by_name[name] for name in ordered_path_names if name is not None),
    )
    rendered_tools = _render_graph_tools(graph)
    tools_values = _root_tools_values(document)
    candidate_text = (
        document.text[: tools_values[0].start]
        + rendered_tools
        + document.text[tools_values[-1].end :]
    )
    if comp_range is not None:
        candidate_text = set_comp_range(candidate_text, *comp_range)
    candidate_graph = read_comp_graph(candidate_text)
    if candidate_graph != graph:
        raise CompFormatError("Generated graph failed exact parser readback")
    return CompCandidate.create(
        snapshot,
        candidate_text,
        expected_curve_changes=(),
        expected_graph_replacement=GraphReplacement(source_names, graph),
        expected_comp_range=comp_range,
    )


def _is_provisioned_loader_skeleton(document: _Document) -> bool:
    """Recognize only Resolve 21's fresh media-backed Loader → Saver graph."""

    # Opening the Fusion page may materialize the unconnected Left/Right audio
    # display helpers around the same untouched Loader -> Saver graph.  They
    # are UI state, not image-processing nodes.
    extras = {
        name: constructor
        for name, constructor in document.constructors.items()
        if not (
            (re.fullmatch(r"MediaIn\d+", name) and constructor.kind == "Loader")
            or (re.fullmatch(r"MediaOut\d+", name) and constructor.kind == "Saver")
        )
    }
    if any(
        name not in {"Left", "Right"} or constructor.kind != "AudioDisplay"
        for name, constructor in extras.items()
    ):
        return False
    if sum(
        1
        for name, constructor in document.constructors.items()
        if re.fullmatch(r"MediaIn\d+", name) and constructor.kind == "Loader"
    ) != 1 or sum(
        1
        for name, constructor in document.constructors.items()
        if re.fullmatch(r"MediaOut\d+", name) and constructor.kind == "Saver"
    ) != 1:
        return False
    media_in = next(
        (
            (name, constructor)
            for name, constructor in document.constructors.items()
            if re.fullmatch(r"MediaIn\d+", name) and constructor.kind == "Loader"
        ),
        None,
    )
    media_out = next(
        (
            (name, constructor)
            for name, constructor in document.constructors.items()
            if re.fullmatch(r"MediaOut\d+", name) and constructor.kind == "Saver"
        ),
        None,
    )
    if media_in is None or media_out is None:
        return False
    media_in_name, _ = media_in
    media_out_name, media_out_constructor = media_out
    if media_in_name.removeprefix("MediaIn") != media_out_name.removeprefix("MediaOut"):
        return False
    try:
        inputs_value = _unique_named_field(
            document,
            media_out_constructor.open_index,
            media_out_constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(
            document,
            inputs_value,
            f"{media_out_name}.Inputs",
        )
        entries = [
            _parse_named_entry(document.tokens, start, end)
            for start, end in _split_entries(document.tokens, inputs_open, inputs_close)
        ]
        records = {
            input_id: _read_restricted_graph_input(
                document,
                input_id,
                raw_input,
                media_out_name,
            )
            for input_id, raw_input in entries
        }
    except CompFormatError:
        return False
    if len(records) != len(entries) or set(records) != {"Index", "Input"}:
        return False
    index = records["Index"]
    input_link = records["Input"]
    return (
        index.kind == "value"
        and index.value == "0"
        and input_link.kind == "source"
        and input_link.source_op == media_in_name
        and input_link.source == "Output"
    )


def _is_empty_saver_skeleton(document: _Document) -> bool:
    """Recognize Resolve's untouched Fusion Composition MediaOut-only graph."""

    if len(document.constructors) != 1:
        return False
    name, constructor = next(iter(document.constructors.items()))
    if not re.fullmatch(r"MediaOut\d+", name) or constructor.kind != "Saver":
        return False
    try:
        inputs_value = _unique_named_field(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(
            document,
            inputs_value,
            f"{name}.Inputs",
        )
        entries = [
            _parse_named_entry(document.tokens, start, end)
            for start, end in _split_entries(document.tokens, inputs_open, inputs_close)
        ]
        records = {
            input_id: _read_restricted_graph_input(document, input_id, raw_input, name)
            for input_id, raw_input in entries
        }
    except CompFormatError:
        return False
    return (
        len(records) == len(entries) == 1
        and set(records) == {"Index"}
        and records["Index"].kind == "value"
        and records["Index"].value == "0"
    )


def set_tool_positions(
    text: str,
    positions: Mapping[str, ToolPosition],
) -> ToolPositionUpdate:
    """Replace or insert exact ordinary Tool positions in Fusion Comp text.

    Existing ``ViewInfo = OperatorInfo { ... }`` values retain every field
    except the direct ``Pos`` table. A missing ViewInfo is inserted inside the
    Tool constructor. The complete candidate is parsed and read back before it
    is returned.
    """

    if not isinstance(positions, Mapping) or not positions:
        raise CompFormatError("positions must be a non-empty mapping of ToolPosition values")
    document = _parse_document(text)
    requested: list[ToolPosition] = []
    names = list(positions)
    for name in names:
        _require_exact_name(name, "tool name")
    for name in sorted(names):
        position = positions[name]
        if not isinstance(position, ToolPosition):
            raise CompFormatError(f"Position for {name} must be ToolPosition")
        position.__post_init__()
        if position.tool_name != name:
            raise CompFormatError(
                f"Position mapping key {name!r} does not match ToolPosition name {position.tool_name!r}"
            )
        _standard_tool_constructor(document, name)
        requested.append(position)

    edits: list[tuple[int, int, str]] = []
    changes: list[ToolPositionChange] = []
    for position in requested:
        constructor = _standard_tool_constructor(document, position.tool_name)
        record = _read_tool_position_record(document, position.tool_name)
        if record.position == position:
            continue
        rendered = f"{{ {_format_number(position.x)}, {_format_number(position.y)} }}"
        if record.position is None:
            insert_at, insertion = _render_view_info_insertion(
                document,
                constructor,
                rendered,
            )
            edits.append((insert_at, insert_at, insertion))
        else:
            assert record.pos_open is not None and record.pos_close is not None
            edits.append(
                (
                    document.tokens[record.pos_open].start,
                    document.tokens[record.pos_close].end,
                    rendered,
                )
            )
        changes.append(
            ToolPositionChange(position.tool_name, record.position, position)
        )

    candidate = text
    for start, end, replacement in sorted(edits, reverse=True):
        candidate = candidate[:start] + replacement + candidate[end:]

    # Never return generated text until both the full restricted parser and the
    # position-specific reader accept the exact candidate.
    _parse_document(candidate)
    readback = {
        position.tool_name: position
        for position in read_tool_positions(
            candidate,
            (position.tool_name for position in requested),
        )
    }
    expected = {position.tool_name: position for position in requested}
    if readback != expected:
        raise CompFormatError("Tool positions did not round-trip exactly")
    return ToolPositionUpdate(candidate, tuple(changes))


def set_tool_input_values(
    text: str,
    values: Mapping[str, Any],
) -> StaticInputUpdate:
    """Set only explicitly named ordinary Tool Input values.

    Existing Input constructors retain every field except their direct
    ``Value`` field. Missing Inputs are inserted as one restricted
    ``Input { Value = ... }`` entry. Connected or otherwise non-static Inputs
    fail closed, so this primitive cannot silently disconnect a Modifier or
    graph link.
    """

    if not isinstance(values, Mapping) or not values:
        raise CompFormatError("values must be a non-empty Tool.Input mapping")
    requested: list[tuple[str, Any]] = []
    for target in sorted(values):
        _split_target(target)
        if isinstance(values[target], StaticPolyline):
            raise CompFormatError(
                "Static Polyline constructor values cannot be patched; "
                "use full graph creation"
            )
        requested.append(
            (target, _validated_graph_value(values[target], f"{target} value"))
        )

    candidate = text
    changes: list[StaticInputChange] = []
    for target, after_value in requested:
        document = _parse_document(candidate)
        tool_name, input_id = _split_target(target)
        constructor = _standard_tool_constructor(document, tool_name)
        inputs_value = _unique_named_field(
            document,
            constructor.open_index,
            constructor.close_index,
            "Inputs",
        )
        inputs_open, inputs_close = _direct_table(
            document,
            inputs_value,
            f"{tool_name}.Inputs",
        )
        input_entries = _named_field_entries(
            document,
            inputs_open,
            inputs_close,
            input_id,
        )
        if len(input_entries) > 1:
            raise CompFormatError(f"{target} appears more than once")

        rendered = _render_graph_value(after_value)
        if not input_entries:
            insert_at, insertion = _render_static_input_insertion(
                document,
                inputs_open,
                inputs_close,
                input_id,
                rendered,
            )
            candidate = candidate[:insert_at] + insertion + candidate[insert_at:]
            changes.append(StaticInputChange(target, False, None, after_value))
            continue

        _, _, raw_input = input_entries[0]
        input_open, input_close = _direct_constructor(
            document,
            raw_input,
            "Input",
            target,
        )
        value_entries = _named_field_entries(
            document,
            input_open,
            input_close,
            "Value",
        )
        source_ops = _named_field_entries(
            document,
            input_open,
            input_close,
            "SourceOp",
        )
        sources = _named_field_entries(
            document,
            input_open,
            input_close,
            "Source",
        )
        if len(value_entries) != 1 or source_ops or sources:
            raise CompFormatError(
                f"{target} is not one static Value Input; connected/animated ownership is preserved"
            )
        _, _, raw_value = value_entries[0]
        before_value = _parse_graph_value(document, raw_value, f"{target}.Value")
        if before_value == after_value:
            continue
        candidate = (
            candidate[: raw_value[0].start]
            + rendered
            + candidate[raw_value[-1].end :]
        )
        changes.append(StaticInputChange(target, True, before_value, after_value))

    _parse_document(candidate)
    for change in changes:
        exists, value = _read_static_input_state(candidate, change.target)
        if not exists or value != change.after_value:
            raise CompFormatError(f"Static Input did not round-trip exactly: {change.target}")
    return StaticInputUpdate(candidate, tuple(changes))


def resolve_input_source(text: str, tool_name: str, input_id: str) -> str:
    """Resolve an exact Tool/Input pair to its exact SourceOp constructor name."""

    _require_exact_name(tool_name, "tool name")
    _require_exact_name(input_id, "input id")
    document = _parse_document(text)
    _, input_open, input_close = _input_constructor(document, tool_name, input_id)
    source_fields = _named_field_values(document, input_open, input_close, "SourceOp")
    if not source_fields:
        value_fields = _named_field_values(document, input_open, input_close, "Value")
        structure = "static Value" if len(value_fields) == 1 else "no SourceOp"
        raise CompFormatError(f"{tool_name}.{input_id} is not connected: Input has {structure}")
    if len(source_fields) != 1:
        raise CompFormatError(
            f"{tool_name}.{input_id} must have exactly one SourceOp field, found {len(source_fields)}"
        )
    source_value = source_fields[0]
    if len(source_value) != 1 or source_value[0].kind != "STRING":
        raise CompFormatError(f"{tool_name}.{input_id}.SourceOp must be one string")
    source_name = _decode_string(source_value[0].value)
    curve = document.constructors.get(source_name)
    if curve is None:
        raise CompFormatError(f"SourceOp not found: {source_name}")
    if curve.kind != "BezierSpline" or source_name not in document.curves:
        raise CompFormatError(f"SourceOp is not a readable BezierSpline: {source_name}")
    return source_name


def resolve_target_source(text: str, target: str) -> str:
    tool_name, input_id = _split_target(target)
    return resolve_input_source(text, tool_name, input_id)


def replace_bezier_spline(
    text: str,
    keyframes: Sequence[BezierKeyframe],
    *,
    curve_name: str | None = None,
    target: str | None = None,
) -> str:
    """Replace one KeyFrames table while retaining all unrecognized fields.

    Exactly one of ``curve_name`` and ``target`` is required. Existing unknown
    keyframe fields are copied when the replacement contains the same frame.
    Unknown curve, Tool, Input and document fields remain byte-for-byte intact.
    """

    if (curve_name is None) == (target is None):
        raise CompFormatError("Provide exactly one of curve_name or target")
    document = _parse_document(text)
    selected = resolve_target_source(text, target) if target is not None else curve_name
    assert selected is not None
    _require_exact_name(selected, "curve name")
    curve = document.curves.get(selected)
    if curve is None:
        raise CompFormatError(f"Readable BezierSpline not found: {selected}")
    replacement = _validated_keyframes(keyframes)
    rendered = _render_keyframes(replacement, curve.records)
    start = document.tokens[curve.keyframes_open].start
    end = document.tokens[curve.keyframes_close].end
    candidate = text[:start] + rendered + text[end:]
    # A generated candidate is never returned unless it fully rescans.
    _parse_document(candidate)
    return candidate


def attach_number_bezier_spline(
    text: str,
    target: str,
    keyframes: Sequence[BezierKeyframe],
    *,
    curve_name: str | None = None,
) -> BezierSplineAttachment:
    """Convert one exact static Number Input into a new BezierSpline source.

    This is a pure text operation. It preserves all other Input fields, adds one
    constructor to Tools, and never evaluates or imports the composition.
    """

    tool_name, input_id = _split_target(target)
    document = _parse_document(text)
    _, input_open, input_close = _input_constructor(
        document, tool_name, input_id
    )
    source_fields = _named_field_values(document, input_open, input_close, "SourceOp")
    if source_fields:
        raise CompFormatError(f"{target} is already connected and cannot be converted")
    if _named_field_values(document, input_open, input_close, "Source"):
        raise CompFormatError(f"{target} has Source without SourceOp and is structurally incomplete")
    value_entries = _named_field_entries(document, input_open, input_close, "Value")
    if len(value_entries) != 1:
        raise CompFormatError(f"{target} must have exactly one static Value field")
    value_start, value_end, value_tokens = value_entries[0]
    if len(value_tokens) != 1 or value_tokens[0].kind != "NUMBER":
        raise CompFormatError(f"{target} static Value must be one Number")
    original_value = _number(value_tokens[0])
    checked_keys = _validated_keyframes(keyframes)

    selected_name = curve_name or _content_bound_curve_name(
        document, target, original_value, checked_keys
    )
    _require_exact_name(selected_name, "curve name")
    if selected_name in document.constructors:
        raise CompFormatError(f"Fusion constructor already exists: {selected_name}")

    tools_open, tools_close = _document_tools_table(document)
    tool_entries = _split_entries(document.tokens, tools_open, tools_close)
    if not tool_entries:
        raise CompFormatError("Tools must contain the exact target Tool before adding a curve")
    first_tool_start = document.tokens[tool_entries[0][0]].start
    line_start = document.text.rfind("\n", 0, first_tool_start) + 1
    indentation = document.text[line_start:first_tool_start]
    if any(char not in " \t" for char in indentation):
        raise CompFormatError("Cannot safely determine Tools constructor indentation")

    new_constructor = _render_new_curve(selected_name, checked_keys, indentation)
    input_replacement = (
        f"SourceOp = {json.dumps(selected_name, ensure_ascii=False)}, Source = \"Value\""
    )
    edits = [
        (
            document.tokens[value_start].start,
            document.tokens[value_end - 1].end,
            input_replacement,
        ),
        (first_tool_start, first_tool_start, new_constructor + ",\n" + indentation),
    ]
    candidate_text = document.text
    for start, end, replacement in sorted(edits, reverse=True):
        candidate_text = candidate_text[:start] + replacement + candidate_text[end:]

    candidate_document = _parse_document(candidate_text)
    if set(candidate_document.constructors) != set(document.constructors) | {selected_name}:
        raise CompFormatError("Static Number conversion changed an unexpected Tools constructor")
    if resolve_target_source(candidate_text, target) != selected_name:
        raise CompFormatError("Static Number conversion did not produce the exact SourceOp")
    created = candidate_document.curves.get(selected_name)
    if created is None or created.curve.keyframes != checked_keys:
        raise CompFormatError("Static Number conversion did not round-trip its BezierSpline")
    return BezierSplineAttachment(
        target=target,
        curve_name=selected_name,
        original_value=original_value,
        text=candidate_text,
        content_sha256=_sha256(candidate_text),
    )


def make_candidate(
    snapshot: CompSnapshot,
    replacements: Mapping[str, Sequence[BezierKeyframe]],
) -> CompCandidate:
    """Apply exact target-or-curve replacements to an immutable snapshot."""

    _assert_snapshot_integrity(snapshot)
    if not replacements:
        raise CompFormatError("At least one BezierSpline replacement is required")
    text = snapshot.text
    changed: list[str] = []
    for selector in sorted(replacements):
        if selector.count(".") == 1:
            curve_name = resolve_target_source(text, selector)
            text = replace_bezier_spline(text, replacements[selector], target=selector)
        else:
            curve_name = selector
            text = replace_bezier_spline(text, replacements[selector], curve_name=selector)
        if curve_name in changed:
            raise CompFormatError(f"Duplicate replacement resolves to BezierSpline: {curve_name}")
        changed.append(curve_name)
    return CompCandidate.create(snapshot, text, expected_curve_changes=changed)


def make_number_curve_candidate(
    snapshot: CompSnapshot,
    target: str,
    keyframes: Sequence[BezierKeyframe],
    *,
    curve_name: str | None = None,
) -> CompCandidate:
    _assert_snapshot_integrity(snapshot)
    attachment = attach_number_bezier_spline(
        snapshot.text,
        target,
        keyframes,
        curve_name=curve_name,
    )
    change = StaticNumberBezierChange(
        attachment.target,
        attachment.curve_name,
        attachment.original_value,
    )
    return CompCandidate.create(
        snapshot,
        attachment.text,
        expected_curve_changes=(),
        expected_structural_changes=(change,),
    )


def verify_candidate(
    snapshot: CompSnapshot,
    candidate: CompCandidate,
    reexported_text: str,
    *,
    resolve_default_profile: Mapping[str, Any] | None = None,
) -> CompVerification:
    """Verify preservation, declared changes, and import/export normalization."""

    _assert_snapshot_integrity(snapshot)
    _assert_candidate_integrity(snapshot, candidate)
    source = _parse_document(snapshot.text)
    proposed = _parse_document(candidate.text)
    reexported = _parse_document(reexported_text)
    changes = set(candidate.expected_curve_changes)
    structural_changes = candidate.expected_structural_changes
    static_input_changes = candidate.expected_static_input_changes
    layout_changes = candidate.expected_layout_changes
    graph_replacement = candidate.expected_graph_replacement
    structural_curve_names = {change.curve_name for change in structural_changes}
    default_profile = dict(resolve_default_profile or {})
    default_inputs = default_profile.get("tools")
    if not isinstance(default_inputs, Mapping):
        default_inputs = {}
    input_normalizations = default_profile.get("input_normalizations")
    if not isinstance(input_normalizations, Mapping):
        input_normalizations = {}

    if graph_replacement is not None:
        source_tools_value = _root_tools_values(source)
        proposed_tools_value = _root_tools_values(proposed)
        reconstructed = (
            snapshot.text[: source_tools_value[0].start]
            + candidate.text[proposed_tools_value[0].start : proposed_tools_value[-1].end]
            + snapshot.text[source_tools_value[-1].end :]
        )
        if candidate.expected_comp_range is not None:
            reconstructed = set_comp_range(reconstructed, *candidate.expected_comp_range)
        source_preservation = normalize_comp_text(reconstructed) == _normalize_tokens(proposed.tokens)
        source_names_match = tuple(source.constructors) == graph_replacement.source_constructor_names
        candidate_graph_valid = False
        graph_roundtrip = False
        field_differences: tuple[dict[str, Any], ...] = ()
        try:
            candidate_graph_valid = comp_graphs_semantically_equal(
                read_comp_graph(candidate.text),
                graph_replacement.expected_graph,
                default_inputs={},
            )
            reexported_graph = read_comp_graph(reexported_text)
            normalizations = (
                *_default_equivalent_omissions(
                    graph_replacement.expected_graph,
                    reexported_graph,
                    default_profile,
                ),
                *_registered_input_normalizations(
                    graph_replacement.expected_graph,
                    reexported_graph,
                    default_profile,
                ),
            )
            field_differences = comp_graph_field_differences(
                graph_replacement.expected_graph,
                reexported_graph,
                default_inputs=default_inputs,
                input_normalizations=input_normalizations,
            )
            graph_roundtrip = not field_differences
        except CompFormatError as exc:
            normalizations = ()
            field_differences = (
                {
                    "category": "tool",
                    "locator": "Composition.Tools",
                    "kind": "parse_error",
                    "expected": "parseable declared graph",
                    "actual": str(exc),
                },
            )
        graph_changed = _normalize_tokens(source_tools_value) != _normalize_tokens(proposed_tools_value)
        expected_change = source_names_match and candidate_graph_valid and graph_changed
        candidate_range = read_comp_range(candidate.text)
        reexported_range = read_comp_range(reexported_text)
        if candidate_range != reexported_range:
            field_differences = (
                *field_differences,
                {
                    "category": "comp_range",
                    "locator": "Composition.GlobalRange",
                    "kind": "range_mismatch",
                    "expected": list(candidate_range),
                    "actual": list(reexported_range),
                },
            )
        normalized_roundtrip = graph_roundtrip and candidate_range == reexported_range
        differences: list[str] = []
        if not source_preservation:
            differences.append("source_not_preserved_outside_expected_graph")
        if not expected_change:
            differences.append("expected_graph_replacement_mismatch")
        if not normalized_roundtrip:
            differences.append("candidate_reexport_normalized_mismatch")
        if not graph_roundtrip:
            differences.append("graph_reexport_mismatch")
        passed = source_preservation and expected_change and normalized_roundtrip and graph_roundtrip
        return CompVerification(
            snapshot_name=snapshot.snapshot_name,
            candidate_name=candidate.candidate_name,
            source_preservation=source_preservation,
            expected_change=expected_change,
            normalized_roundtrip=normalized_roundtrip,
            layout_change=candidate_graph_valid,
            layout_roundtrip=graph_roundtrip,
            passed=passed,
            differences=tuple(differences),
            field_differences=field_differences,
            normalizations=normalizations,
        )

    expected_text = snapshot.text
    reconstruction_ok = True
    try:
        for name in sorted(changes):
            proposed_curve = proposed.curves.get(name)
            if proposed_curve is None:
                reconstruction_ok = False
                break
            expected_text = replace_bezier_spline(
                expected_text,
                proposed_curve.curve.keyframes,
                curve_name=name,
            )
        if reconstruction_ok:
            for change in structural_changes:
                proposed_curve = proposed.curves.get(change.curve_name)
                if proposed_curve is None:
                    reconstruction_ok = False
                    break
                attachment = attach_number_bezier_spline(
                    expected_text,
                    change.target,
                    proposed_curve.curve.keyframes,
                    curve_name=change.curve_name,
                )
                if attachment.original_value != change.original_value:
                    reconstruction_ok = False
                    break
                expected_text = attachment.text
        if reconstruction_ok and static_input_changes:
            expected_text = set_tool_input_values(
                expected_text,
                {change.target: change.after_value for change in static_input_changes},
            ).text
        if reconstruction_ok and layout_changes:
            expected_text = set_tool_positions(
                expected_text,
                {change.tool_name: change.after for change in layout_changes},
            ).text
    except CompFormatError:
        reconstruction_ok = False
    source_preservation = reconstruction_ok and (
        normalize_comp_text(expected_text) == _normalize_tokens(proposed.tokens)
    )

    source_curves = {name: record.curve for name, record in source.curves.items()}
    candidate_curves = {name: record.curve for name, record in proposed.curves.items()}
    declared_existing_valid = (
        changes <= source_curves.keys()
        and changes <= candidate_curves.keys()
        and all(source_curves[name] != candidate_curves[name] for name in changes)
    )
    structural_valid = True
    for change in structural_changes:
        try:
            target_curve = resolve_target_source(candidate.text, change.target)
        except CompFormatError:
            structural_valid = False
            break
        if (
            change.curve_name in source.constructors
            or change.curve_name not in proposed.curves
            or target_curve != change.curve_name
        ):
            structural_valid = False
            break
    static_inputs_valid = True
    for change in static_input_changes:
        try:
            source_exists, source_value = _read_static_input_state(
                snapshot.text,
                change.target,
            )
            proposed_exists, proposed_value = _read_static_input_state(
                candidate.text,
                change.target,
            )
        except CompFormatError:
            static_inputs_valid = False
            break
        if (
            source_exists != change.before_exists
            or source_value != change.before_value
            or not proposed_exists
            or proposed_value != change.after_value
        ):
            static_inputs_valid = False
            break
    layout_valid = True
    for change in layout_changes:
        try:
            source_positions = read_tool_positions(snapshot.text, (change.tool_name,))
        except CompFormatError:
            source_positions = ()
        source_position = source_positions[0] if source_positions else None
        try:
            proposed_position = read_tool_positions(candidate.text, (change.tool_name,))[0]
        except (CompFormatError, IndexError):
            layout_valid = False
            break
        if source_position != change.before or proposed_position != change.after:
            layout_valid = False
            break
    has_expected_change = bool(
        changes or structural_changes or static_input_changes or layout_changes
    )
    undeclared_unchanged = all(
        source_curves.get(name) == candidate_curves.get(name)
        for name in (source_curves.keys() | candidate_curves.keys()) - changes - structural_curve_names
    )
    expected_constructor_names = set(source.constructors) | structural_curve_names
    constructors_exact = set(proposed.constructors) == expected_constructor_names
    expected_change = bool(
        has_expected_change
        and declared_existing_valid
        and structural_valid
        and static_inputs_valid
        and layout_valid
        and undeclared_unchanged
        and constructors_exact
    )

    canonical_reexported_text = _canonicalize_bound_bezier_names(
        candidate.text,
        reexported_text,
    )
    normalized_roundtrip = source_stable_normalized_text(
        candidate.text
    ) == source_stable_normalized_text(canonical_reexported_text)
    field_differences: tuple[dict[str, Any], ...] = ()
    if not normalized_roundtrip:
        try:
            field_differences = comp_graph_field_differences(
                read_comp_graph(candidate.text),
                read_comp_graph(reexported_text),
            )
            candidate_range = read_comp_range(candidate.text)
            reexported_range = read_comp_range(reexported_text)
            if candidate_range != reexported_range:
                field_differences = (
                    *field_differences,
                    {
                        "category": "comp_range",
                        "locator": "Composition.GlobalRange",
                        "kind": "range_mismatch",
                        "expected": list(candidate_range),
                        "actual": list(reexported_range),
                    },
                )
        except CompFormatError as exc:
            field_differences = (
                {
                    "category": "tool",
                    "locator": "Composition.Tools",
                    "kind": "parse_error",
                    "expected": "parseable candidate graph",
                    "actual": str(exc),
                },
            )
        if not field_differences:
            field_differences = source_stable_token_differences(
                candidate.text,
                canonical_reexported_text,
            )
    layout_roundtrip = True
    if layout_changes:
        try:
            layout_roundtrip = all(
                read_tool_positions(reexported_text, (change.tool_name,))[0] == change.after
                for change in layout_changes
            )
        except (CompFormatError, IndexError):
            layout_roundtrip = False
        if not layout_roundtrip:
            reported_locators = {entry["locator"] for entry in field_differences}
            for change in layout_changes:
                locator = f"{change.tool_name}.ViewInfo.Pos"
                if locator in reported_locators:
                    continue
                try:
                    actual_position = read_tool_positions(
                        reexported_text,
                        (change.tool_name,),
                    )[0]
                    actual_value: Any = [actual_position.x, actual_position.y]
                except (CompFormatError, IndexError):
                    actual_value = None
                field_differences = (
                    *field_differences,
                    {
                        "category": "layout",
                        "locator": locator,
                        "kind": "value_mismatch",
                        "expected": [change.after.x, change.after.y],
                        "actual": actual_value,
                    },
                )
    differences: list[str] = []
    if not source_preservation:
        differences.append("source_not_preserved_outside_expected_curves")
    if not expected_change:
        differences.append("expected_declared_patch_change_mismatch")
    if not normalized_roundtrip:
        differences.append("candidate_reexport_normalized_mismatch")
    if not layout_valid:
        differences.append("expected_layout_change_mismatch")
    if not layout_roundtrip:
        differences.append("layout_reexport_mismatch")
    passed = source_preservation and expected_change and normalized_roundtrip and layout_roundtrip
    return CompVerification(
        snapshot_name=snapshot.snapshot_name,
        candidate_name=candidate.candidate_name,
        source_preservation=source_preservation,
        expected_change=expected_change,
        normalized_roundtrip=normalized_roundtrip,
        layout_change=layout_valid,
        layout_roundtrip=layout_roundtrip,
        passed=passed,
        differences=tuple(differences),
        field_differences=field_differences,
        normalizations=(),
    )


def _parse_document(text: str) -> _Document:
    if not isinstance(text, str) or not text.strip():
        raise CompFormatError("Fusion Comp text must be non-empty UTF-8 text")
    tokens = tuple(_tokenize(text))
    matching = _matching_delimiters(tokens)
    root_open, root_close = _root_table(tokens, matching)
    _validate_non_executable(tokens)

    provisional = _Document(text, tokens, matching, {}, {})
    tools_value = _unique_named_field(provisional, root_open, root_close, "Tools")
    tools_open, tools_close = _tools_table(provisional, tools_value)
    constructors: dict[str, _Constructor] = {}
    for start, end in _split_entries(tokens, tools_open, tools_close):
        key, value = _parse_named_entry(tokens, start, end)
        if len(value) < 2 or value[0].kind != "IDENT" or value[1].kind != "{":
            raise CompFormatError(f"Tools.{key} must be a named constructor table")
        close = matching.get(_index_of(tokens, value[1]))
        if close is None or tokens[close] is not value[-1]:
            raise CompFormatError(f"Tools.{key} constructor has trailing or incomplete tokens")
        if key in constructors:
            raise CompFormatError(f"Duplicate Tools constructor: {key}")
        constructors[key] = _Constructor(key, value[0].value, _index_of(tokens, value[1]), close)

    base = _Document(text, tokens, matching, constructors, {})
    curves: dict[str, _CurveRecord] = {}
    for name, constructor in constructors.items():
        if constructor.kind != "BezierSpline":
            continue
        keyframes_value = _unique_named_field(
            base, constructor.open_index, constructor.close_index, "KeyFrames"
        )
        keyframes_open, keyframes_close = _direct_table(base, keyframes_value, f"{name}.KeyFrames")
        records = _parse_keyframes(base, name, keyframes_open, keyframes_close)
        curves[name] = _CurveRecord(
            BezierSpline(name, tuple(records[frame].keyframe for frame in sorted(records))),
            keyframes_open,
            keyframes_close,
            records,
        )
    return _Document(text, tokens, matching, constructors, curves)


def _split_target(target: str) -> tuple[str, str]:
    if not isinstance(target, str) or target.count(".") != 1:
        raise CompFormatError("Fusion target must be exactly ToolName.InputID")
    tool_name, input_id = target.split(".", 1)
    _require_exact_name(tool_name, "tool name")
    _require_exact_name(input_id, "input id")
    return tool_name, input_id


def _read_static_input_state(text: str, target: str) -> tuple[bool, Any]:
    document = _parse_document(text)
    tool_name, input_id = _split_target(target)
    constructor = _standard_tool_constructor(document, tool_name)
    inputs = _unique_named_field(
        document,
        constructor.open_index,
        constructor.close_index,
        "Inputs",
    )
    inputs_open, inputs_close = _direct_table(document, inputs, f"{tool_name}.Inputs")
    entries = _named_field_entries(document, inputs_open, inputs_close, input_id)
    if not entries:
        return False, None
    if len(entries) != 1:
        raise CompFormatError(f"{target} appears more than once")
    _, _, raw_input = entries[0]
    input_open, input_close = _direct_constructor(document, raw_input, "Input", target)
    values = _named_field_entries(document, input_open, input_close, "Value")
    source_ops = _named_field_entries(document, input_open, input_close, "SourceOp")
    sources = _named_field_entries(document, input_open, input_close, "Source")
    if len(values) != 1 or source_ops or sources:
        raise CompFormatError(
            f"{target} is not one static Value Input; connected/animated ownership is preserved"
        )
    _, _, raw_value = values[0]
    return True, _parse_graph_value(document, raw_value, f"{target}.Value")


def _input_constructor(
    document: _Document, tool_name: str, input_id: str
) -> tuple[_Constructor, int, int]:
    constructor = document.constructors.get(tool_name)
    if constructor is None:
        raise CompFormatError(f"Fusion Tool not found: {tool_name}")
    if constructor.kind == "BezierSpline":
        raise CompFormatError(f"Expected Tool but found BezierSpline: {tool_name}")
    inputs = _unique_named_field(
        document, constructor.open_index, constructor.close_index, "Inputs"
    )
    inputs_open, inputs_close = _direct_table(document, inputs, f"{tool_name}.Inputs")
    raw_input = _unique_named_field(document, inputs_open, inputs_close, input_id)
    input_open, input_close = _direct_constructor(
        document, raw_input, "Input", f"{tool_name}.{input_id}"
    )
    return constructor, input_open, input_close


def _is_standard_tool_constructor(constructor: _Constructor) -> bool:
    kind = constructor.kind
    return not (
        kind in {"BezierSpline", "Path", "PolyPath", "XYPath", "AnimCurves"}
        or kind.endswith("Mod")
        or kind.endswith("Modifier")
    )


def _standard_tool_constructor(document: _Document, tool_name: str) -> _Constructor:
    constructor = document.constructors.get(tool_name)
    if constructor is None:
        raise CompFormatError(f"Fusion Tool not found: {tool_name}")
    if not _is_standard_tool_constructor(constructor):
        raise CompFormatError(
            f"Expected ordinary Tool but found Modifier/BezierSpline: {tool_name} ({constructor.kind})"
        )
    return constructor


def _read_tool_position_record(
    document: _Document,
    tool_name: str,
) -> _ToolPositionRecord:
    constructor = _standard_tool_constructor(document, tool_name)
    view_info_entries = _named_field_entries(
        document,
        constructor.open_index,
        constructor.close_index,
        "ViewInfo",
    )
    if not view_info_entries:
        return _ToolPositionRecord(None)
    if len(view_info_entries) != 1:
        raise CompFormatError(
            f"{tool_name} must have at most one ViewInfo field, found {len(view_info_entries)}"
        )
    _, _, view_info_value = view_info_entries[0]
    try:
        view_open, view_close = _direct_constructor(
            document,
            view_info_value,
            "OperatorInfo",
            f"{tool_name}.ViewInfo",
        )
    except CompFormatError as exc:
        raise CompFormatError(
            f"{tool_name}.ViewInfo must be OperatorInfo constructor"
        ) from exc
    pos_entries = _named_field_entries(document, view_open, view_close, "Pos")
    if len(pos_entries) != 1:
        raise CompFormatError(
            f"{tool_name}.ViewInfo must have exactly one Pos field, found {len(pos_entries)}"
        )
    _, _, pos_value = pos_entries[0]
    pos_open, pos_close = _direct_table(
        document,
        pos_value,
        f"{tool_name}.ViewInfo.Pos",
    )
    coordinates = _split_entries(document.tokens, pos_open, pos_close)
    if len(coordinates) != 2:
        raise CompFormatError(f"{tool_name}.ViewInfo.Pos must contain exactly x and y")
    numbers: list[float] = []
    for start, end in coordinates:
        if end - start != 1 or document.tokens[start].kind != "NUMBER":
            raise CompFormatError(
                f"{tool_name}.ViewInfo.Pos coordinates must be finite Number values"
            )
        numbers.append(_number(document.tokens[start]))
    return _ToolPositionRecord(
        ToolPosition(tool_name, numbers[0], numbers[1]),
        pos_open,
        pos_close,
    )


def _render_view_info_insertion(
    document: _Document,
    constructor: _Constructor,
    rendered_position: str,
) -> tuple[int, str]:
    entries = _split_entries(
        document.tokens,
        constructor.open_index,
        constructor.close_index,
    )
    open_token = document.tokens[constructor.open_index]
    if not entries:
        line_start = document.text.rfind("\n", 0, open_token.start) + 1
        leading = re.match(r"[ \t]*", document.text[line_start:open_token.start])
        assert leading is not None
        indentation = leading.group(0)
        child = indentation + "\t"
        return (
            open_token.end,
            f"\n{child}ViewInfo = OperatorInfo {{ Pos = {rendered_position} }},\n{indentation}",
        )

    first_token = document.tokens[entries[0][0]]
    line_start = document.text.rfind("\n", 0, first_token.start) + 1
    field_prefix = document.text[line_start:first_token.start]
    if field_prefix and all(char in " \t" for char in field_prefix):
        field_indentation = field_prefix
    else:
        constructor_line_start = document.text.rfind("\n", 0, open_token.start) + 1
        leading = re.match(
            r"[ \t]*",
            document.text[constructor_line_start:open_token.start],
        )
        assert leading is not None
        field_indentation = leading.group(0) + "\t"
    return (
        first_token.start,
        f"ViewInfo = OperatorInfo {{ Pos = {rendered_position} }},\n{field_indentation}",
    )


def _render_static_input_insertion(
    document: _Document,
    inputs_open: int,
    inputs_close: int,
    input_id: str,
    rendered_value: str,
) -> tuple[int, str]:
    entries = _split_entries(document.tokens, inputs_open, inputs_close)
    open_token = document.tokens[inputs_open]
    field = _render_field_name(input_id)
    if not entries:
        line_start = document.text.rfind("\n", 0, open_token.start) + 1
        leading = re.match(r"[ \t]*", document.text[line_start:open_token.start])
        assert leading is not None
        indentation = leading.group(0)
        child = indentation + "\t"
        return (
            open_token.end,
            f"\n{child}{field} = Input {{ Value = {rendered_value} }},\n{indentation}",
        )

    first_token = document.tokens[entries[0][0]]
    line_start = document.text.rfind("\n", 0, first_token.start) + 1
    prefix = document.text[line_start:first_token.start]
    if prefix and all(char in " \t" for char in prefix):
        indentation = prefix
    else:
        open_line_start = document.text.rfind("\n", 0, open_token.start) + 1
        leading = re.match(
            r"[ \t]*",
            document.text[open_line_start:open_token.start],
        )
        assert leading is not None
        indentation = leading.group(0) + "\t"
    return (
        first_token.start,
        f"{field} = Input {{ Value = {rendered_value} }},\n{indentation}",
    )


def _document_tools_table(document: _Document) -> tuple[int, int]:
    root_open, root_close = _root_table(document.tokens, document.matching)
    tools_value = _unique_named_field(document, root_open, root_close, "Tools")
    return _tools_table(document, tools_value)


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if text.startswith("--[[", index):
            end = text.find("]]", index + 4)
            if end < 0:
                raise CompFormatError("Unterminated block comment")
            index = end + 2
            continue
        if text.startswith("--", index):
            end = text.find("\n", index + 2)
            index = len(text) if end < 0 else end + 1
            continue
        if char in "'\"":
            start = index
            quote = char
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == quote:
                    index += 1
                    raw = text[start:index]
                    _decode_string(raw)
                    tokens.append(_Token("STRING", raw, start, index))
                    break
                if text[index] in "\r\n":
                    raise CompFormatError("Newline in quoted Fusion string")
                index += 1
            else:
                raise CompFormatError("Unterminated Fusion string")
            continue
        number = _NUMBER_RE.match(text, index)
        if number is not None:
            raw = number.group(0)
            value = float(raw)
            if not math.isfinite(value):
                raise CompFormatError("Non-finite Fusion number")
            tokens.append(_Token("NUMBER", raw, index, number.end()))
            index = number.end()
            continue
        identifier = _IDENT_RE.match(text, index)
        if identifier is not None:
            raw = identifier.group(0)
            tokens.append(_Token("IDENT", raw, index, identifier.end()))
            index = identifier.end()
            continue
        if char in "{}[]()=,;":
            tokens.append(_Token(char, char, index, index + 1))
            index += 1
            continue
        raise CompFormatError(f"Unsupported Fusion token at character {index}: {char!r}")
    return tokens


def _matching_delimiters(tokens: Sequence[_Token]) -> dict[int, int]:
    pairs = {"}": "{", "]": "[", ")": "("}
    stack: list[tuple[str, int]] = []
    matching: dict[int, int] = {}
    for index, token in enumerate(tokens):
        if token.kind in "{[(":
            stack.append((token.kind, index))
        elif token.kind in "}])":
            if not stack or stack[-1][0] != pairs[token.kind]:
                raise CompFormatError(f"Unbalanced Fusion delimiter: {token.value}")
            _, start = stack.pop()
            matching[start] = index
            matching[index] = start
    if stack:
        raise CompFormatError("Unterminated Fusion table or index")
    return matching


def _validate_non_executable(tokens: Sequence[_Token]) -> None:
    for index, token in enumerate(tokens):
        if token.kind == "IDENT" and token.value in _FORBIDDEN_KEYWORDS:
            raise CompFormatError(f"Executable Lua keyword is forbidden: {token.value}")
        if token.kind == "(":
            if (
                index == 0
                or tokens[index - 1].kind != "IDENT"
                or tokens[index - 1].value != "ordered"
                or index + 1 >= len(tokens)
                or tokens[index + 1].kind != ")"
            ):
                raise CompFormatError("Only the non-executable ordered() table marker is supported")
        if token.kind == "IDENT" and index + 1 < len(tokens):
            following = tokens[index + 1].kind
            if following == "STRING":
                raise CompFormatError("Lua string-call syntax is forbidden")
            if following == "{" and not token.value[0].isupper():
                raise CompFormatError("Lowercase Lua table-call syntax is forbidden")


def _split_entries(tokens: Sequence[_Token], open_index: int, close_index: int) -> list[tuple[int, int]]:
    entries: list[tuple[int, int]] = []
    start = open_index + 1
    stack: list[str] = []
    pairs = {"}": "{", "]": "[", ")": "("}
    for index in range(open_index + 1, close_index):
        kind = tokens[index].kind
        if kind in "{[(":
            stack.append(kind)
        elif kind in "}])":
            if not stack or stack[-1] != pairs[kind]:
                raise CompFormatError("Unbalanced nested Fusion table")
            stack.pop()
        elif kind in {",", ";"} and not stack:
            if start < index:
                entries.append((start, index))
            start = index + 1
    if stack:
        raise CompFormatError("Incomplete nested Fusion table")
    if start < close_index:
        entries.append((start, close_index))
    return entries


def _parse_named_entry(
    tokens: Sequence[_Token], start: int, end: int
) -> tuple[str, tuple[_Token, ...]]:
    if start >= end:
        raise CompFormatError("Empty Fusion table entry")
    if tokens[start].kind == "IDENT":
        key = tokens[start].value
        equal = start + 1
    elif (
        start + 3 < end
        and tokens[start].kind == "["
        and tokens[start + 1].kind == "STRING"
        and tokens[start + 2].kind == "]"
    ):
        key = _decode_string(tokens[start + 1].value)
        equal = start + 3
    else:
        raise CompFormatError("Fusion named field must use an identifier or quoted key")
    if equal >= end or tokens[equal].kind != "=" or equal + 1 >= end:
        raise CompFormatError(f"Fusion field is incomplete: {key}")
    return key, tuple(tokens[equal + 1 : end])


def _unique_named_field(
    document: _Document, open_index: int, close_index: int, name: str
) -> tuple[_Token, ...]:
    found = _named_field_values(document, open_index, close_index, name)
    if len(found) != 1:
        raise CompFormatError(f"Expected exactly one {name} field, found {len(found)}")
    return found[0]


def _named_field_values(
    document: _Document, open_index: int, close_index: int, name: str
) -> list[tuple[_Token, ...]]:
    found: list[tuple[_Token, ...]] = []
    for start, end in _split_entries(document.tokens, open_index, close_index):
        key, value = _parse_named_entry(document.tokens, start, end)
        if key == name:
            found.append(value)
    return found


def _named_field_entries(
    document: _Document, open_index: int, close_index: int, name: str
) -> list[tuple[int, int, tuple[_Token, ...]]]:
    found: list[tuple[int, int, tuple[_Token, ...]]] = []
    for start, end in _split_entries(document.tokens, open_index, close_index):
        key, value = _parse_named_entry(document.tokens, start, end)
        if key == name:
            found.append((start, end, value))
    return found


def _ordered_table(
    document: _Document, value: Sequence[_Token], label: str
) -> tuple[int, int]:
    if (
        len(value) < 4
        or value[0].kind != "IDENT"
        or value[0].value != "ordered"
        or value[1].kind != "("
        or value[2].kind != ")"
        or value[3].kind != "{"
    ):
        raise CompFormatError(f"{label} must be ordered() table")
    open_index = _index_of(document.tokens, value[3])
    close_index = document.matching[open_index]
    if document.tokens[close_index] is not value[-1]:
        raise CompFormatError(f"{label} ordered() table has trailing tokens")
    return open_index, close_index


def _tools_table(document: _Document, value: Sequence[_Token]) -> tuple[int, int]:
    if value and value[0].kind == "{":
        return _direct_table(document, value, "Tools")
    return _ordered_table(document, value, "Tools")


def _direct_table(
    document: _Document, value: Sequence[_Token], label: str
) -> tuple[int, int]:
    if not value or value[0].kind != "{":
        raise CompFormatError(f"{label} must be a direct table")
    open_index = _index_of(document.tokens, value[0])
    close_index = document.matching[open_index]
    if document.tokens[close_index] is not value[-1]:
        raise CompFormatError(f"{label} table has trailing tokens")
    return open_index, close_index


def _direct_constructor(
    document: _Document, value: Sequence[_Token], kind: str, label: str
) -> tuple[int, int]:
    if len(value) < 2 or value[0].kind != "IDENT" or value[0].value != kind or value[1].kind != "{":
        raise CompFormatError(f"{label} must be {kind} constructor")
    open_index = _index_of(document.tokens, value[1])
    close_index = document.matching[open_index]
    if document.tokens[close_index] is not value[-1]:
        raise CompFormatError(f"{label} constructor has trailing tokens")
    return open_index, close_index


def _parse_keyframes(
    document: _Document, curve_name: str, open_index: int, close_index: int
) -> dict[int | float, _KeyframeRecord]:
    records: dict[int | float, _KeyframeRecord] = {}
    for start, end in _split_entries(document.tokens, open_index, close_index):
        tokens = document.tokens
        if (
            end - start < 6
            or tokens[start].kind != "["
            or tokens[start + 1].kind != "NUMBER"
            or tokens[start + 2].kind != "]"
            or tokens[start + 3].kind != "="
            or tokens[start + 4].kind != "{"
        ):
            raise CompFormatError(f"{curve_name}.KeyFrames has unsupported entry syntax")
        frame_value = _number(tokens[start + 1])
        frame: int | float = int(frame_value) if frame_value.is_integer() else frame_value
        key_open = start + 4
        key_close = document.matching[key_open]
        if key_close != end - 1:
            raise CompFormatError(f"{curve_name}[{frame}] table has trailing tokens")
        fields = _split_entries(tokens, key_open, key_close)
        if not fields or fields[0][1] - fields[0][0] != 1 or tokens[fields[0][0]].kind != "NUMBER":
            raise CompFormatError(f"{curve_name}[{frame}] must start with one Number value")
        value = _number(tokens[fields[0][0]])
        lh: BezierHandle | None = None
        rh: BezierHandle | None = None
        flags: tuple[tuple[str, FlagValue], ...] = ()
        unknown: list[str] = []
        seen: set[str] = set()
        for field_start, field_end in fields[1:]:
            field_name, field_value = _parse_named_entry(tokens, field_start, field_end)
            if field_name in seen:
                raise CompFormatError(f"Duplicate {curve_name}[{frame}].{field_name}")
            seen.add(field_name)
            if field_name == "LH":
                lh = _parse_handle(document, field_value, f"{curve_name}[{frame}].LH")
            elif field_name == "RH":
                rh = _parse_handle(document, field_value, f"{curve_name}[{frame}].RH")
            elif field_name == "Flags":
                flags = _parse_flags(document, field_value, f"{curve_name}[{frame}].Flags")
            else:
                unknown.append(document.text[tokens[field_start].start : tokens[field_end - 1].end])
        if frame in records:
            raise CompFormatError(f"Duplicate {curve_name} keyframe: {frame}")
        records[frame] = _KeyframeRecord(BezierKeyframe(frame, value, flags, lh, rh), tuple(unknown))
    if not records:
        raise CompFormatError(f"{curve_name}.KeyFrames must contain at least one Number keyframe")
    return records


def _parse_handle(document: _Document, value: Sequence[_Token], label: str) -> BezierHandle:
    open_index, close_index = _direct_table(document, value, label)
    fields = _split_entries(document.tokens, open_index, close_index)
    if len(fields) != 2:
        raise CompFormatError(f"{label} must contain absolute time and value")
    numbers: list[float] = []
    for start, end in fields:
        if end - start != 1 or document.tokens[start].kind != "NUMBER":
            raise CompFormatError(f"{label} coordinates must be Number values")
        numbers.append(_number(document.tokens[start]))
    return BezierHandle(numbers[0], numbers[1])


def _parse_flags(
    document: _Document, value: Sequence[_Token], label: str
) -> tuple[tuple[str, FlagValue], ...]:
    open_index, close_index = _direct_table(document, value, label)
    flags: list[tuple[str, FlagValue]] = []
    seen: set[str] = set()
    for start, end in _split_entries(document.tokens, open_index, close_index):
        name, raw = _parse_named_entry(document.tokens, start, end)
        if name in seen:
            raise CompFormatError(f"Duplicate {label}.{name}")
        seen.add(name)
        if len(raw) != 1:
            raise CompFormatError(f"{label}.{name} must be a scalar")
        token = raw[0]
        if token.kind == "NUMBER":
            scalar: FlagValue = _number(token)
        elif token.kind == "STRING":
            scalar = _decode_string(token.value)
        elif token.kind == "IDENT" and token.value in {"true", "false"}:
            scalar = token.value == "true"
        else:
            raise CompFormatError(f"{label}.{name} has unsupported scalar")
        flags.append((name, scalar))
    return tuple(flags)


def _render_keyframes(
    keyframes: Sequence[BezierKeyframe], existing: Mapping[int, _KeyframeRecord]
) -> str:
    replacement_frames = {keyframe.frame for keyframe in keyframes}
    unknown_would_be_lost = sorted(
        frame
        for frame, record in existing.items()
        if record.unknown_fields and frame not in replacement_frames
    )
    if unknown_would_be_lost:
        raise CompFormatError(
            "Replacement would discard unknown fields from removed keyframe(s): "
            + ", ".join(str(frame) for frame in unknown_would_be_lost)
        )
    lines = ["{"]
    for keyframe in keyframes:
        fields = [_format_number(keyframe.value)]
        if keyframe.lh is not None:
            fields.append(
                f"LH = {{ {_format_number(keyframe.lh.time)}, {_format_number(keyframe.lh.value)} }}"
            )
        if keyframe.rh is not None:
            fields.append(
                f"RH = {{ {_format_number(keyframe.rh.time)}, {_format_number(keyframe.rh.value)} }}"
            )
        if keyframe.flags:
            rendered_flags = ", ".join(f"{name} = {_format_scalar(value)}" for name, value in keyframe.flags)
            fields.append(f"Flags = {{ {rendered_flags} }}")
        prior = existing.get(keyframe.frame)
        if prior is not None:
            fields.extend(prior.unknown_fields)
        lines.append(f"\t\t[{keyframe.frame}] = {{ {', '.join(fields)} }},")
    lines.append("\t}")
    return "\n".join(lines)


def _render_new_curve(
    curve_name: str,
    keyframes: Sequence[BezierKeyframe],
    indentation: str,
) -> str:
    child = indentation + "\t"
    key_indent = child + "\t"
    lines = [f"{_render_field_name(curve_name)} = BezierSpline {{", f"{child}KeyFrames = {{"]
    for keyframe in keyframes:
        fields = [_format_number(keyframe.value)]
        if keyframe.lh is not None:
            fields.append(
                f"LH = {{ {_format_number(keyframe.lh.time)}, {_format_number(keyframe.lh.value)} }}"
            )
        if keyframe.rh is not None:
            fields.append(
                f"RH = {{ {_format_number(keyframe.rh.time)}, {_format_number(keyframe.rh.value)} }}"
            )
        if keyframe.flags:
            rendered_flags = ", ".join(
                f"{name} = {_format_scalar(value)}" for name, value in keyframe.flags
            )
            fields.append(f"Flags = {{ {rendered_flags} }}")
        lines.append(f"{key_indent}[{keyframe.frame}] = {{ {', '.join(fields)} }},")
    lines.extend((f"{child}}}", f"{indentation}}}"))
    return "\n".join(lines)


def _render_graph_tools(graph: CompGraph) -> str:
    lines = ["{"]
    curves_by_name = {curve.name: curve for curve in graph.curves}
    stretchers_by_name = {stretcher.name: stretcher for stretcher in graph.stretchers}
    paths_by_name = {path.name: path for path in graph.paths}
    emitted_curves: set[str] = set()
    emitted_stretchers: set[str] = set()
    emitted_paths: set[str] = set()
    for tool in graph.tools:
        constructor = _TOOL_REG_ID_TO_COMP_KIND.get(tool.reg_id, tool.reg_id)
        lines.append(f"\t\t{_render_field_name(tool.name)} = {constructor} {{")
        if tool.external_source is not None:
            source = tool.external_source
            lines.extend(
                (
                    "\t\t\tClips = {",
                    "\t\t\t\tClip {",
                    '\t\t\t\t\tID = "Clip1",',
                    f"\t\t\t\t\tFilename = {json.dumps(source.path, ensure_ascii=False)},",
                    "\t\t\t\t\tLength = 1,",
                    "\t\t\t\t\tLengthSetManually = true,",
                    f"\t\t\t\t\tGlobalStart = {source.global_start},",
                    f"\t\t\t\t\tGlobalEnd = {source.global_end},",
                    "\t\t\t\t\tTrimIn = 0,",
                    "\t\t\t\t\tTrimOut = 0,",
                    "\t\t\t\t\tExtendFirst = true,",
                    "\t\t\t\t\tExtendLast = true,",
                    "\t\t\t\t\tLoop = true,",
                    "\t\t\t\t},",
                    "\t\t\t},",
                )
            )
        lines.append("\t\t\tInputs = {")
        if tool.reg_id == "MediaOut":
            lines.append('\t\t\t\tIndex = Input { Value = "0" },')
        if tool.external_source is not None:
            source = tool.external_source
            hold = source.global_end - source.global_start
            implicit_inputs = (
                ("GlobalIn", source.global_start),
                ("GlobalOut", source.global_end),
                ("ClipTimeStart", 0),
                ("ClipTimeEnd", 0),
                ("HoldFirstFrame", hold),
                ("HoldLastFrame", hold),
                ("Loop", 1),
                ("MissingFrames", 1),
            )
            for input_id, value in implicit_inputs:
                lines.append(
                    f"\t\t\t\t{input_id} = Input {{ Value = {_format_number(value)} }},"
                )
        for graph_input in tool.inputs:
            field = _render_field_name(graph_input.input_id)
            if graph_input.kind == "value":
                lines.append(
                    f"\t\t\t\t{field} = Input {{ Value = {_render_graph_value(graph_input.value)} }},"
                )
            else:
                assert graph_input.source_op is not None and graph_input.source is not None
                lines.append(f"\t\t\t\t{field} = Input {{")
                lines.append(
                    f"\t\t\t\t\tSourceOp = {json.dumps(graph_input.source_op, ensure_ascii=False)},"
                )
                lines.append(
                    f"\t\t\t\t\tSource = {json.dumps(graph_input.source, ensure_ascii=False)},"
                )
                lines.append("\t\t\t\t},")
        lines.append("\t\t\t},")
        lines.append(
            "\t\t\tViewInfo = OperatorInfo { Pos = { "
            f"{_format_number(tool.position.x)}, {_format_number(tool.position.y)}"
            " } },"
        )
        lines.append("\t\t},")
        for graph_input in tool.inputs:
            if graph_input.kind != "source":
                continue
            stretcher = None
            if graph_input.source == "Value":
                curve_name = graph_input.source_op or ""
            elif graph_input.source == "Result":
                stretcher = stretchers_by_name.get(graph_input.source_op or "")
                if stretcher is None or stretcher.name in emitted_stretchers:
                    continue
                rendered_stretcher = _render_new_stretcher(stretcher, "")
                lines.extend(
                    f"\t\t{line}" if line else line
                    for line in rendered_stretcher.splitlines()
                )
                lines[-1] += ","
                emitted_stretchers.add(stretcher.name)
                curve_name = stretcher.curve_name
            elif graph_input.source == "Position":
                path = paths_by_name.get(graph_input.source_op or "")
                if path is None or path.name in emitted_paths:
                    continue
                rendered_path = _render_new_path(path, "")
                lines.extend(
                    f"\t\t{line}" if line else line
                    for line in rendered_path.splitlines()
                )
                lines[-1] += ","
                emitted_paths.add(path.name)
                curve_name = path.curve_name
            else:
                continue
            curve = curves_by_name.get(curve_name)
            if curve is None or curve.name in emitted_curves:
                continue
            rendered = _render_new_curve(curve.name, curve.keyframes, "")
            lines.extend(f"\t\t{line}" if line else line for line in rendered.splitlines())
            lines[-1] += ","
            emitted_curves.add(curve.name)
    if emitted_stretchers != set(stretchers_by_name):
        missing = sorted(set(stretchers_by_name) - emitted_stretchers)
        raise CompFormatError("Generated graph contains unbound KeyStretchers: " + ", ".join(missing))
    if emitted_paths != set(paths_by_name):
        missing = sorted(set(paths_by_name) - emitted_paths)
        raise CompFormatError("Generated graph contains unbound Paths: " + ", ".join(missing))
    if emitted_curves != set(curves_by_name):
        missing = sorted(set(curves_by_name) - emitted_curves)
        raise CompFormatError("Generated graph contains unbound curves: " + ", ".join(missing))
    lines.append("\t}")
    return "\n".join(lines)


def _render_new_path(path: PathModifier, indentation: str) -> str:
    child = indentation + "\t"
    input_indent = child + "\t"
    field_indent = input_indent + "\t"
    point_indent = field_indent + "\t\t"
    lines = [
        f"{_render_field_name(path.name)} = Path {{",
        f'{child}DrawMode = "InsertAndModify",',
        f"{child}CtrlWZoom = false,",
        f"{child}Inputs = {{",
        f"{input_indent}Displacement = Input {{",
        f"{field_indent}SourceOp = {json.dumps(path.curve_name, ensure_ascii=False)},",
        f'{field_indent}Source = "Value",',
        f"{input_indent}}},",
        f"{input_indent}PolyLine = Input {{",
        f"{field_indent}Value = Polyline {{",
        f"{field_indent}\tPoints = {{",
    ]
    for point in path.points:
        fields = [
            f"Linear = {'true' if point.linear else 'false'}",
            f"LockY = {'true' if point.lock_y else 'false'}",
            f"X = {_format_number(point.x)}",
            f"Y = {_format_number(point.y)}",
        ]
        if point.lx is not None and point.ly is not None:
            fields.extend(
                (f"LX = {_format_number(point.lx)}", f"LY = {_format_number(point.ly)}")
            )
        if point.rx is not None and point.ry is not None:
            fields.extend(
                (f"RX = {_format_number(point.rx)}", f"RY = {_format_number(point.ry)}")
            )
        lines.append(f"{point_indent}{{ {', '.join(fields)} }},")
    lines.extend(
        (
            f"{field_indent}\t}},",
            f"{field_indent}}},",
            f"{input_indent}}},",
            f"{child}}},",
            f"{indentation}}}",
        )
    )
    return "\n".join(lines)


def _render_new_stretcher(stretcher: KeyStretcher, indentation: str) -> str:
    child = indentation + "\t"
    input_indent = child + "\t"
    field_indent = input_indent + "\t"
    return "\n".join(
        [
            f"{_render_field_name(stretcher.name)} = KeyStretcherMod {{",
            f"{child}CtrlWZoom = false,",
            f"{child}Inputs = {{",
            f"{input_indent}Keyframes = Input {{",
            f"{field_indent}SourceOp = {json.dumps(stretcher.curve_name, ensure_ascii=False)},",
            f"{field_indent}Source = \"Value\",",
            f"{input_indent}}},",
            f"{input_indent}StretchStart = Input {{ Value = {stretcher.stretch_start}, }},",
            f"{input_indent}StretchEnd = Input {{ Value = {stretcher.stretch_end}, }},",
            f"{child}}},",
            f"{indentation}}}",
        ]
    )


def _render_graph_value(value: Any) -> str:
    checked = _validated_graph_value(value, "graph value")
    if isinstance(checked, StaticPolyline):
        rendered_points = []
        for point in checked.points:
            fields = [
                f"Linear = {'true' if point.linear else 'false'}",
                f"LockY = {'true' if point.lock_y else 'false'}",
                f"X = {_format_number(point.x)}",
                f"Y = {_format_number(point.y)}",
            ]
            if point.lx is not None and point.ly is not None:
                fields.extend(
                    (f"LX = {_format_number(point.lx)}", f"LY = {_format_number(point.ly)}")
                )
            if point.rx is not None and point.ry is not None:
                fields.extend(
                    (f"RX = {_format_number(point.rx)}", f"RY = {_format_number(point.ry)}")
                )
            rendered_points.append("{ " + ", ".join(fields) + " }")
        closed_field = "Closed = true, " if checked.closed else ""
        return (
            "Polyline { "
            + closed_field
            + "Points = { "
            + ", ".join(rendered_points)
            + " } }"
        )
    if isinstance(checked, bool):
        return "true" if checked else "false"
    if isinstance(checked, (int, float)):
        return _format_number(float(checked))
    if isinstance(checked, str):
        return json.dumps(checked, ensure_ascii=False)
    if isinstance(checked, tuple):
        return "{ " + ", ".join(_render_graph_value(item) for item in checked) + " }"
    raise CompFormatError("Unsupported graph value")


def _validated_graph_value(value: Any, label: str) -> Any:
    if isinstance(value, StaticPolyline):
        return value
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        _finite(float(value), label)
        return float(value)
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(
            _validated_graph_value(item, f"{label}[{index}]")
            for index, item in enumerate(value)
        )
    raise CompFormatError(
        f"{label} must be a finite Number, Boolean, String, or nested array"
    )


def _compile_tool_static_value(
    value: Any,
    label: str,
    *,
    reg_id: str,
    input_id: str,
) -> Any:
    if not isinstance(value, Mapping):
        return _validated_graph_value(value, label)
    if reg_id != "PolygonMask" or input_id != "Polyline":
        raise CompFormatError(
            f"{label} mappings are unsupported; static Polyline is only valid "
            "on PolygonMask.Polyline"
        )
    if (
        set(value) != {"$fusion_type", "closed", "points"}
        or value.get("$fusion_type") != "Polyline"
    ):
        raise CompFormatError(
            f"{label} must be the exact static Polyline sentinel with "
            "$fusion_type, closed, and points"
        )
    closed = value["closed"]
    if not isinstance(closed, bool):
        raise CompFormatError(f"{label}.closed must be a boolean")
    raw_points = value["points"]
    if not isinstance(raw_points, list):
        raise CompFormatError(f"{label}.points must be a JSON array")
    allowed_fields = {"x", "y", "lx", "ly", "rx", "ry", "linear", "lock_y"}
    points: list[PolylinePoint] = []
    for index, raw_point in enumerate(raw_points):
        point_label = f"{label}.points[{index}]"
        if not isinstance(raw_point, Mapping):
            raise CompFormatError(f"{point_label} must be an object")
        fields = set(raw_point)
        if not {"x", "y"}.issubset(fields) or not fields.issubset(allowed_fields):
            raise CompFormatError(
                f"{point_label} has unsupported or missing fields"
            )
        points.append(
            PolylinePoint(
                x=raw_point["x"],
                y=raw_point["y"],
                lx=raw_point.get("lx"),
                ly=raw_point.get("ly"),
                rx=raw_point.get("rx"),
                ry=raw_point.get("ry"),
                linear=raw_point.get("linear", True),
                lock_y=raw_point.get("lock_y", True),
            )
        )
    if closed and len({(point.x, point.y) for point in points}) < 3:
        raise CompFormatError(
            f"{label} closed geometry requires at least three distinct points"
        )
    if len(points) > 1 and (points[0].x, points[0].y) == (
        points[-1].x,
        points[-1].y,
    ):
        raise CompFormatError(
            f"{label}.points must not repeat the first point; use closed=true"
        )
    return StaticPolyline(tuple(points), closed=closed)


def _parse_graph_value(
    document: _Document,
    value: Sequence[_Token],
    label: str,
) -> Any:
    if len(value) == 1:
        token = value[0]
        if token.kind == "NUMBER":
            return _number(token)
        if token.kind == "STRING":
            return _decode_string(token.value)
        if token.kind == "IDENT" and token.value in {"true", "false"}:
            return token.value == "true"
        raise CompFormatError(f"{label} contains an unsupported scalar")
    if value and value[0].kind == "{":
        open_index, close_index = _direct_table(document, value, label)
        result = []
        for start, end in _split_entries(document.tokens, open_index, close_index):
            result.append(
                _parse_graph_value(
                    document,
                    document.tokens[start:end],
                    f"{label}[{len(result)}]",
                )
            )
        return tuple(result)
    if value and value[0].kind == "IDENT" and value[0].value == "Number":
        open_index, close_index = _direct_constructor(document, value, "Number", label)
        entries = _split_entries(document.tokens, open_index, close_index)
        if len(entries) != 1:
            raise CompFormatError(f"{label} Number must contain exactly Value")
        field_name, field_value = _parse_named_entry(
            document.tokens,
            entries[0][0],
            entries[0][1],
        )
        if field_name != "Value":
            raise CompFormatError(f"{label} Number must contain exactly Value")
        parsed = _parse_graph_value(document, field_value, f"{label}.Value")
        if not isinstance(parsed, float):
            raise CompFormatError(f"{label} Number.Value must be one finite Number")
        return parsed
    raise CompFormatError(f"{label} contains an unsupported value constructor")


def _parse_merge_apply_mode_value(
    document: _Document,
    value: Sequence[_Token],
    label: str,
) -> str:
    if not value or value[0].kind != "IDENT" or value[0].value != "Text":
        parsed = _parse_graph_value(document, value, label)
        if not isinstance(parsed, str):
            raise CompFormatError(f"{label} must resolve to one String")
        return parsed
    open_index, close_index = _direct_constructor(document, value, "Text", label)
    entries = _split_entries(document.tokens, open_index, close_index)
    if len(entries) != 1:
        raise CompFormatError(f"{label} Text must contain exactly Value")
    field_name, field_value = _parse_named_entry(
        document.tokens,
        entries[0][0],
        entries[0][1],
    )
    if field_name != "Value":
        raise CompFormatError(f"{label} Text must contain exactly Value")
    result = _parse_graph_string(field_value, f"{label}.Value")
    return result


def _parse_filter_fuid_value(
    document: _Document,
    value: Sequence[_Token],
    label: str,
) -> str:
    """Parse only Resolve's single-string Blur/Glow Filter FuID shape."""

    open_index, close_index = _direct_constructor(document, value, "FuID", label)
    entries = _split_entries(document.tokens, open_index, close_index)
    if len(entries) != 1:
        raise CompFormatError(f"{label} FuID must contain exactly one String")
    return _parse_graph_string(
        document.tokens[entries[0][0] : entries[0][1]],
        f"{label}.FuID",
    )


def _is_resolve_disabled_polygon_aux_input(
    document: _Document,
    constructor_kind: str,
    input_id: str,
    fields: Mapping[str, Sequence[_Token]],
    label: str,
) -> bool:
    """Recognize only Resolve 21's disabled, empty PolylineMask.Polyline2."""

    if (
        constructor_kind != "PolylineMask"
        or input_id != "Polyline2"
        or set(fields) != {"Value", "Disabled"}
    ):
        return False
    disabled = _parse_graph_value(
        document,
        fields["Disabled"],
        f"{label}.Disabled",
    )
    if disabled is not True:
        return False
    value = fields["Value"]
    if not value or value[0].kind != "IDENT" or value[0].value != "Polyline":
        return False
    open_index, close_index = _direct_constructor(
        document,
        value,
        "Polyline",
        f"{label}.Value",
    )
    return not _split_entries(document.tokens, open_index, close_index)


def _is_resolve_loader_metadata_input(
    document: _Document,
    input_id: str,
    fields: Mapping[str, Sequence[_Token]],
    label: str,
) -> bool:
    """Recognize only the exact runtime-only Loader bindings Resolve 21 adds.

    Filename and the still range remain part of the semantic graph through the
    Clips table.  These inputs bind the same Loader to Resolve's MediaPool and
    are regenerated with runtime IDs on every import, so they cannot be part
    of a deterministic Motion Spec candidate.
    """

    def fuid_members(value: Sequence[_Token]) -> tuple[str, ...] | None:
        if not value or value[0].kind != "IDENT" or value[0].value != "FuID":
            return None
        open_index, close_index = _direct_constructor(document, value, "FuID", f"{label}.Value")
        result: list[str] = []
        for start, end in _split_entries(document.tokens, open_index, close_index):
            entry = document.tokens[start:end]
            if len(entry) != 1 or entry[0].kind != "STRING":
                return None
            result.append(_decode_string(entry[0].value))
        return tuple(result)

    if input_id == "MediaSource" and set(fields) == {"Value"}:
        return fuid_members(fields["Value"]) == ("MediaPool",)
    if input_id == "AudioTrack" and set(fields) == {"Value"}:
        return fuid_members(fields["Value"]) == ()
    if input_id == "MediaID" and set(fields) == {"Value"}:
        value = fields["Value"]
        if len(value) != 1 or value[0].kind != "STRING":
            return False
        media_id = _decode_string(value[0].value)
        return re.fullmatch(
            r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}",
            media_id,
        ) is not None
    if input_id == "Layer" and set(fields) == {"Value"}:
        value = fields["Value"]
        return len(value) == 1 and value[0].kind == "STRING" and _decode_string(value[0].value) == ""
    if input_id == "DeepOutputMode" and set(fields) == {"Value", "Disabled"}:
        value = _parse_graph_value(document, fields["Value"], f"{label}.Value")
        disabled = _parse_graph_value(document, fields["Disabled"], f"{label}.Disabled")
        return value == 0.0 and disabled is True
    return False


def _parse_graph_string(value: Sequence[_Token], label: str) -> str:
    if len(value) != 1 or value[0].kind != "STRING":
        raise CompFormatError(f"{label} must be one String")
    result = _decode_string(value[0].value)
    _require_exact_name(result, label)
    return result


def _read_restricted_graph_input(
    document: _Document,
    input_id: str,
    raw_input: Sequence[_Token],
    owner: str,
) -> GraphInput:
    input_open, input_close = _direct_constructor(
        document,
        raw_input,
        "Input",
        f"{owner}.{input_id}",
    )
    entries = _split_entries(document.tokens, input_open, input_close)
    fields = {
        field_name: field_value
        for field_name, field_value in (
            _parse_named_entry(document.tokens, field_start, field_end)
            for field_start, field_end in entries
        )
    }
    if len(fields) != len(entries):
        raise CompFormatError(f"{owner}.{input_id} contains duplicate fields")
    if set(fields) == {"Value"}:
        return GraphInput(
            input_id,
            "value",
            value=_parse_graph_value(document, fields["Value"], f"{owner}.{input_id}.Value"),
        )
    if set(fields) == {"SourceOp", "Source"}:
        return GraphInput(
            input_id,
            "source",
            source_op=_parse_graph_string(fields["SourceOp"], f"{owner}.{input_id}.SourceOp"),
            source=_parse_graph_string(fields["Source"], f"{owner}.{input_id}.Source"),
        )
    raise CompFormatError(f"{owner}.{input_id} must contain exactly Value or SourceOp/Source")


def _read_restricted_polyline(
    document: _Document,
    raw_input: Sequence[_Token],
    owner: str,
    *,
    input_id: str = "PolyLine",
) -> StaticPolyline:
    input_open, input_close = _direct_constructor(
        document,
        raw_input,
        "Input",
        f"{owner}.{input_id}",
    )
    input_entries = [
        _parse_named_entry(document.tokens, start, end)
        for start, end in _split_entries(document.tokens, input_open, input_close)
    ]
    if len(input_entries) != 1 or input_entries[0][0] != "Value":
        raise CompFormatError(f"{owner}.{input_id} must contain exactly one Value")
    polyline_open, polyline_close = _direct_constructor(
        document,
        input_entries[0][1],
        "Polyline",
        f"{owner}.{input_id}.Value",
    )
    polyline_entries = [
        _parse_named_entry(document.tokens, start, end)
        for start, end in _split_entries(document.tokens, polyline_open, polyline_close)
    ]
    polyline_fields = {name: value for name, value in polyline_entries}
    if len(polyline_fields) != len(polyline_entries):
        raise CompFormatError(f"{owner}.Polyline contains duplicate fields")
    if set(polyline_fields) not in ({"Points"}, {"Closed", "Points"}):
        raise CompFormatError(
            f"{owner}.Polyline must contain Points and optional Closed"
        )
    closed = False
    if "Closed" in polyline_fields:
        closed_value = _parse_graph_value(
            document,
            polyline_fields["Closed"],
            f"{owner}.Polyline.Closed",
        )
        if not isinstance(closed_value, bool):
            raise CompFormatError(f"{owner}.Polyline.Closed must be Boolean")
        closed = closed_value
    points_open, points_close = _direct_table(
        document,
        polyline_fields["Points"],
        f"{owner}.Polyline.Points",
    )
    result: list[PolylinePoint] = []
    allowed = {"Linear", "LockY", "X", "Y", "LX", "LY", "RX", "RY"}
    for index, (start, end) in enumerate(
        _split_entries(document.tokens, points_open, points_close)
    ):
        point_open, point_close = _direct_table(
            document,
            document.tokens[start:end],
            f"{owner}.Polyline.Points[{index}]",
        )
        entries = [
            _parse_named_entry(document.tokens, field_start, field_end)
            for field_start, field_end in _split_entries(
                document.tokens,
                point_open,
                point_close,
            )
        ]
        fields = {name: value for name, value in entries}
        if len(fields) != len(entries):
            raise CompFormatError(f"{owner}.Polyline.Points[{index}] has duplicate fields")
        if not {"X", "Y"}.issubset(fields) or not set(fields).issubset(allowed):
            raise CompFormatError(
                f"{owner}.Polyline.Points[{index}] has unsupported or missing fields"
            )

        def number(field: str) -> float | None:
            raw = fields.get(field)
            if raw is None:
                return None
            value = _parse_graph_value(
                document,
                raw,
                f"{owner}.Polyline.Points[{index}].{field}",
            )
            if isinstance(value, bool) or not isinstance(value, float):
                raise CompFormatError(f"{owner}.Polyline.Points[{index}].{field} must be Number")
            return value

        def boolean(field: str, default: bool) -> bool:
            raw = fields.get(field)
            if raw is None:
                return default
            value = _parse_graph_value(
                document,
                raw,
                f"{owner}.Polyline.Points[{index}].{field}",
            )
            if not isinstance(value, bool):
                raise CompFormatError(f"{owner}.Polyline.Points[{index}].{field} must be Boolean")
            return value

        x = number("X")
        y = number("Y")
        assert x is not None and y is not None
        result.append(
            PolylinePoint(
                x=x,
                y=y,
                lx=number("LX"),
                ly=number("LY"),
                rx=number("RX"),
                ry=number("RY"),
                linear=boolean("Linear", True),
                lock_y=boolean("LockY", True),
            )
        )
    if len(result) < 2:
        raise CompFormatError(f"{owner}.Polyline requires at least two points")
    return StaticPolyline(tuple(result), closed=closed)


def _root_tools_values(document: _Document) -> tuple[_Token, ...]:
    root_open, root_close = _root_table(document.tokens, document.matching)
    return _unique_named_field(document, root_open, root_close, "Tools")


def _new_graph_curve_name(
    snapshot: CompSnapshot,
    target: str,
    keyframes: Sequence[BezierKeyframe],
) -> str:
    payload = {
        "snapshot": snapshot.content_sha256,
        "target": target,
        "keys": [
            {
                "frame": key.frame,
                "value": _format_number(key.value),
                "lh": None
                if key.lh is None
                else [_format_number(key.lh.time), _format_number(key.lh.value)],
                "rh": None
                if key.rh is None
                else [_format_number(key.rh.time), _format_number(key.rh.value)],
                "flags": [[name, _format_scalar(value)] for name, value in key.flags],
            }
            for key in keyframes
        ],
    }
    digest = _sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return f"FreelandBezier_{digest[:20]}"


def _render_field_name(name: str) -> str:
    if _IDENT_RE.fullmatch(name):
        return name
    return f"[{json.dumps(name, ensure_ascii=False)}]"


def _validated_keyframes(keyframes: Sequence[BezierKeyframe]) -> tuple[BezierKeyframe, ...]:
    if isinstance(keyframes, (str, bytes)):
        raise CompFormatError("Bezier keyframes must be a sequence of BezierKeyframe")
    checked: list[BezierKeyframe] = []
    seen: set[int] = set()
    for keyframe in keyframes:
        if not isinstance(keyframe, BezierKeyframe):
            raise CompFormatError("Bezier replacement contains a non-BezierKeyframe value")
        # Re-run validation even for forged/deserialized dataclass instances.
        keyframe.__post_init__()
        if not isinstance(keyframe.frame, int):
            raise CompFormatError(
                "Generated Bezier keyframe frame must be an integer; fractional frames are readback-only"
            )
        if keyframe.frame in seen:
            raise CompFormatError(f"Duplicate replacement keyframe: {keyframe.frame}")
        seen.add(keyframe.frame)
        checked.append(keyframe)
    if not checked:
        raise CompFormatError("Bezier replacement must contain at least one keyframe")
    return tuple(sorted(checked, key=lambda keyframe: keyframe.frame))


def _content_bound_curve_name(
    document: _Document,
    target: str,
    original_value: float,
    keyframes: Sequence[BezierKeyframe],
) -> str:
    payload = {
        "source": _sha256(_normalize_tokens(document.tokens)),
        "target": target,
        "original_value": _format_number(original_value),
        "keyframes": [
            {
                "frame": keyframe.frame,
                "value": _format_number(keyframe.value),
                "flags": [
                    [name, _format_scalar(value)] for name, value in keyframe.flags
                ],
                "lh": None
                if keyframe.lh is None
                else [
                    _format_number(keyframe.lh.time),
                    _format_number(keyframe.lh.value),
                ],
                "rh": None
                if keyframe.rh is None
                else [
                    _format_number(keyframe.rh.time),
                    _format_number(keyframe.rh.value),
                ],
            }
            for keyframe in keyframes
        ],
    }
    digest = _sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return f"FreelandBezier_{digest[:20]}"


def _validated_structural_changes(
    changes: Iterable[StaticNumberBezierChange],
) -> tuple[StaticNumberBezierChange, ...]:
    result: list[StaticNumberBezierChange] = []
    targets: set[str] = set()
    curves: set[str] = set()
    for change in changes:
        if not isinstance(change, StaticNumberBezierChange):
            raise CompFormatError(
                "expected_structural_changes must contain StaticNumberBezierChange"
            )
        _split_target(change.target)
        _require_exact_name(change.curve_name, "structural curve name")
        _finite(change.original_value, "structural original value")
        if change.target in targets:
            raise CompFormatError(f"Duplicate structural target: {change.target}")
        if change.curve_name in curves:
            raise CompFormatError(f"Duplicate structural curve name: {change.curve_name}")
        targets.add(change.target)
        curves.add(change.curve_name)
        result.append(change)
    return tuple(sorted(result, key=lambda change: (change.target, change.curve_name)))


def _validated_static_input_changes(
    changes: Iterable[StaticInputChange],
) -> tuple[StaticInputChange, ...]:
    result: list[StaticInputChange] = []
    targets: set[str] = set()
    for change in changes:
        if not isinstance(change, StaticInputChange):
            raise CompFormatError(
                "expected_static_input_changes must contain StaticInputChange"
            )
        change.__post_init__()
        if change.target in targets:
            raise CompFormatError(f"Duplicate static Input target: {change.target}")
        targets.add(change.target)
        result.append(change)
    return tuple(sorted(result, key=lambda change: change.target))


def _root_table(
    tokens: Sequence[_Token], matching: Mapping[int, int]
) -> tuple[int, int]:
    if tokens and tokens[0].kind == "{" and matching.get(0) == len(tokens) - 1:
        return 0, len(tokens) - 1
    if (
        len(tokens) >= 3
        and tokens[0].kind == "IDENT"
        and tokens[0].value == "Composition"
        and tokens[1].kind == "{"
        and matching.get(1) == len(tokens) - 1
    ):
        return 1, len(tokens) - 1
    raise CompFormatError("Fusion Comp must be one bare table or Composition table")


def _normalize_tokens(tokens: Sequence[_Token]) -> str:
    return "|".join(_token_signature(token) for token in tokens)


def _normalized_token_signatures(text: str) -> tuple[str, ...]:
    return tuple(_token_signature(token) for token in _parse_document(text).tokens)


def _roundtrip_token_signatures(text: str) -> tuple[str, ...]:
    signatures: list[str] = []
    for token in _parse_document(text).tokens:
        if token.kind in {",", ";"}:
            continue
        if token.kind == "NUMBER":
            rendered = _format_number(round(_number(token), 12))
            signatures.append(f"NUMBER:{len(rendered)}:{rendered}")
        else:
            signatures.append(_token_signature(token))
    return tuple(signatures)


def _token_signature(token: _Token) -> str:
    if token.kind == "NUMBER":
        rendered = _format_number(_number(token))
    elif token.kind == "STRING":
        rendered = json.dumps(_decode_string(token.value), ensure_ascii=False)
    else:
        rendered = token.value
    return f"{token.kind}:{len(rendered)}:{rendered}"


def _assert_snapshot_integrity(snapshot: CompSnapshot) -> None:
    if _sha256(snapshot.text) != snapshot.content_sha256:
        raise CompFormatError("CompSnapshot content hash mismatch")
    scan = scan_comp_text(snapshot.text)
    if scan.normalized_sha256 != snapshot.normalized_sha256:
        raise CompFormatError("CompSnapshot normalized hash mismatch")
    expected_name = _artifact_name(
        snapshot.source_comp_name, snapshot.request_id, "snapshot", snapshot.content_sha256
    )
    if snapshot.snapshot_name != expected_name:
        raise CompFormatError("CompSnapshot exact name mismatch")


def _assert_candidate_integrity(snapshot: CompSnapshot, candidate: CompCandidate) -> None:
    if candidate.source_snapshot_name != snapshot.snapshot_name:
        raise CompFormatError("CompCandidate references a different snapshot name")
    if candidate.source_content_sha256 != snapshot.content_sha256:
        raise CompFormatError("CompCandidate references a different snapshot hash")
    if candidate.request_id != snapshot.request_id:
        raise CompFormatError("CompCandidate request id mismatch")
    if _sha256(candidate.text) != candidate.content_sha256:
        raise CompFormatError("CompCandidate content hash mismatch")
    scan = scan_comp_text(candidate.text)
    if scan.normalized_sha256 != candidate.normalized_sha256:
        raise CompFormatError("CompCandidate normalized hash mismatch")
    expected_name = _artifact_name(
        snapshot.source_comp_name, snapshot.request_id, "candidate", candidate.content_sha256
    )
    if candidate.candidate_name != expected_name:
        raise CompFormatError("CompCandidate exact name mismatch")


def _artifact_name(source: str, request_id: str, role: str, digest: str) -> str:
    _require_exact_name(source, "source Comp name")
    if not _REQUEST_ID_RE.fullmatch(request_id):
        raise CompFormatError("request_id must be 1-64 ASCII letters, digits, dot, underscore or hyphen")
    name = f"{source}__freeland_{role}__{request_id}__{digest[:12]}"
    if len(name) > 255:
        raise CompFormatError("Generated exact Fusion Comp artifact name exceeds 255 characters")
    return name


def _exact_names(values: Iterable[str], label: str) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        _require_exact_name(value, label)
        if value in seen:
            raise CompFormatError(f"Duplicate {label}: {value}")
        seen.add(value)
        result.append(value)
    return tuple(sorted(result))


def _require_exact_name(value: str, label: str) -> None:
    if not isinstance(value, str) or not value or value != value.strip():
        raise CompFormatError(f"{label} must be a non-empty exact string without edge whitespace")
    if any(ord(char) < 32 or char in "/\\" for char in value):
        raise CompFormatError(f"{label} contains a forbidden control or path character")


def _decode_string(raw: str) -> str:
    try:
        value = ast.literal_eval(raw)
    except (SyntaxError, ValueError) as exc:
        raise CompFormatError("Unsupported Fusion string escape") from exc
    if not isinstance(value, str):
        raise CompFormatError("Fusion string token did not decode to text")
    return value


def _number(token: _Token) -> float:
    value = float(token.value)
    _finite(value, "Fusion number")
    return value


def _format_number(value: float) -> str:
    numeric = float(value)
    _finite(numeric, "Fusion number")
    if numeric == 0:
        return "0"
    if numeric.is_integer() and abs(numeric) < 1e16:
        return str(int(numeric))
    return format(numeric, ".17g")


def _format_scalar(value: FlagValue) -> str:
    _validate_scalar(value, "Fusion scalar")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return _format_number(value)


def _validate_scalar(value: FlagValue, label: str) -> None:
    if isinstance(value, bool) or isinstance(value, str):
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        _finite(value, label)
        return
    raise CompFormatError(f"{label} must be bool, finite Number, or string")


def _finite(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise CompFormatError(f"{label} must be a finite Number")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _index_of(tokens: Sequence[_Token], token: _Token) -> int:
    # Token objects are unique by source span. Equality lookup is deterministic.
    for index, candidate in enumerate(tokens):
        if candidate is token:
            return index
    raise CompFormatError("Internal token span mismatch")
