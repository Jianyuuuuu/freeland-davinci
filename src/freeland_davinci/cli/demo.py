"""Safe first-run demo workflow."""

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.demo import DemoService


app = typer.Typer(help="Create and clean up isolated first-run demo projects")


@app.command("plan")
def plan(name: str | None = typer.Option(None, "--name"), fps: str = typer.Option("25", "--fps")) -> None:
    ctx = get_context()
    ctx.run(lambda: DemoService(ctx.adapter).plan(name=name, fps=fps), "Demo plan created")


@app.command("start")
def start(
    name: str | None = typer.Option(None, "--name"),
    fps: str = typer.Option("25", "--fps"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating the isolated project"),
) -> None:
    ctx = get_context()
    ctx.run(lambda: DemoService(ctx.adapter).start(name=name, fps=fps, dry_run=dry_run), "Demo project created")


@app.command("cleanup")
def cleanup(
    project_name: str,
    confirm: str = typer.Option(..., "--confirm", help="Exact demo project name required"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without deleting the demo project"),
) -> None:
    ctx = get_context()
    ctx.run(
        lambda: DemoService(ctx.adapter).cleanup(project_name, confirm=confirm, dry_run=dry_run),
        "Demo project cleaned up",
    )
