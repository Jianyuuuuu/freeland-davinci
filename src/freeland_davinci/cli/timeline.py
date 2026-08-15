import json
from pathlib import Path

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services import TimelineService

app = typer.Typer(help="Timeline commands")
marker_app = typer.Typer(help="Timeline marker commands")
track_app = typer.Typer(help="Timeline track commands")
subtitle_app = typer.Typer(help="Timeline subtitle commands")


@app.command("list")
def list_timelines() -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(service.list, "Timelines listed")


@app.command("current")
def current_timeline() -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(service.current, "Current timeline retrieved")


@app.command("create")
def create_timeline(
    name: str,
    fps: str = typer.Option("25", "--fps", help="Timeline frame rate"),
    start_timecode: str | None = typer.Option(None, "--start-timecode", help="Timeline start timecode, HH:MM:SS:FF"),
    setting: list[str] | None = typer.Option(
        None,
        "--setting",
        help="Resolve project setting as KEY=VALUE. Can be passed multiple times.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating the timeline"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.create(
            name,
            fps=fps,
            start_timecode=start_timecode,
            settings=_parse_settings(setting or []),
            dry_run=dry_run,
        ),
        f"Timeline create {'previewed' if dry_run else 'completed'}",
    )


@app.command("switch")
def switch_timeline(name: str) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(lambda: service.switch(name), "Timeline switched")


@app.command("tracks")
def tracks(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(lambda: service.tracks(timeline_name), "Timeline tracks listed")


@track_app.command("add")
def add_track(
    track_type: str = typer.Option(..., "--track-type", help="Track type: video, audio, or subtitle"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    index: int | None = typer.Option(None, "--index", help="Optional insertion index"),
    audio_type: str = typer.Option("mono", "--audio-type", help="Audio track type when --track-type audio"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding a track"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.track_add(
            track_type=track_type,
            timeline_name=timeline_name,
            index=index,
            audio_type=audio_type,
            dry_run=dry_run,
        ),
        f"Timeline track add {'previewed' if dry_run else 'completed'}",
    )


@track_app.command("delete")
def delete_track(
    track_type: str = typer.Option(..., "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(..., "--track-index", help="Track index, 1-based"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting a track"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.track_delete(
            track_type=track_type,
            track_index=track_index,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline track delete {'previewed' if dry_run else 'completed'}",
    )


@track_app.command("enable")
def enable_track(
    track_type: str = typer.Option(..., "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(..., "--track-index", help="Track index, 1-based"),
    enabled: bool = typer.Option(True, "--enabled/--disabled", help="Enable or disable the track"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing track state"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.track_enable(
            track_type=track_type,
            track_index=track_index,
            enabled=enabled,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline track enable {'previewed' if dry_run else 'completed'}",
    )


@track_app.command("lock")
def lock_track(
    track_type: str = typer.Option(..., "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(..., "--track-index", help="Track index, 1-based"),
    locked: bool = typer.Option(True, "--locked/--unlocked", help="Lock or unlock the track"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing track state"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.track_lock(
            track_type=track_type,
            track_index=track_index,
            locked=locked,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline track lock {'previewed' if dry_run else 'completed'}",
    )


@track_app.command("rename")
def rename_track(
    name: str = typer.Option(..., "--name", help="New track name"),
    track_type: str = typer.Option(..., "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(..., "--track-index", help="Track index, 1-based"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the track"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.track_rename(
            track_type=track_type,
            track_index=track_index,
            name=name,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline track rename {'previewed' if dry_run else 'completed'}",
    )


@app.command("append")
def append_clip(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("all", "--track-type", help="Target track type: all, video, or audio"),
    track_index: int = typer.Option(1, "--track-index", help="Target track index for video/audio, 1-based"),
    start_frame: int | None = typer.Option(None, "--start-frame", help="Source clip start frame"),
    end_frame: int | None = typer.Option(None, "--end-frame", help="Source clip end frame"),
    record_frame: int | None = typer.Option(None, "--record-frame", help="Timeline record frame"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without appending to the timeline"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.append(
            media_id=media_id,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            start_frame=start_frame,
            end_frame=end_frame,
            record_frame=record_frame,
            dry_run=dry_run,
        ),
        f"Timeline append {'previewed' if dry_run else 'completed'}",
    )


@app.command("append-batch")
def append_batch(
    manifest: str = typer.Argument(..., help="JSON manifest containing a clips list"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate the complete batch without appending"),
) -> None:
    path = Path(manifest).expanduser().resolve()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Invalid batch manifest: {path}") from exc
    clips = payload.get("clips") if isinstance(payload, dict) else payload
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.append_batch(clips=clips, timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline batch append {'previewed' if dry_run else 'completed'}",
    )


@subtitle_app.command("ensure-track")
def ensure_subtitle_track(
    track_index: int = typer.Option(..., "--track-index", help="Subtitle track index, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Optional subtitle track name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding or renaming tracks"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.subtitle_track_ensure(
            track_index=track_index,
            name=name,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline subtitle track ensure {'previewed' if dry_run else 'completed'}",
    )


@subtitle_app.command("import-file")
def import_subtitle_file(
    file_path: str = typer.Argument(..., help="Subtitle file path, such as .srt or .vtt"),
    track_index: int = typer.Option(..., "--track-index", help="Target subtitle track index, 1-based"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    record_frame: int | None = typer.Option(None, "--record-frame", help="Timeline record frame; defaults to timeline start"),
    track_name: str | None = typer.Option(None, "--track-name", help="Optional subtitle track name before import"),
    ensure_track: bool = typer.Option(True, "--ensure-track/--no-ensure-track", help="Create missing subtitle tracks"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing subtitles"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.subtitle_import_file(
            file_path=file_path,
            track_index=track_index,
            timeline_name=timeline_name,
            record_frame=record_frame,
            track_name=track_name,
            ensure_track=ensure_track,
            dry_run=dry_run,
        ),
        f"Timeline subtitle import {'previewed' if dry_run else 'completed'}",
    )


@subtitle_app.command("region-add")
def add_subtitle_region(
    track_index: int = typer.Option(..., "--track-index", help="Subtitle track index, 1-based"),
    name: str = typer.Option(..., "--name", help="Subtitle region name"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Probe support without attempting mutation"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.subtitle_region_add(
            track_index=track_index,
            name=name,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline subtitle region add {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("list")
def list_markers(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(lambda: service.marker_list(timeline_name), "Timeline markers listed")


@marker_app.command("add")
def add_marker(
    frame: float = typer.Option(..., "--frame", help="Timeline frame"),
    name: str = typer.Option(..., "--name", help="Marker name"),
    color: str = typer.Option("Green", "--color", help="Resolve marker color"),
    note: str = typer.Option("", "--note", help="Marker note"),
    duration: float = typer.Option(1, "--duration", help="Marker duration in frames"),
    custom_data: str = typer.Option("", "--custom-data", help="Hidden marker custom data"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding the marker"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.marker_add(
            frame=frame,
            color=color,
            name=name,
            note=note,
            duration=duration,
            custom_data=custom_data,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline marker add {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("update")
def update_marker(
    frame: float = typer.Option(..., "--frame", help="Timeline marker frame"),
    color: str | None = typer.Option(None, "--color", help="Resolve marker color"),
    name: str | None = typer.Option(None, "--name", help="Marker name"),
    note: str | None = typer.Option(None, "--note", help="Marker note"),
    duration: float | None = typer.Option(None, "--duration", help="Marker duration in frames"),
    custom_data: str | None = typer.Option(None, "--custom-data", help="Hidden marker custom data"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without updating the marker"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.marker_update(
            frame=frame,
            color=color,
            name=name,
            note=note,
            duration=duration,
            custom_data=custom_data,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline marker update {'previewed' if dry_run else 'completed'}",
    )


@marker_app.command("delete")
def delete_marker(
    frame: float | None = typer.Option(None, "--frame", help="Timeline marker frame"),
    color: str | None = typer.Option(None, "--color", help='Marker color. Use "All" to delete all markers.'),
    custom_data: str | None = typer.Option(None, "--custom-data", help="Hidden marker custom data"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting markers"),
) -> None:
    ctx = get_context()
    service = TimelineService(ctx.adapter)
    ctx.run(
        lambda: service.marker_delete(
            frame=frame,
            color=color,
            custom_data=custom_data,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline marker delete {'previewed' if dry_run else 'completed'}",
    )


app.add_typer(marker_app, name="marker")
app.add_typer(track_app, name="track")
app.add_typer(subtitle_app, name="subtitle")


def _parse_settings(settings: list[str]) -> dict[str, str]:
    parsed = {}
    for item in settings:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Timeline setting must use KEY=VALUE format",
                {"setting": item},
            )
        key, value = item.split("=", 1)
        parsed[key] = value
    return parsed
