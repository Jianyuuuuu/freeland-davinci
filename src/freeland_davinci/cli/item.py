from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services import ItemService

app = typer.Typer(help="Timeline item commands")
property_app = typer.Typer(help="Timeline item property commands")
transform_app = typer.Typer(help="Timeline item transform commands")
crop_app = typer.Typer(help="Timeline item crop commands")
retime_app = typer.Typer(help="Timeline item retime commands")


@app.command("list")
def list_items(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.list(timeline_name=timeline_name, track_type=track_type, track_index=track_index),
        "Timeline items listed",
    )


@app.command("current")
def current_item(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(lambda: service.current(timeline_name=timeline_name), "Current timeline item retrieved")


@app.command("select")
def select_item(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without moving the playhead"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.select(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            dry_run=dry_run,
        ),
        f"Timeline item select {'previewed' if dry_run else 'completed'}",
    )


@app.command("delete")
def delete_item(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Exact timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Exact timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    ripple: bool = typer.Option(False, "--ripple/--no-ripple", help="Ripple later timeline items"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the item"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.delete(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            ripple=ripple,
            dry_run=dry_run,
        ),
        f"Timeline item delete {'previewed' if dry_run else 'completed'}",
    )


@property_app.command("get")
def get_property(
    property_key: str | None = typer.Argument(None, help="Property key. Omit to return all properties."),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.property_get(
            property_key=property_key,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Timeline item property retrieved",
    )


@property_app.command("set")
def set_property(
    assignment: list[str] = typer.Argument(..., help="Property assignment as KEY=VALUE. May be repeated."),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting properties"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.property_set(
            _parse_assignments(assignment),
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Timeline item property set {'previewed' if dry_run else 'completed'}",
    )


@transform_app.command("get")
def get_transform(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.transform_get(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Timeline item transform retrieved",
    )


@transform_app.command("set")
def set_transform(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    pan: float | None = typer.Option(None, "--pan", help="Resolve Pan property"),
    tilt: float | None = typer.Option(None, "--tilt", help="Resolve Tilt property"),
    zoom_x: float | None = typer.Option(None, "--zoom-x", help="Resolve ZoomX property"),
    zoom_y: float | None = typer.Option(None, "--zoom-y", help="Resolve ZoomY property"),
    zoom_gang: bool | None = typer.Option(None, "--zoom-gang/--no-zoom-gang", help="Resolve ZoomGang property"),
    rotation: float | None = typer.Option(None, "--rotation", help="Resolve RotationAngle property"),
    anchor_point_x: float | None = typer.Option(None, "--anchor-point-x", help="Resolve AnchorPointX property"),
    anchor_point_y: float | None = typer.Option(None, "--anchor-point-y", help="Resolve AnchorPointY property"),
    pitch: float | None = typer.Option(None, "--pitch", help="Resolve Pitch property"),
    yaw: float | None = typer.Option(None, "--yaw", help="Resolve Yaw property"),
    flip_x: bool | None = typer.Option(None, "--flip-x/--no-flip-x", help="Resolve FlipX property"),
    flip_y: bool | None = typer.Option(None, "--flip-y/--no-flip-y", help="Resolve FlipY property"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting properties"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.transform_set(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            pan=pan,
            tilt=tilt,
            zoom_x=zoom_x,
            zoom_y=zoom_y,
            zoom_gang=zoom_gang,
            rotation=rotation,
            anchor_point_x=anchor_point_x,
            anchor_point_y=anchor_point_y,
            pitch=pitch,
            yaw=yaw,
            flip_x=flip_x,
            flip_y=flip_y,
            dry_run=dry_run,
        ),
        f"Timeline item transform set {'previewed' if dry_run else 'completed'}",
    )


@crop_app.command("get")
def get_crop(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.crop_get(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Timeline item crop retrieved",
    )


@crop_app.command("set")
def set_crop(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    left: float | None = typer.Option(None, "--left", help="Resolve CropLeft property"),
    right: float | None = typer.Option(None, "--right", help="Resolve CropRight property"),
    top: float | None = typer.Option(None, "--top", help="Resolve CropTop property"),
    bottom: float | None = typer.Option(None, "--bottom", help="Resolve CropBottom property"),
    softness: float | None = typer.Option(None, "--softness", help="Resolve CropSoftness property"),
    retain: bool | None = typer.Option(None, "--retain/--no-retain", help="Resolve CropRetain property"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting properties"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.crop_set(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            left=left,
            right=right,
            top=top,
            bottom=bottom,
            softness=softness,
            retain=retain,
            dry_run=dry_run,
        ),
        f"Timeline item crop set {'previewed' if dry_run else 'completed'}",
    )


@retime_app.command("get")
def get_retime(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.retime_get(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Timeline item retime retrieved",
    )


@retime_app.command("set")
def set_retime(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type used with --index/--name/--item-id"),
    track_index: int = typer.Option(1, "--track-index", help="Track index used with --index/--name/--item-id"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    process: int | None = typer.Option(None, "--process", help="Resolve RetimeProcess constant value"),
    motion_estimation: int | None = typer.Option(None, "--motion-estimation", help="Resolve MotionEstimation constant value"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting properties"),
) -> None:
    ctx = get_context()
    service = ItemService(ctx.adapter)
    ctx.run(
        lambda: service.retime_set(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            process=process,
            motion_estimation=motion_estimation,
            dry_run=dry_run,
        ),
        f"Timeline item retime set {'previewed' if dry_run else 'completed'}",
    )


def _parse_assignments(assignments: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in assignments:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Timeline item property must use KEY=VALUE format",
                {"property": item},
            )
        key, value = item.split("=", 1)
        parsed[key] = _parse_scalar(value)
    return parsed


def _parse_scalar(value: str) -> Any:
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


app.add_typer(property_app, name="property")
app.add_typer(transform_app, name="transform")
app.add_typer(crop_app, name="crop")
app.add_typer(retime_app, name="retime")
