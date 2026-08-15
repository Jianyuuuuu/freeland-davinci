from __future__ import annotations

import json
import uuid
from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveSupervisor
from freeland_davinci.services.fusion import FusionService


def _target(
    timeline_name: str | None,
    item_index: int | None,
    comp_index: int | None,
    comp_name: str | None,
) -> dict[str, Any]:
    return {
        "timeline_name": timeline_name,
        "track_type": "video",
        "track_index": 1,
        "item_index": item_index,
        "comp_index": comp_index,
        "comp_name": comp_name,
    }


def _json(value: str, field: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise DavinciError(
            ErrorCode.INVALID_ARGUMENT,
            f"{field} must be valid JSON",
            {"position": exc.pos, "reason": exc.msg},
        ) from exc


def _service() -> tuple[Any, FusionService]:
    ctx = get_context()
    return ctx, FusionService(ctx.adapter)


def register(
    app: typer.Typer,
    tool_app: typer.Typer,
    output_app: typer.Typer,
    link_app: typer.Typer,
    modifier_app: typer.Typer,
    keyframe_app: typer.Typer,
    spline_app: typer.Typer,
    stretcher_app: typer.Typer,
    animation_app: typer.Typer,
) -> None:
    @app.command("capabilities")
    def capabilities(
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        request_id: str | None = typer.Option(None, "--request-id"),
        timeout_seconds: float = typer.Option(30.0, "--timeout-seconds"),
    ) -> None:
        ctx, service = _service()
        target = _target(timeline_name, item_index, comp_index, comp_name)
        request_id = request_id or f"capabilities-{uuid.uuid4().hex[:12]}"
        if ctx.supervise_resolve:
            ctx.run(
                lambda: ResolveSupervisor(default_timeout=timeout_seconds).execute(
                    "fusion.capabilities",
                    target,
                    request_id=request_id,
                ),
                "Fusion capabilities inspected",
            )
            return
        ctx.run(lambda: service.capabilities(**target), "Fusion capabilities inspected")

    @tool_app.command("get")
    def tool_get(
        tool_name: str = typer.Option(..., "--tool"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.tool_get(tool_name, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion tool retrieved")

    @tool_app.command("add")
    def tool_add(
        reg_id: str = typer.Option(..., "--reg-id"),
        tool_name: str = typer.Option(..., "--tool"),
        x: float = typer.Option(0, "--x"),
        y: float = typer.Option(0, "--y"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(
            lambda: service.tool_add(reg_id, tool_name, x, y, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)),
            f"Fusion tool add {'previewed' if dry_run else 'completed'}",
        )

    @tool_app.command("remove")
    def tool_remove(
        tool_name: str = typer.Option(..., "--tool"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.tool_remove(tool_name, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion tool removed")

    @tool_app.command("rename")
    def tool_rename(
        tool_name: str = typer.Option(..., "--tool"),
        new_name: str = typer.Option(..., "--new-name"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.tool_rename(tool_name, new_name, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion tool renamed")

    @tool_app.command("layout-set")
    def tool_layout_set(
        positions: str = typer.Option(..., "--positions", help="JSON object mapping stable Tool names to [x, y] FlowView grid positions"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        parsed = _json(positions, "positions")
        if not isinstance(parsed, dict):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "positions must be a JSON object")
        ctx, service = _service()
        ctx.run(
            lambda: service.tool_layout_set(
                parsed,
                dry_run=dry_run,
                **_target(timeline_name, item_index, comp_index, comp_name),
            ),
            f"Fusion Tool layout {'previewed' if dry_run else 'set'}",
        )

    @output_app.command("list")
    def output_list(
        tool_name: str = typer.Option(..., "--tool"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.output_list(tool_name, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion outputs listed")

    @link_app.command("list")
    def link_list(
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.link_list(**_target(timeline_name, item_index, comp_index, comp_name)), "Fusion links listed")

    @link_app.command("connect")
    def link_connect(
        source: str = typer.Option(..., "--from"),
        destination: str = typer.Option(..., "--to"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.link_connect(source, destination, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion link connected")

    @link_app.command("disconnect")
    def link_disconnect(
        destination: str = typer.Option(..., "--to"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.link_disconnect(destination, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion link disconnected")

    @modifier_app.command("list")
    def modifier_list(
        tool_name: str = typer.Option(..., "--tool"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.modifier_list(tool_name, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion Modifiers listed")

    @modifier_app.command("add")
    def modifier_add(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        modifier_type: str = typer.Option(..., "--type"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.modifier_add(tool_name, input_id, modifier_type, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion Modifier added")

    @modifier_app.command("remove")
    def modifier_remove(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.modifier_remove(tool_name, input_id, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion Modifier removed")

    @keyframe_app.command("list")
    def keyframe_list(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.keyframe_list(tool_name, input_id, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion keyframes listed")

    @keyframe_app.command("get")
    def keyframe_get(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        frame: int = typer.Option(..., "--frame"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.keyframe_get(tool_name, input_id, frame, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion keyframe retrieved")

    @keyframe_app.command("set")
    def keyframe_set(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        keys: str = typer.Option(..., "--keys", help="JSON array of {frame,value}"),
        modifier_type: str | None = typer.Option(None, "--modifier"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.keyframe_set(tool_name, input_id, _json(keys, "--keys"), modifier_type, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion keyframes set")

    @keyframe_app.command("delete")
    def keyframe_delete(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        frame: int = typer.Option(..., "--frame"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.keyframe_delete(tool_name, input_id, frame, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion keyframe deleted")

    @spline_app.command("inspect")
    def spline_inspect(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.spline_inspect(tool_name, input_id, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion spline inspected")

    @spline_app.command("set-key")
    def spline_set_key(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        frame: int = typer.Option(..., "--frame"),
        value: str = typer.Option(..., "--value"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.spline_set_key(tool_name, input_id, frame, _json(value, "--value"), dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion spline key set")

    @spline_app.command("set-handle")
    def spline_set_handle(
        tool_name: str = typer.Option(..., "--tool"),
        input_id: str = typer.Option(..., "--input"),
        frame: int = typer.Option(..., "--frame"),
        side: str = typer.Option(..., "--side"),
        handle: str = typer.Option(..., "--handle"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.spline_set_handle(tool_name, input_id, frame, side, _json(handle, "--handle"), dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "Fusion spline handle set")

    @stretcher_app.command("add")
    def stretcher_add(
        tool_name: str = typer.Option(..., "--tool"), input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"), item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"), dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service(); ctx.run(lambda: service.stretcher_add(tool_name, input_id, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "KeyStretcherMod added")

    @stretcher_app.command("get")
    def stretcher_get(
        tool_name: str = typer.Option(..., "--tool"), input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"), item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service(); ctx.run(lambda: service.stretcher_get(tool_name, input_id, **_target(timeline_name, item_index, comp_index, comp_name)), "KeyStretcherMod retrieved")

    @stretcher_app.command("set")
    def stretcher_set(
        tool_name: str = typer.Option(..., "--tool"), input_id: str = typer.Option(..., "--input"),
        stretch_start: int = typer.Option(..., "--start"), stretch_end: int = typer.Option(..., "--end"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"), item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"), dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service(); ctx.run(lambda: service.stretcher_set(tool_name, input_id, stretch_start, stretch_end, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "KeyStretcherMod set")

    @stretcher_app.command("remove")
    def stretcher_remove(
        tool_name: str = typer.Option(..., "--tool"), input_id: str = typer.Option(..., "--input"),
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"), item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"), comp_name: str | None = typer.Option(None, "--comp-name"), dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        ctx, service = _service(); ctx.run(lambda: service.stretcher_remove(tool_name, input_id, dry_run=dry_run, **_target(timeline_name, item_index, comp_index, comp_name)), "KeyStretcherMod removed")

    @animation_app.command("inspect")
    def animation_inspect(
        timeline_name: str | None = typer.Option(None, "--timeline", "-t"),
        item_index: int | None = typer.Option(None, "--index"),
        comp_index: int | None = typer.Option(None, "--comp-index"),
        comp_name: str | None = typer.Option(None, "--comp-name"),
    ) -> None:
        ctx, service = _service()
        ctx.run(lambda: service.animation_inspect(**_target(timeline_name, item_index, comp_index, comp_name)), "Fusion animation inspected")

    @animation_app.command("anim-curves")
    def animation_anim_curves() -> None:
        ctx, service = _service()
        ctx.run(service.anim_curves_capability, "Fusion Anim Curves capability inspected")
