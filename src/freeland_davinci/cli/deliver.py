import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.deliver import DeliverService

app = typer.Typer(help="Deliver commands")
quick_export_app = typer.Typer(help="Quick Export commands")
burn_in_app = typer.Typer(help="Burn-in preset commands")
render_app = typer.Typer(help="Render read-only alias commands")


@quick_export_app.command("presets")
def list_quick_export_presets() -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(service.quick_export_presets, "Quick Export presets listed")


@quick_export_app.command("render")
def quick_export_render(
    preset_name: str,
    target_dir: str | None = typer.Option(None, "--target-dir", help="Quick Export TargetDir"),
    custom_name: str | None = typer.Option(None, "--custom-name", help="Quick Export CustomName"),
    video_quality: str | None = typer.Option(None, "--video-quality", help="Quick Export VideoQuality"),
    enable_upload: bool | None = typer.Option(None, "--enable-upload/--disable-upload", help="Set EnableUpload"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without starting Quick Export"),
) -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(
        lambda: service.quick_export(
            preset_name=preset_name,
            target_dir=target_dir,
            custom_name=custom_name,
            video_quality=video_quality,
            enable_upload=enable_upload,
            dry_run=dry_run,
        ),
        f"Quick Export {'previewed' if dry_run else 'completed'}",
    )


@burn_in_app.command("load")
def load_burn_in_preset(
    preset_name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without loading the burn-in preset"),
) -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(lambda: service.burn_in_load(preset_name, dry_run=dry_run), f"Burn-in preset load {'previewed' if dry_run else 'completed'}")


@burn_in_app.command("import")
def import_burn_in_preset(
    preset_path: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing the burn-in preset"),
) -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(
        lambda: service.burn_in_import(preset_path, dry_run=dry_run),
        f"Burn-in preset import {'previewed' if dry_run else 'completed'}",
    )


@burn_in_app.command("export")
def export_burn_in_preset(
    preset_name: str,
    export_path: str,
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting the burn-in preset"),
) -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(
        lambda: service.burn_in_export(preset_name, export_path, overwrite=overwrite, dry_run=dry_run),
        f"Burn-in preset export {'previewed' if dry_run else 'completed'}",
    )


@render_app.command("presets")
def render_presets() -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(service.render_presets, "Render presets retrieved")


@render_app.command("jobs")
def render_jobs() -> None:
    ctx = get_context()
    service = DeliverService(ctx.adapter)
    ctx.run(service.render_jobs, "Render jobs retrieved")


app.add_typer(quick_export_app, name="quick-export")
app.add_typer(burn_in_app, name="burn-in")
app.add_typer(render_app, name="render")
