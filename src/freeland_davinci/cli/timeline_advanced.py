from __future__ import annotations

import json
from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services.timeline_advanced import TimelineAdvancedService

app = typer.Typer(help="Advanced timeline commands")
timecode_app = typer.Typer(help="Timeline current timecode commands")
mark_app = typer.Typer(help="Timeline mark in/out commands")
insert_app = typer.Typer(help="Timeline generator and title insertion commands")
analysis_app = typer.Typer(help="Timeline analysis commands")
subtitles_app = typer.Typer(help="Timeline subtitle commands")


@app.command("id")
def timeline_id(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(lambda: service.unique_id(timeline_name), "Timeline id retrieved")


@timecode_app.command("get")
def get_timecode(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(lambda: service.current_timecode(timeline_name), "Timeline current timecode retrieved")


@timecode_app.command("set")
def set_timecode(
    timecode: str = typer.Option(..., "--timecode", help="Current timeline playhead timecode"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without moving the playhead"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.set_current_timecode(timecode=timecode, timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline timecode set {'previewed' if dry_run else 'completed'}",
    )


@app.command("duplicate")
def duplicate_timeline(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Source timeline; defaults to current"),
    name: str | None = typer.Option(None, "--name", help="Optional duplicate timeline name"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without duplicating the timeline"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.duplicate(timeline_name=timeline_name, name=name, dry_run=dry_run),
        f"Timeline duplicate {'previewed' if dry_run else 'completed'}",
    )


@app.command("delete")
def delete_timelines(
    timeline_name: list[str] | None = typer.Option(None, "--timeline", "-t", help="Timeline name. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting timelines"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.delete(timeline_names=timeline_name or [], dry_run=dry_run),
        f"Timeline delete {'previewed' if dry_run else 'completed'}",
    )


@app.command("import-file")
def import_timeline_file(
    file_path: str = typer.Argument(..., help="AAF/EDL/XML/FCPXML/DRT/ADL/OTIO file path"),
    option: list[str] | None = typer.Option(None, "--option", help="Import option as KEY=VALUE. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing a timeline"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.import_timeline_from_file(file_path=file_path, options=_parse_options(option or []), dry_run=dry_run),
        f"Timeline file import {'previewed' if dry_run else 'completed'}",
    )


@app.command("import-into")
def import_into_timeline(
    file_path: str = typer.Argument(..., help="AAF file path"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    option: list[str] | None = typer.Option(None, "--option", help="Import option as KEY=VALUE. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing into the timeline"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.import_into_timeline(
            file_path=file_path,
            timeline_name=timeline_name,
            options=_parse_options(option or []),
            dry_run=dry_run,
        ),
        f"Timeline import into {'previewed' if dry_run else 'completed'}",
    )


@mark_app.command("get")
def get_mark(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(lambda: service.mark_get(timeline_name), "Timeline marks retrieved")


@mark_app.command("set")
def set_mark(
    in_frame: int = typer.Option(..., "--in-frame", help="Mark in frame"),
    out_frame: int = typer.Option(..., "--out-frame", help="Mark out frame"),
    mark_type: str = typer.Option("all", "--type", help="Mark type: all, video, or audio"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting marks"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.mark_set(
            in_frame=in_frame,
            out_frame=out_frame,
            mark_type=mark_type,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Timeline mark set {'previewed' if dry_run else 'completed'}",
    )


@mark_app.command("clear")
def clear_mark(
    mark_type: str = typer.Option("all", "--type", help="Mark type: all, video, or audio"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing marks"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.mark_clear(mark_type=mark_type, timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline mark clear {'previewed' if dry_run else 'completed'}",
    )


@analysis_app.command("scene-cuts")
def detect_scene_cuts(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without running scene cut detection"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.detect_scene_cuts(timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline scene cut detection {'previewed' if dry_run else 'completed'}",
    )


@subtitles_app.command("create-from-audio")
def create_subtitles_from_audio(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    language: str = typer.Option("auto", "--language", help="Auto-caption language, e.g. auto, english, mandarin-simplified"),
    preset: str = typer.Option("default", "--preset", help="Caption preset: default, teletext, or netflix"),
    chars_per_line: int = typer.Option(42, "--chars-per-line", help="Characters per line, 1-60"),
    line_break: str = typer.Option("single", "--line-break", help="Line break mode: single or double"),
    gap: int = typer.Option(0, "--gap", help="Subtitle gap, 0-10"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating subtitles"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.create_subtitles_from_audio(
            timeline_name=timeline_name,
            language=language,
            preset=preset,
            chars_per_line=chars_per_line,
            line_break=line_break,
            gap=gap,
            dry_run=dry_run,
        ),
        f"Timeline subtitles from audio {'previewed' if dry_run else 'completed'}",
    )


@insert_app.command("generator")
def insert_generator(
    name: str = typer.Option(..., "--name", help="Generator name"),
    variant: str = typer.Option("standard", "--variant", help="Generator variant: standard, fusion, or ofx"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without inserting a generator"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.insert_generator(name=name, generator_type=variant, timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline generator insert {'previewed' if dry_run else 'completed'}",
    )


@insert_app.command("fusion-composition")
def insert_fusion_composition(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without inserting a Fusion composition"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.insert_fusion_composition(timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline Fusion composition insert {'previewed' if dry_run else 'completed'}",
    )


@insert_app.command("fusion-clip")
def create_fusion_clip(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("video", "--track-type", help="Track type: video, audio, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
    item_index: int | None = typer.Option(None, "--index", help="Item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Exact timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Exact timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use Resolve's current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating a Fusion clip"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    ctx.run(
        lambda: service.create_fusion_clip(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Timeline Fusion clip create {'previewed' if dry_run else 'completed'}",
    )


@insert_app.command("title")
def insert_title(
    name: str = typer.Option(..., "--name", help="Title name"),
    fusion: bool = typer.Option(False, "--fusion", help="Insert a Fusion title instead of a standard title"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without inserting a title"),
) -> None:
    ctx = get_context()
    service = TimelineAdvancedService(ctx.adapter)
    title_type = "fusion" if fusion else "standard"
    ctx.run(
        lambda: service.insert_title(name=name, title_type=title_type, timeline_name=timeline_name, dry_run=dry_run),
        f"Timeline title insert {'previewed' if dry_run else 'completed'}",
    )


def _parse_options(options: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in options:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Timeline import option must use KEY=VALUE format",
                {"option": item},
            )
        key, value = item.split("=", 1)
        key = key.strip()
        if key == "sourceClipsFolders":
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "sourceClipsFolders requires Resolve Folder objects and is not supported by the CLI parser",
                {"option": key},
            )
        parsed[key] = _parse_scalar(value)
    return parsed


def _parse_scalar(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


app.add_typer(timecode_app, name="timecode")
app.add_typer(mark_app, name="mark")
app.add_typer(insert_app, name="insert")
app.add_typer(analysis_app, name="analysis")
app.add_typer(subtitles_app, name="subtitles")
