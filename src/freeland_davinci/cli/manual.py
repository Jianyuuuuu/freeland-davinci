"""Commands for locally caching third-party Resolve documentation."""

from __future__ import annotations

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.manual import sync_official_manual


app = typer.Typer(help="Download official Resolve documentation into the local cache")


@app.command("sync")
def sync() -> None:
    """Download the current official Resolve reference manual with no arguments."""
    get_context().run(
        lambda: sync_official_manual().to_dict(),
        "Official DaVinci Resolve reference manual synchronized locally",
    )
