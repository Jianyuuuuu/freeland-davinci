from __future__ import annotations

from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.color import ColorService

app = typer.Typer(help="Color, Gallery, and Graph commands")
gallery_app = typer.Typer(help="Gallery commands")
group_app = typer.Typer(help="Color group commands")
graph_app = typer.Typer(help="Color node graph commands")
lut_app = typer.Typer(help="Project LUT commands")


@lut_app.command("refresh")
def refresh_lut_list(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without refreshing Resolve's LUT list"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(lambda: service.refresh_lut_list(dry_run=dry_run), f"LUT refresh {'previewed' if dry_run else 'completed'}")


@gallery_app.command("album-list")
def list_albums(
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(lambda: service.album_list(album_type=album_type), "Gallery albums listed")


@gallery_app.command("album-current")
def current_album() -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(service.album_current, "Current gallery album retrieved")


@gallery_app.command("album-create")
def create_album(
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
    name: str | None = typer.Option(None, "--name", help="Optional album name to set after creation"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating the album"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.album_create(album_type=album_type, name=name, dry_run=dry_run),
        f"Gallery album create {'previewed' if dry_run else 'completed'}",
    )


@gallery_app.command("album-rename")
def rename_album(
    name: str,
    new_name: str,
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the album"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.album_rename(name, new_name, album_type=album_type, dry_run=dry_run),
        f"Gallery album rename {'previewed' if dry_run else 'completed'}",
    )


@gallery_app.command("still-list")
def list_stills(
    album_name: str | None = typer.Option(None, "--album", help="Album name; defaults to current still album"),
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(lambda: service.still_list(album_name=album_name, album_type=album_type), "Gallery stills listed")


@gallery_app.command("still-import")
def import_stills(
    file_paths: list[str] = typer.Argument(..., help="Still file paths to import"),
    album_name: str | None = typer.Option(None, "--album", help="Album name; defaults to current still album"),
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing stills"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.still_import(file_paths, album_name=album_name, album_type=album_type, dry_run=dry_run),
        f"Gallery still import {'previewed' if dry_run else 'completed'}",
    )


@gallery_app.command("still-grab")
def grab_still(
    album_name: str | None = typer.Option(None, "--album", help="Album name; defaults to current still album"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current timeline"),
    timecode: str | None = typer.Option(None, "--timecode", help="Set current timeline timecode before grabbing"),
    label: str | None = typer.Option(None, "--label", help="Optional label for the grabbed still"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without grabbing a still"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.still_grab(
            album_name=album_name,
            timeline_name=timeline_name,
            timecode=timecode,
            label=label,
            dry_run=dry_run,
        ),
        f"Gallery still grab {'previewed' if dry_run else 'completed'}",
    )


@gallery_app.command("still-grab-all")
def grab_all_stills(
    frame_source: int = typer.Option(1, "--frame-source", help="Frame source: 1 first frame, 2 middle frame"),
    album_name: str | None = typer.Option(None, "--album", help="Album name; defaults to current still album"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current timeline"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without grabbing stills"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.still_grab_all(
            frame_source=frame_source,
            album_name=album_name,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Gallery still grab all {'previewed' if dry_run else 'completed'}",
    )


@gallery_app.command("still-export")
def export_stills(
    folder_path: str,
    file_prefix: str,
    export_format: str,
    album_name: str | None = typer.Option(None, "--album", help="Album name; defaults to current still album"),
    album_type: str = typer.Option("still", "--type", help="Album type: still or powergrade"),
    still_indices: list[int] | None = typer.Option(None, "--index", help="Still index to export. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting stills"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.still_export(
            folder_path,
            file_prefix,
            export_format,
            album_name=album_name,
            album_type=album_type,
            still_indices=still_indices,
            dry_run=dry_run,
        ),
        f"Gallery still export {'previewed' if dry_run else 'completed'}",
    )


@group_app.command("list")
def list_color_groups() -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(service.color_group_list, "Color groups listed")


@group_app.command("add")
def add_color_group(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding the color group"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(lambda: service.color_group_add(name, dry_run=dry_run), f"Color group add {'previewed' if dry_run else 'completed'}")


@group_app.command("rename")
def rename_color_group(
    name: str,
    new_name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the color group"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.color_group_rename(name, new_name, dry_run=dry_run),
        f"Color group rename {'previewed' if dry_run else 'completed'}",
    )


@group_app.command("delete")
def delete_color_group(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the color group"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.color_group_delete(name, dry_run=dry_run),
        f"Color group delete {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("info")
def graph_info(
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_info(
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current)
        ),
        "Color graph retrieved",
    )


@graph_app.command("lut-get")
def graph_lut_get(
    node_index: int,
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_lut_get(
            node_index,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        "Color graph LUT retrieved",
    )


@graph_app.command("lut-set")
def graph_lut_set(
    node_index: int,
    lut_path: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting the node LUT"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_lut_set(
            node_index,
            lut_path,
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph LUT set {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("cache-get")
def graph_cache_get(
    node_index: int,
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_cache_get(
            node_index,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        "Color graph cache retrieved",
    )


@graph_app.command("cache-set")
def graph_cache_set(
    node_index: int,
    cache_value: int,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting node cache mode"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_cache_set(
            node_index,
            cache_value,
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph cache set {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("label")
def graph_node_label(
    node_index: int,
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_node_label(
            node_index,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        "Color graph node label retrieved",
    )


@graph_app.command("tools")
def graph_node_tools(
    node_index: int,
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_node_tools(
            node_index,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        "Color graph node tools retrieved",
    )


@graph_app.command("node-enable")
def graph_node_enable(
    node_index: int,
    enabled: bool = typer.Option(True, "--enabled/--disabled", help="Target node enabled state"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing node state"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_node_enabled_set(
            node_index,
            enabled,
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph node enable {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("apply-grade")
def graph_apply_grade(
    path: str,
    grade_mode: int = typer.Option(0, "--grade-mode", help="0 no keyframes, 1 source timecode, 2 start frames"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying the DRX grade"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_apply_grade_from_drx(
            path,
            grade_mode,
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph grade apply {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("apply-arri-cdl-lut")
def graph_apply_arri_cdl_lut(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying ARRI CDL and LUT"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_apply_arri_cdl_lut(
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph ARRI CDL/LUT apply {'previewed' if dry_run else 'completed'}",
    )


@graph_app.command("reset-all-grades")
def graph_reset_all_grades(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without resetting grades"),
    source: str = typer.Option("item", "--source", help="Graph source: item, timeline, group-pre, or group-post"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    group_name: str | None = typer.Option(None, "--group", help="Color group name for group graph sources"),
    layer_index: int | None = typer.Option(None, "--layer", help="Timeline item node stack layer, 1-based"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ColorService(ctx.adapter)
    ctx.run(
        lambda: service.graph_reset_all_grades(
            dry_run=dry_run,
            **_target_options(source, timeline_name, group_name, layer_index, track_type, track_index, item_index, name, item_id, current),
        ),
        f"Color graph reset grades {'previewed' if dry_run else 'completed'}",
    )


def _target_options(
    source: str,
    timeline_name: str | None,
    group_name: str | None,
    layer_index: int | None,
    track_type: str,
    track_index: int,
    item_index: int | None,
    name: str | None,
    item_id: str | None,
    current: bool,
) -> dict[str, Any]:
    return {
        "source": source,
        "timeline_name": timeline_name,
        "group_name": group_name,
        "layer_index": layer_index,
        "track_type": track_type,
        "track_index": track_index,
        "item_index": item_index,
        "name": name,
        "item_id": item_id,
        "current": current,
    }


app.add_typer(lut_app, name="lut")
app.add_typer(gallery_app, name="gallery")
app.add_typer(group_app, name="group")
app.add_typer(graph_app, name="graph")
