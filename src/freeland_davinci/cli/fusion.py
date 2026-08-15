import json
import uuid

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.fusion_evidence import plan_probe_evidence_output, persist_probe_evidence
from freeland_davinci.fusion_probe import PROBE_DEFINITIONS, probe_plan
from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveSupervisor
from freeland_davinci.services.fusion import FusionService

app = typer.Typer(help="Fusion composition commands")
comp_app = typer.Typer(help="Timeline item Fusion composition commands")
tool_app = typer.Typer(help="Fusion tool inspection commands")
input_app = typer.Typer(help="Fusion input inspection and mutation commands")
output_app = typer.Typer(help="Fusion output inspection commands")
link_app = typer.Typer(help="Fusion link inspection and mutation commands")
modifier_app = typer.Typer(help="Fusion Modifier commands")
keyframe_app = typer.Typer(help="Sparse Fusion keyframe commands")
spline_app = typer.Typer(help="Native Fusion spline commands")
stretcher_app = typer.Typer(help="Fusion KeyStretcherMod commands")
animation_app = typer.Typer(help="Fusion animation inspection commands")
probe_app = typer.Typer(help="Isolated, version-bound Fusion capability probes")


@probe_app.command("list")
def list_probes() -> None:
    ctx = get_context()
    ctx.run(
        lambda: {
            "operation": "fusion.probe.list",
            "probes": probe_plan(sorted(PROBE_DEFINITIONS)),
            "mutation_performed": False,
        },
        "Fusion probes listed",
    )


