"""First-run readiness checks."""

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.services.doctor import DoctorService


app = typer.Typer(help="First-run Resolve compatibility and scripting diagnostics")


@app.callback(invoke_without_command=True)
def doctor() -> None:
    """Inspect local prerequisites without modifying Resolve."""
    ctx = get_context()
    ctx.run(DoctorService(ctx.adapter).check, "Resolve readiness inspected")
