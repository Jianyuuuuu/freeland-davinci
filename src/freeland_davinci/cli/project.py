import typer
from typing import Any

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services import ProjectService

app = typer.Typer(help="Project commands")
settings_app = typer.Typer(help="Project settings commands")
preset_app = typer.Typer(help="Project preset commands")
folder_app = typer.Typer(help="Project folder commands")
database_app = typer.Typer(help="Project database commands")


@app.command("list")
def list_projects() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.list, "Projects retrieved")


@app.command("current")
def current_project() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.current, "Current project retrieved")


@app.command("create")
def create_project(
    name: str,
    media_location_path: str | None = typer.Option(None, "--media-location", help="Optional Resolve media location directory"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating the project"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(
        lambda: service.create(name, media_location_path=media_location_path, dry_run=dry_run),
        f"Project create {'previewed' if dry_run else 'completed'}",
    )


@app.command("open")
def open_project(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without opening the project"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.open(name, dry_run=dry_run), f"Project open {'previewed' if dry_run else 'completed'}")


@app.command("rename")
def rename_project(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without renaming the current project"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.rename(name, dry_run=dry_run), f"Project rename {'previewed' if dry_run else 'completed'}")


@app.command("save")
def save_project() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.save, "Current project saved")


@settings_app.command("get")
def get_settings(setting: str | None = typer.Argument(None, help="Optional project setting key")) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.settings_get(setting), "Project settings retrieved")


@settings_app.command("set")
def set_settings(
    setting: list[str] = typer.Argument(..., help="Project setting as KEY=VALUE. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting project settings"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(
        lambda: service.settings_set(_parse_settings(setting), dry_run=dry_run),
        f"Project settings set {'previewed' if dry_run else 'completed'}",
    )


@preset_app.command("list")
def list_presets() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.preset_list, "Project presets listed")


@preset_app.command("set")
def set_preset(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting the project preset"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.preset_set(name, dry_run=dry_run), f"Project preset set {'previewed' if dry_run else 'completed'}")


@folder_app.command("current")
def current_folder() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.folder_current, "Project folder retrieved")


@folder_app.command("list")
def list_folders() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.folder_list, "Project folder contents listed")


@folder_app.command("create")
def create_folder(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating the project folder"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.folder_create(name, dry_run=dry_run), f"Project folder create {'previewed' if dry_run else 'completed'}")


@folder_app.command("open")
def open_folder(
    name: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without opening the project folder"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.folder_open(name, dry_run=dry_run), f"Project folder open {'previewed' if dry_run else 'completed'}")


@folder_app.command("root")
def root_folder(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without opening the root project folder"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.folder_root(dry_run=dry_run), f"Project folder root {'previewed' if dry_run else 'completed'}")


@folder_app.command("parent")
def parent_folder(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without opening the parent project folder"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(lambda: service.folder_parent(dry_run=dry_run), f"Project folder parent {'previewed' if dry_run else 'completed'}")


@app.command("import")
def import_project(
    file_path: str,
    project_name: str | None = typer.Option(None, "--name", help="Optional imported project name"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing the project"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(
        lambda: service.import_project(file_path, project_name=project_name, dry_run=dry_run),
        f"Project import {'previewed' if dry_run else 'completed'}",
    )


@app.command("restore")
def restore_project(
    file_path: str,
    project_name: str | None = typer.Option(None, "--name", help="Optional restored project name"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without restoring the project"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(
        lambda: service.restore_project(file_path, project_name=project_name, dry_run=dry_run),
        f"Project restore {'previewed' if dry_run else 'completed'}",
    )


@app.command("archive")
def archive_project(
    file_path: str,
    project_name: str | None = typer.Option(None, "--project", help="Project name; defaults to current"),
    archive_src_media: bool = typer.Option(True, "--archive-src-media/--no-archive-src-media", help="Include source media"),
    archive_render_cache: bool = typer.Option(
        True,
        "--archive-render-cache/--no-archive-render-cache",
        help="Include render cache",
    ),
    archive_proxy_media: bool = typer.Option(False, "--archive-proxy-media/--no-archive-proxy-media", help="Include proxy media"),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing archive path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without archiving"),
) -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(
        lambda: service.archive(
            file_path,
            project_name=project_name,
            archive_src_media=archive_src_media,
            archive_render_cache=archive_render_cache,
            archive_proxy_media=archive_proxy_media,
            overwrite=overwrite,
            dry_run=dry_run,
        ),
        f"Project archive {'previewed' if dry_run else 'completed'}",
    )


@database_app.command("current")
def current_database() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.database_current, "Project database retrieved")


@database_app.command("list")
def list_databases() -> None:
    ctx = get_context()
    service = ProjectService(ctx.adapter)
    ctx.run(service.database_list, "Project databases listed")


def _parse_settings(settings: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in settings:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Project setting must use KEY=VALUE format",
                {"setting": item},
            )
        key, value = item.split("=", 1)
        parsed[key] = value
    return parsed


app.add_typer(settings_app, name="settings")
app.add_typer(preset_app, name="preset")
app.add_typer(folder_app, name="folder")
app.add_typer(database_app, name="database")
