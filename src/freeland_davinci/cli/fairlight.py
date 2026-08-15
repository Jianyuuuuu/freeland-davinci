import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.fairlight import FairlightService

app = typer.Typer(help="Fairlight and audio commands")
preset_app = typer.Typer(help="Fairlight preset commands")
transcription_app = typer.Typer(help="Audio transcription commands")
audio_app = typer.Typer(help="Audio metadata and sync commands")
voice_isolation_app = typer.Typer(help="Voice isolation commands")


@preset_app.command("list")
def list_presets() -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(service.preset_list, "Fairlight presets listed")


@preset_app.command("apply")
def apply_preset(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying the preset"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.preset_apply(name, dry_run=dry_run),
        f"Fairlight preset apply {'previewed' if dry_run else 'completed'}",
    )


@transcription_app.command("transcribe")
def transcribe_audio(
    media_id: str | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id"),
    bin_path: str | None = typer.Option(None, "--bin", help="Media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without transcribing audio"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.transcription_transcribe(media_id=media_id, bin_path=bin_path, dry_run=dry_run),
        f"Audio transcription {'previewed' if dry_run else 'completed'}",
    )


@transcription_app.command("clear")
def clear_transcription(
    media_id: str | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id"),
    bin_path: str | None = typer.Option(None, "--bin", help="Media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing transcription"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.transcription_clear(media_id=media_id, bin_path=bin_path, dry_run=dry_run),
        f"Audio transcription clear {'previewed' if dry_run else 'completed'}",
    )


@audio_app.command("mapping")
def audio_mapping(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(lambda: service.audio_mapping_get(media_id), "Audio mapping retrieved")


@audio_app.command("sync")
def sync_audio(
    media_id: list[str] | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id. May be repeated."),
    mode: str = typer.Option("timecode", "--mode", help="Sync mode: timecode or waveform"),
    channel: str | None = typer.Option(None, "--channel", help="Waveform channel: automatic, mix, or integer offset"),
    retain_embedded_audio: bool = typer.Option(False, "--retain-embedded-audio", help="Retain embedded audio after sync"),
    retain_video_metadata: bool = typer.Option(False, "--retain-video-metadata", help="Retain video metadata after sync"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without auto-syncing audio"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.auto_sync_audio(
            media_ids=media_id or [],
            mode=mode,
            channel=channel,
            retain_embedded_audio=retain_embedded_audio,
            retain_video_metadata=retain_video_metadata,
            dry_run=dry_run,
        ),
        f"Audio sync {'previewed' if dry_run else 'completed'}",
    )


@voice_isolation_app.command("track-get")
def get_track_voice_isolation(
    track_index: int = typer.Option(..., "--track-index", help="Audio track index, 1-based"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.voice_isolation_track_get(track_index=track_index, timeline_name=timeline_name),
        "Audio track voice isolation retrieved",
    )


@voice_isolation_app.command("track-set")
def set_track_voice_isolation(
    track_index: int = typer.Option(..., "--track-index", help="Audio track index, 1-based"),
    enabled: bool = typer.Option(..., "--enabled/--disabled", help="Enable or disable voice isolation"),
    amount: int | None = typer.Option(None, "--amount", help="Voice isolation amount, 0-100; defaults to current amount"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing voice isolation"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.voice_isolation_track_set(
            track_index=track_index,
            enabled=enabled,
            amount=amount,
            timeline_name=timeline_name,
            dry_run=dry_run,
        ),
        f"Audio track voice isolation {'previewed' if dry_run else 'updated'}",
    )


@voice_isolation_app.command("item-get")
def get_item_voice_isolation(
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("audio", "--track-type", help="Track type: audio, video, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use the current video item"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.voice_isolation_item_get(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        ),
        "Timeline item voice isolation retrieved",
    )


@voice_isolation_app.command("item-set")
def set_item_voice_isolation(
    enabled: bool = typer.Option(..., "--enabled/--disabled", help="Enable or disable voice isolation"),
    amount: int | None = typer.Option(None, "--amount", help="Voice isolation amount, 0-100; defaults to current amount"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    track_type: str = typer.Option("audio", "--track-type", help="Track type: audio, video, or subtitle"),
    track_index: int = typer.Option(1, "--track-index", help="Track index, 1-based"),
    item_index: int | None = typer.Option(None, "--index", help="Timeline item index in the track, 1-based"),
    name: str | None = typer.Option(None, "--name", help="Timeline item name"),
    item_id: str | None = typer.Option(None, "--item-id", help="Timeline item unique id"),
    current: bool = typer.Option(False, "--current", help="Use the current video item"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing voice isolation"),
) -> None:
    ctx = get_context()
    service = FairlightService(ctx.adapter)
    ctx.run(
        lambda: service.voice_isolation_item_set(
            enabled=enabled,
            amount=amount,
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
            dry_run=dry_run,
        ),
        f"Timeline item voice isolation {'previewed' if dry_run else 'updated'}",
    )


app.add_typer(preset_app, name="preset")
app.add_typer(transcription_app, name="transcription")
app.add_typer(audio_app, name="audio")
app.add_typer(voice_isolation_app, name="voice-isolation")