@probe_app.command("preflight")
def probe_preflight(
    project_name: str = typer.Option(..., "--project", help="Exact isolated project name"),
    timeline_name: str = typer.Option(..., "--timeline", help="Exact isolated timeline name"),
    probe_ids: list[str] = typer.Option(..., "--probe", help="Allowlisted probe id; repeat as needed"),
    request_id: str | None = typer.Option(None, "--request-id"),
    timeout_seconds: float = typer.Option(60.0, "--timeout-seconds"),
    settle_seconds: float = typer.Option(0.5, "--settle-seconds"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    item_id: str | None = typer.Option(None, "--item-id"),
    comp_index: int | None = typer.Option(None, "--comp-index"),
    comp_name: str | None = typer.Option(None, "--comp-name"),
    render_output_dir: str | None = typer.Option(
        None,
        "--render-output-dir",
        help="Existing evidence directory required by hero-candidate-render",
    ),
) -> None:
    ctx = get_context()
    request_id = request_id or f"probe-{uuid.uuid4().hex[:12]}"
    payload = {
        "project_name": project_name,
        "timeline_name": timeline_name,
        "track_type": "video",
        "track_index": track_index,
        "item_index": item_index,
        "item_id": item_id,
        "comp_index": comp_index,
        "comp_name": comp_name,
        "probe_ids": probe_ids,
        "request_id": request_id,
        "timeout_seconds": timeout_seconds,
        "settle_seconds": settle_seconds,
        "render_output_dir": render_output_dir,
    }
    if ctx.supervise_resolve:
        ctx.run(
            lambda: ResolveSupervisor(default_timeout=timeout_seconds).execute(
                "fusion.probe.preflight",
                payload,
                request_id=request_id,
            ),
            "Fusion probe preflight completed",
        )
        return
    ctx.run(
        lambda: FusionService(ctx.adapter).probe_preflight(**payload),
        "Fusion probe preflight completed",
    )


@probe_app.command("run")
def run_probes(
    project_name: str = typer.Option(..., "--project", help="Exact isolated project name"),
    timeline_name: str = typer.Option(..., "--timeline", help="Exact isolated timeline name"),
    probe_ids: list[str] = typer.Option(..., "--probe", help="Allowlisted probe id; repeat as needed"),
    allow_mutation: bool = typer.Option(
        False,
        "--allow-mutation",
        help="Explicitly permit serial writes in the isolated probe target",
    ),
    request_id: str | None = typer.Option(None, "--request-id"),
    timeout_seconds: float = typer.Option(120.0, "--timeout-seconds"),
    settle_seconds: float = typer.Option(0.5, "--settle-seconds"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    item_id: str | None = typer.Option(None, "--item-id"),
    comp_index: int | None = typer.Option(None, "--comp-index"),
    comp_name: str | None = typer.Option(None, "--comp-name"),
    render_output_dir: str | None = typer.Option(
        None,
        "--render-output-dir",
        help="Existing evidence directory required by hero-candidate-render",
    ),
    evidence_output_dir: str | None = typer.Option(
        None,
        "--evidence-output-dir",
        help="Existing non-symlink directory for atomic, no-overwrite evidence JSON files",
    ),
) -> None:
    ctx = get_context()
    request_id = request_id or f"probe-{uuid.uuid4().hex[:12]}"
    payload = {
        "project_name": project_name,
        "timeline_name": timeline_name,
        "track_type": "video",
        "track_index": track_index,
        "item_index": item_index,
        "item_id": item_id,
        "comp_index": comp_index,
        "comp_name": comp_name,
        "probe_ids": probe_ids,
        "request_id": request_id,
        "timeout_seconds": timeout_seconds,
        "settle_seconds": settle_seconds,
        "allow_mutation": allow_mutation,
        "render_output_dir": render_output_dir,
    }

    def execute() -> dict:
        evidence_plan = None
        if evidence_output_dir is not None:
            if not allow_mutation:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "--evidence-output-dir requires --allow-mutation",
                )
            evidence_plan = plan_probe_evidence_output(
                evidence_output_dir,
                request_id=request_id,
                probe_ids=probe_ids,
            )
        if ctx.supervise_resolve:
            result = ResolveSupervisor(default_timeout=timeout_seconds).execute(
                "fusion.probe.run",
                payload,
                request_id=request_id,
            )
        else:
            result = FusionService(ctx.adapter).probe_run(**payload)
        return persist_probe_evidence(result, evidence_plan) if evidence_plan else result

    if ctx.supervise_resolve:
        ctx.run(
            execute,
            "Fusion probes evaluated",
        )
        return
    ctx.run(
        execute,
        "Fusion probes evaluated",
    )


@comp_app.command("list")
def list_comps(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_list(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Fusion compositions listed",
    )


@comp_app.command("current")
def current_comp(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_current(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Fusion current composition metadata retrieved",
    )


@comp_app.command("create")
def create_comp(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating a Fusion composition"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_create(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition create {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("range-get")
def get_comp_range(
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    name: str | None = typer.Option(None, "--name"),
    item_id: str | None = typer.Option(None, "--item-id"),
    current: bool = typer.Option(False, "--current"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_range_get(
            comp_index=comp_index,
            comp_name=comp_name,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        "Fusion composition range retrieved",
    )


@comp_app.command("range-set")
def set_comp_range(
    start_frame: int = typer.Argument(..., help="Inclusive Fusion global/render start frame"),
    end_frame: int = typer.Argument(..., help="Inclusive Fusion global/render end frame"),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    name: str | None = typer.Option(None, "--name"),
    item_id: str | None = typer.Option(None, "--item-id"),
    current: bool = typer.Option(False, "--current"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_range_set(
            start_frame,
            end_frame,
            comp_index=comp_index,
            comp_name=comp_name,
            dry_run=dry_run,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Fusion composition range set {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("frame-format-set")
def set_comp_frame_format(
    width: int = typer.Argument(..., help="Explicit Fusion raster width"),
    height: int = typer.Argument(..., help="Explicit Fusion raster height"),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    name: str | None = typer.Option(None, "--name"),
    item_id: str | None = typer.Option(None, "--item-id"),
    current: bool = typer.Option(False, "--current"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_frame_format_set(
            width,
            height,
            comp_index=comp_index,
            comp_name=comp_name,
            dry_run=dry_run,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Fusion composition frame format {'previewed' if dry_run else 'updated'}",
    )


@comp_app.command("rename")
def rename_comp(
    old_name: str,
    new_name: str,
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the Fusion composition"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_rename(
            old_name,
            new_name,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition rename {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("delete")
def delete_comp(
    comp_name: str = typer.Argument(..., help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the Fusion composition"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_delete(
            comp_name,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition delete {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("load")
def load_comp(
    comp_name: str = typer.Argument(..., help="Exact Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    name: str | None = typer.Option(None, "--name"),
    item_id: str | None = typer.Option(None, "--item-id"),
    current: bool = typer.Option(False, "--current"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_load(
            comp_name,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition load {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("import")
def import_comp(
    file_path: str,
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing a Fusion composition"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_import(
            file_path,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition import {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("export")
def export_comp(
    file_path: str,
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting a Fusion composition"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_export(
            file_path,
            comp_index=comp_index,
            comp_name=comp_name,
            overwrite=overwrite,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Fusion composition export {'previewed' if dry_run else 'completed'}",
    )


@comp_app.command("quick-look")
def quick_look_comp(
    output_dir: str = typer.Argument(..., help="Existing directory for validated PNG review frames"),
    frames: list[int] = typer.Option(..., "--frame", help="Clip-local frame; repeat for multiple frames"),
    prefix: str = typer.Option("quick-look", "--prefix", help="Plain output filename prefix"),
    settle_seconds: float = typer.Option(0.25, "--settle-seconds"),
    ocr_expect: list[str] | None = typer.Option(
        None,
        "--ocr-expect",
        help="Optional expected text; repeat as needed. The invoking Agent chooses if and how OCR runs.",
    ),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type"),
    track_index: int = typer.Option(1, "--track-index"),
    item_index: int | None = typer.Option(None, "--index"),
    name: str | None = typer.Option(None, "--name"),
    item_id: str | None = typer.Option(None, "--item-id"),
    current: bool = typer.Option(False, "--current"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    ctx = get_context()
    service = FusionService(ctx.adapter)
    ctx.run(
        lambda: service.comp_quick_look(
            output_dir,
            frames,
            prefix=prefix,
            settle_seconds=settle_seconds,
            ocr_expectations=[
                {"id": f"text-{index + 1}", "text": text, "mode": "contains", "required": False}
                for index, text in enumerate(ocr_expect or [])
            ],
            comp_index=comp_index,
            comp_name=comp_name,
            dry_run=dry_run,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Fusion composition quick-look {'previewed' if dry_run else 'exported'}",
    )


def _fusion_target(
    timeline_name: str | None,
    track_type: str,
    track_index: int,
    item_index: int | None,
    name: str | None,
    item_id: str | None,
    current: bool,
) -> dict:
    return {
        "timeline_name": timeline_name,
        "track_type": track_type,
        "track_index": track_index,
        "item_index": item_index,
        "name": name,
        "item_id": item_id,
        "current": current,
    }


def _parse_json_value(value: str):
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            "--value must be valid JSON",
            {"position": exc.pos, "reason": exc.msg},
        ) from exc


@tool_app.command("list")
def list_tools(
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with item selectors"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with item selectors"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    ctx.run(
        lambda: FusionService(ctx.adapter).tool_list(
            comp_index=comp_index,
            comp_name=comp_name,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        "Fusion tools listed",
    )


@input_app.command("list")
def list_inputs(
    tool_name: str = typer.Option(..., "--tool", help="Stable Fusion tool instance name"),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with item selectors"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with item selectors"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    ctx.run(
        lambda: FusionService(ctx.adapter).input_list(
            tool_name,
            comp_index=comp_index,
            comp_name=comp_name,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        "Fusion inputs listed",
    )


@input_app.command("get")
def get_input(
    tool_name: str = typer.Option(..., "--tool", help="Stable Fusion tool instance name"),
    input_id: str = typer.Option(..., "--input", help="Stable Fusion input ID"),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with item selectors"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with item selectors"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    ctx.run(
        lambda: FusionService(ctx.adapter).input_get(
            tool_name,
            input_id,
            comp_index=comp_index,
            comp_name=comp_name,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        "Fusion input retrieved",
    )


@input_app.command("set")
def set_input(
    tool_name: str = typer.Option(..., "--tool", help="Stable Fusion tool instance name"),
    input_id: str = typer.Option(..., "--input", help="Stable Fusion input ID"),
    value: str = typer.Option(..., "--value", help="New value encoded as JSON"),
    comp_index: int | None = typer.Option(None, "--comp-index", help="Fusion composition index, 1-based"),
    comp_name: str | None = typer.Option(None, "--comp-name", help="Fusion composition name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with item selectors"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with item selectors"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without writing the Fusion input"),
) -> None:
    ctx = get_context()
    ctx.run(
        lambda: FusionService(ctx.adapter).input_set(
            tool_name,
            input_id,
            _parse_json_value(value),
            comp_index=comp_index,
            comp_name=comp_name,
            dry_run=dry_run,
            **_fusion_target(timeline_name, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Fusion input {'previewed' if dry_run else 'updated'}",
    )


def _text_target(timeline_name: str | None, track_type: str, track_index: int, item_index: int | None) -> dict:
    return {"timeline_name": timeline_name, "track_type": track_type, "track_index": track_index, "item_index": item_index}


@comp_app.command("text-get")
def text_get(comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"), timeline_name: str | None = typer.Option(None, "--timeline", "-t"), track_type: str = typer.Option("video", "--track-type"), track_index: int = typer.Option(1, "--track-index"), item_index: int | None = typer.Option(None, "--index")) -> None:
    ctx = get_context()
    ctx.run(lambda: FusionService(ctx.adapter).text_get(comp_index=comp_index, comp_name=comp_name, **_text_target(timeline_name, track_type, track_index, item_index)), "Text+ parameters retrieved")


@comp_app.command("text-set")
def text_set(text: str | None = typer.Option(None, "--text"), font: str | None = typer.Option(None, "--font"), style: str | None = typer.Option(None, "--style"), size: float | None = typer.Option(None, "--size"), comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"), timeline_name: str | None = typer.Option(None, "--timeline", "-t"), track_type: str = typer.Option("video", "--track-type"), track_index: int = typer.Option(1, "--track-index"), item_index: int | None = typer.Option(None, "--index"), dry_run: bool = typer.Option(False, "--dry-run")) -> None:
    ctx = get_context()
    ctx.run(lambda: FusionService(ctx.adapter).text_set(text=text, font=font, style=style, size=size, comp_index=comp_index, comp_name=comp_name, dry_run=dry_run, **_text_target(timeline_name, track_type, track_index, item_index)), f"Text+ parameters {'previewed' if dry_run else 'updated'}")


@comp_app.command("text-apply-all")
def text_apply_all(text: str | None = typer.Option(None, "--text"), font: str | None = typer.Option(None, "--font"), style: str | None = typer.Option(None, "--style"), size: float | None = typer.Option(None, "--size"), timeline_name: str | None = typer.Option(None, "--timeline", "-t"), dry_run: bool = typer.Option(False, "--dry-run")) -> None:
    ctx = get_context()
    ctx.run(lambda: FusionService(ctx.adapter).text_apply_all(text=text, font=font, style=style, size=size, timeline_name=timeline_name, dry_run=dry_run), f"Text+ batch update {'previewed' if dry_run else 'completed'}")


app.add_typer(comp_app, name="comp")
app.add_typer(tool_app, name="tool")
app.add_typer(input_app, name="input")
app.add_typer(output_app, name="output")
app.add_typer(link_app, name="link")
app.add_typer(modifier_app, name="modifier")
app.add_typer(keyframe_app, name="keyframe")
app.add_typer(spline_app, name="spline")
app.add_typer(stretcher_app, name="stretcher")
app.add_typer(animation_app, name="animation")
app.add_typer(probe_app, name="probe")

from freeland_davinci.cli.fusion_primitives import register as _register_primitives

_register_primitives(
    app,
    tool_app,
    output_app,
    link_app,
    modifier_app,
    keyframe_app,
    spline_app,
    stretcher_app,
    animation_app,
)
