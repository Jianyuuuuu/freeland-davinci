from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services.clip import ClipService

app = typer.Typer(help="Media pool item commands")
metadata_app = typer.Typer(help="MediaPoolItem metadata commands")
marker_app = typer.Typer(help="MediaPoolItem marker commands")
flag_app = typer.Typer(help="MediaPoolItem flag commands")
color_app = typer.Typer(help="MediaPoolItem clip color commands")
proxy_app = typer.Typer(help="MediaPoolItem proxy and full-resolution media commands")
mark_app = typer.Typer(help="MediaPoolItem mark in/out commands")
clip_matte_app = typer.Typer(help="Clip matte commands")
timeline_matte_app = typer.Typer(help="Timeline matte commands")


@app.command("info")
def info(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.info(media_id), "Clip retrieved")


@app.command("rename")
def rename(
    name: str,
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the clip"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.rename(media_id=media_id, name=name, dry_run=dry_run), f"Clip rename {'previewed' if dry_run else 'completed'}")


@app.command("replace")
def replace(
    path: str = typer.Option(..., "--path", help="Existing media file path"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    preserve_subclip: bool = typer.Option(False, "--preserve-subclip", help="Use ReplaceClipPreserveSubClip"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without replacing the clip media"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.replace(media_id=media_id, path=path, preserve_subclip=preserve_subclip, dry_run=dry_run),
        f"Clip replace {'previewed' if dry_run else 'completed'}",
    )


@app.command("audio-mapping")
def audio_mapping(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.audio_mapping(media_id), "Clip audio mapping retrieved")


@metadata_app.command("get")
def metadata_get(
    key: str | None = typer.Argument(None, help="Metadata key. Omit to return all metadata."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    third_party: bool = typer.Option(False, "--third-party", help="Use third-party metadata APIs"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.metadata_get(media_id=media_id, key=key, third_party=third_party), "Clip metadata retrieved")


@metadata_app.command("set")
def metadata_set(
    assignment: list[str] = typer.Argument(..., help="Metadata assignment as KEY=VALUE. May be repeated."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    third_party: bool = typer.Option(False, "--third-party", help="Use third-party metadata APIs"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting metadata"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.metadata_set(media_id=media_id, metadata=_parse_assignments(assignment), third_party=third_party, dry_run=dry_run),
        f"Clip metadata set {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("list")
def markers_list(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.markers_list(media_id), "Clip markers retrieved")


@marker_app.command("add")
def marker_add(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    frame: float = typer.Option(..., "--frame", help="Marker frame"),
    color: str = typer.Option(..., "--color", help="Resolve marker color"),
    name: str = typer.Option(..., "--name", help="Marker name"),
    note: str = typer.Option("", "--note", help="Marker note"),
    duration: float = typer.Option(1.0, "--duration", help="Marker duration"),
    custom_data: str = typer.Option("", "--custom-data", help="Hidden marker custom data"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding the marker"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.marker_add(
            media_id=media_id,
            frame=frame,
            color=color,
            name=name,
            note=note,
            duration=duration,
            custom_data=custom_data,
            dry_run=dry_run,
        ),
        f"Clip marker add {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("get-by-custom")
def marker_get_by_custom(
    custom_data: str = typer.Option(..., "--custom-data", help="Marker custom data"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.marker_get_by_custom_data(media_id=media_id, custom_data=custom_data), "Clip marker retrieved")


@marker_app.command("custom-get")
def marker_custom_get(
    frame: float = typer.Option(..., "--frame", help="Marker frame"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.marker_custom_data_get(media_id=media_id, frame=frame), "Clip marker custom data retrieved")


@marker_app.command("custom-update")
def marker_custom_update(
    custom_data: str = typer.Option(..., "--custom-data", help="New marker custom data"),
    frame: float = typer.Option(..., "--frame", help="Marker frame"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without updating marker custom data"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.marker_custom_data_update(media_id=media_id, frame=frame, custom_data=custom_data, dry_run=dry_run),
        f"Clip marker custom data {'previewed' if dry_run else 'updated'}",
    )


@marker_app.command("delete-color")
def marker_delete_color(
    color: str = typer.Option(..., "--color", help='Marker color, or "All"'),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting markers"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.marker_delete_by_color(media_id=media_id, color=color, dry_run=dry_run),
        f"Clip marker delete {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("delete-frame")
def marker_delete_frame(
    frame: float = typer.Option(..., "--frame", help="Marker frame"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the marker"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.marker_delete_at_frame(media_id=media_id, frame=frame, dry_run=dry_run),
        f"Clip marker delete {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("delete-custom")
def marker_delete_custom(
    custom_data: str = typer.Option(..., "--custom-data", help="Marker custom data"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the marker"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.marker_delete_by_custom_data(media_id=media_id, custom_data=custom_data, dry_run=dry_run),
        f"Clip marker delete {'previewed' if dry_run else 'completed'}",
    )


@flag_app.command("list")
def flags_list(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.flags_list(media_id), "Clip flags retrieved")


@flag_app.command("add")
def flag_add(
    color: str = typer.Option(..., "--color", help="Flag color"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding a flag"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.flag_add(media_id=media_id, color=color, dry_run=dry_run), f"Clip flag add {'previewed' if dry_run else 'completed'}")


@flag_app.command("clear")
def flags_clear(
    color: str = typer.Option("All", "--color", help='Flag color, or "All"'),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing flags"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.flags_clear(media_id=media_id, color=color, dry_run=dry_run),
        f"Clip flags clear {'previewed' if dry_run else 'completed'}",
    )


@color_app.command("get")
def color_get(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.color_get(media_id), "Clip color retrieved")


@color_app.command("set")
def color_set(
    color: str = typer.Option(..., "--color", help="Clip color name"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting clip color"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.color_set(media_id=media_id, color=color, dry_run=dry_run), f"Clip color set {'previewed' if dry_run else 'completed'}")


@color_app.command("clear")
def color_clear(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing clip color"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.color_clear(media_id=media_id, dry_run=dry_run), f"Clip color clear {'previewed' if dry_run else 'completed'}")


@proxy_app.command("link")
def proxy_link(
    path: str = typer.Option(..., "--path", help="Existing proxy media file path"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without linking proxy media"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.proxy_link(media_id=media_id, path=path, dry_run=dry_run), f"Proxy link {'previewed' if dry_run else 'completed'}")


@proxy_app.command("link-full-res")
def full_resolution_link(
    path: str = typer.Option(..., "--path", help="Existing full-resolution media file path"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without linking full-resolution media"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.full_resolution_link(media_id=media_id, path=path, dry_run=dry_run),
        f"Full-resolution link {'previewed' if dry_run else 'completed'}",
    )


@proxy_app.command("unlink")
def proxy_unlink(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without unlinking proxy media"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.proxy_unlink(media_id=media_id, dry_run=dry_run), f"Proxy unlink {'previewed' if dry_run else 'completed'}")


@mark_app.command("get")
def mark_get(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.mark_get(media_id), "Clip mark in/out retrieved")


@mark_app.command("set")
def mark_set(
    in_frame: int = typer.Option(..., "--in-frame", help="Mark in frame"),
    out_frame: int = typer.Option(..., "--out-frame", help="Mark out frame"),
    mark_type: str = typer.Option("all", "--type", help="Mark type: all, video, or audio"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting mark in/out"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.mark_set(media_id=media_id, in_frame=in_frame, out_frame=out_frame, mark_type=mark_type, dry_run=dry_run),
        f"Clip mark set {'previewed' if dry_run else 'completed'}",
    )


@mark_app.command("clear")
def mark_clear(
    mark_type: str = typer.Option("all", "--type", help="Mark type: all, video, or audio"),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing mark in/out"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.mark_clear(media_id=media_id, mark_type=mark_type, dry_run=dry_run), f"Clip mark clear {'previewed' if dry_run else 'completed'}")


@clip_matte_app.command("list")
def clip_mattes_list(media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.clip_mattes_list(media_id), "Clip mattes retrieved")


@clip_matte_app.command("add")
def clip_mattes_add(
    path: list[str] = typer.Argument(..., help="Existing matte file path. May be repeated."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    stereo_eye: str | None = typer.Option(None, "--stereo-eye", help="Stereo eye: left or right"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding clip mattes"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.clip_mattes_add(media_id=media_id, paths=path, stereo_eye=stereo_eye, dry_run=dry_run),
        f"Clip matte add {'previewed' if dry_run else 'completed'}",
    )


@clip_matte_app.command("delete")
def clip_mattes_delete(
    path: list[str] = typer.Argument(..., help="Matte file path. May be repeated."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting clip mattes"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.clip_mattes_delete(media_id=media_id, paths=path, dry_run=dry_run),
        f"Clip matte delete {'previewed' if dry_run else 'completed'}",
    )


@timeline_matte_app.command("list")
def timeline_mattes_list(bin_path: str = typer.Option("", "--bin", help="Media pool bin path")) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(lambda: service.timeline_mattes_list(bin_path=bin_path), "Timeline mattes retrieved")


@timeline_matte_app.command("add")
def timeline_mattes_add(
    path: list[str] = typer.Argument(..., help="Existing matte file path. May be repeated."),
    bin_path: str = typer.Option("", "--bin", help="Target media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding timeline mattes"),
) -> None:
    ctx = get_context()
    service = ClipService(ctx.adapter)
    ctx.run(
        lambda: service.timeline_mattes_add(paths=path, bin_path=bin_path, dry_run=dry_run),
        f"Timeline matte add {'previewed' if dry_run else 'completed'}",
    )


def _parse_assignments(assignments: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in assignments:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Clip metadata assignment must use KEY=VALUE format",
                {"assignment": item},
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


app.add_typer(metadata_app, name="metadata")
app.add_typer(marker_app, name="marker")
app.add_typer(flag_app, name="flag")
app.add_typer(color_app, name="color")
app.add_typer(proxy_app, name="proxy")
app.add_typer(mark_app, name="mark")
app.add_typer(clip_matte_app, name="clip-matte")
app.add_typer(timeline_matte_app, name="timeline-matte")
