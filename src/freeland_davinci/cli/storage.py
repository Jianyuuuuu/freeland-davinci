import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services import MediaStorageService

app = typer.Typer(help="Resolve MediaStorage commands")


@app.command("volumes")
def volumes() -> None:
    ctx = get_context()
    service = MediaStorageService(ctx.adapter)
    ctx.run(service.volumes, "Media storage volumes listed")


@app.command("list")
def list_path(path: str) -> None:
    ctx = get_context()
    service = MediaStorageService(ctx.adapter)
    ctx.run(lambda: service.list(path), "Media storage path listed")


@app.command("reveal")
def reveal_path(
    path: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without changing Resolve UI state"),
) -> None:
    ctx = get_context()
    service = MediaStorageService(ctx.adapter)
    ctx.run(lambda: service.reveal(path, dry_run=dry_run), f"Media storage reveal {'previewed' if dry_run else 'completed'}")


@app.command("add")
def add_to_media_pool(
    path: list[str] = typer.Argument(..., help="File or folder path to add through MediaStorage. May be repeated."),
    bin_path: str = typer.Option("", "--bin", help="Target media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without adding media"),
) -> None:
    ctx = get_context()
    service = MediaStorageService(ctx.adapter)
    ctx.run(
        lambda: service.add(paths=path, bin_path=bin_path, dry_run=dry_run),
        f"Media storage add {'previewed' if dry_run else 'completed'}",
    )
