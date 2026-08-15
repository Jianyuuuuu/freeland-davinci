import os
import sys
import typer

from freeland_davinci.cli.context import get_context

app = typer.Typer(help="Local environment inspection commands")


@app.command("environment")
def environment() -> None:
    ctx = get_context()
    paths = ctx.adapter.paths

    def inspect() -> dict:
        return {
            "python": sys.version,
            "resolve_paths": {
                "api_path": str(paths.api_path),
                "api_path_exists": paths.api_path.exists(),
                "lib_path": str(paths.lib_path),
                "lib_path_exists": paths.lib_path.exists(),
                "modules_path": str(paths.modules_path),
                "modules_path_exists": paths.modules_path.exists(),
            },
            "environment": {
                "RESOLVE_SCRIPT_API": os.environ.get("RESOLVE_SCRIPT_API"),
                "RESOLVE_SCRIPT_LIB": os.environ.get("RESOLVE_SCRIPT_LIB"),
            },
        }

    ctx.run(inspect, "Environment inspected")
