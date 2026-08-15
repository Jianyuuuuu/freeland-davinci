import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services import AppService

app = typer.Typer(help="DaVinci Resolve application commands")


@app.command("version")
def version() -> None:
    ctx = get_context()
    service = AppService(ctx.adapter)
    ctx.run(service.version, "Resolve version retrieved")


@app.command("page")
def page() -> None:
    ctx = get_context()
    service = AppService(ctx.adapter)
    ctx.run(service.page, "Current page retrieved")


@app.command("open-page")
def open_page(page_name: str) -> None:
    ctx = get_context()
    service = AppService(ctx.adapter)
    ctx.run(lambda: service.open_page(page_name), f"Opened page {page_name.lower()}")
