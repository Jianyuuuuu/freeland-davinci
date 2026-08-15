import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services import ExportService

app = typer.Typer(help="Export commands")


@app.command("project")
def export_project(
    file_path: str,
    project_name: str | None = typer.Option(None, "--project", help="Project name; defaults to current"),
    with_stills_and_luts: bool = typer.Option(
        True,
        "--with-stills-and-luts/--without-stills-and-luts",
        help="Include stills and LUTs in the exported project",
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting"),
) -> None:
    ctx = get_context()
    service = ExportService(ctx.adapter)
    ctx.run(
        lambda: service.project(
            file_path=file_path,
            project_name=project_name,
            with_stills_and_luts=with_stills_and_luts,
            overwrite=overwrite,
            dry_run=dry_run,
        ),
        f"Project export {'previewed' if dry_run else 'completed'}",
    )


@app.command("timeline")
def export_timeline(
    file_path: str,
    export_type: str = typer.Option(..., "--type", help="Resolve export constant, e.g. EXPORT_DRT"),
    export_subtype: str | None = typer.Option(None, "--subtype", help="Resolve export subtype constant"),
    timeline_name: str | None = typer.Option(None, "--timeline", "-t", help="Timeline name; defaults to current"),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting"),
) -> None:
    ctx = get_context()
    service = ExportService(ctx.adapter)
    ctx.run(
        lambda: service.timeline(
            file_path=file_path,
            export_type=export_type,
            export_subtype=export_subtype,
            timeline_name=timeline_name,
            overwrite=overwrite,
            dry_run=dry_run,
        ),
        f"Timeline export {'previewed' if dry_run else 'completed'}",
    )


@app.command("still")
def export_still(
    file_path: str,
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting"),
) -> None:
    ctx = get_context()
    service = ExportService(ctx.adapter)
    ctx.run(
        lambda: service.still(file_path=file_path, overwrite=overwrite, dry_run=dry_run),
        f"Still export {'previewed' if dry_run else 'completed'}",
    )
