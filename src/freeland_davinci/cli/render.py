from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services import RenderService

app = typer.Typer(help="Render commands")
preset_app = typer.Typer(help="Render preset commands")
format_app = typer.Typer(help="Render format and codec commands")
codec_app = typer.Typer(help="Render codec commands")
resolution_app = typer.Typer(help="Render resolution commands")
mode_app = typer.Typer(help="Render mode commands")
settings_app = typer.Typer(help="Render settings commands")
job_app = typer.Typer(help="Render job commands")


@preset_app.command("list")
def list_presets() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.preset_list, "Render presets listed")


@preset_app.command("load")
def load_preset(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without loading the preset"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.preset_load(name, dry_run=dry_run), f"Render preset load {'previewed' if dry_run else 'completed'}")


@preset_app.command("save")
def save_preset(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving the preset"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.preset_save(name, dry_run=dry_run), f"Render preset save {'previewed' if dry_run else 'completed'}")


@preset_app.command("delete")
def delete_preset(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the preset"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(
        lambda: service.preset_delete(name, dry_run=dry_run),
        f"Render preset delete {'previewed' if dry_run else 'completed'}",
    )


@format_app.command("list")
def list_formats() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.format_list, "Render formats listed")


@format_app.command("current")
def current_format() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.format_current, "Current render format retrieved")


@format_app.command("set")
def set_format(
    render_format: str,
    codec: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting render format and codec"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(
        lambda: service.format_set(render_format, codec, dry_run=dry_run),
        f"Render format set {'previewed' if dry_run else 'completed'}",
    )


@codec_app.command("list")
def list_codecs(render_format: str) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.codec_list(render_format), "Render codecs listed")


@resolution_app.command("list")
def list_resolutions(
    render_format: str | None = typer.Option(None, "--format", help="Render format"),
    codec: str | None = typer.Option(None, "--codec", help="Render codec"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.resolution_list(render_format, codec), "Render resolutions listed")


@mode_app.command("current")
def current_mode() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.mode_current, "Current render mode retrieved")


@mode_app.command("set")
def set_mode(
    mode: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting render mode"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.mode_set(mode, dry_run=dry_run), f"Render mode set {'previewed' if dry_run else 'completed'}")


@settings_app.command("set")
def set_settings(
    setting: list[str] = typer.Argument(..., help="Render setting as KEY=VALUE. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting render settings"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(
        lambda: service.settings_set(_parse_settings(setting), dry_run=dry_run),
        f"Render settings set {'previewed' if dry_run else 'completed'}",
    )


@job_app.command("list")
def list_jobs() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.job_list, "Render jobs listed")


@job_app.command("add")
def add_job(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding a render job"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.job_add(dry_run=dry_run), f"Render job add {'previewed' if dry_run else 'completed'}")


@job_app.command("status")
def job_status(job_id: str) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.job_status(job_id), "Render job status retrieved")


@job_app.command("delete")
def delete_job(
    job_id: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the render job"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.job_delete(job_id, dry_run=dry_run), f"Render job delete {'previewed' if dry_run else 'completed'}")


@job_app.command("clear")
def clear_jobs(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without clearing render jobs"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.job_clear(dry_run=dry_run), f"Render job clear {'previewed' if dry_run else 'completed'}")


@app.command("start")
def start_rendering(
    job_id: list[str] | None = typer.Option(None, "--job-id", help="Render job id. May be repeated."),
    interactive: bool = typer.Option(False, "--interactive", help="Enable interactive Resolve render feedback"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without starting rendering"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(
        lambda: service.start(job_ids=job_id or [], interactive=interactive, dry_run=dry_run),
        f"Render start {'previewed' if dry_run else 'completed'}",
    )


@app.command("stop")
def stop_rendering(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without stopping rendering"),
) -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(lambda: service.stop(dry_run=dry_run), f"Render stop {'previewed' if dry_run else 'completed'}")


@app.command("status")
def render_status() -> None:
    ctx = get_context()
    service = RenderService(ctx.adapter)
    ctx.run(service.status, "Render status retrieved")


def _parse_settings(settings: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in settings:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Render setting must use KEY=VALUE format",
                {"setting": item},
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


app.add_typer(preset_app, name="preset")
app.add_typer(format_app, name="format")
app.add_typer(codec_app, name="codec")
app.add_typer(resolution_app, name="resolution")
app.add_typer(mode_app, name="mode")
app.add_typer(settings_app, name="settings")
app.add_typer(job_app, name="job")
