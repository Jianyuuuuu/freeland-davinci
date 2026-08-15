from typing import Any

import typer

from freeland_davinci.cli.context import get_context
from freeland_davinci.resolve import DavinciError, ErrorCode
from freeland_davinci.services import MediaService

app = typer.Typer(help="Media pool commands")
metadata_app = typer.Typer(help="Media metadata commands")


@app.command("bin-list")
def bin_list() -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(service.bin_list, "Media pool bins retrieved")


@app.command("pool-id")
def pool_id() -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(service.pool_id, "Media pool id retrieved")


@app.command("bin-current")
def bin_current() -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(service.bin_current, "Current media pool bin retrieved")


@app.command("bin-create")
def bin_create(
    path: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating bins"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(lambda: service.bin_create(path, dry_run=dry_run), f"Bin create {'previewed' if dry_run else 'completed'}")


@app.command("bin-open")
def bin_open(
    path: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without opening the bin"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(lambda: service.bin_open(path, dry_run=dry_run), f"Bin open {'previewed' if dry_run else 'completed'}")


@app.command("bin-move")
def bin_move(
    path: str,
    target_bin: str = typer.Option(..., "--to-bin", help="Target media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without moving the bin"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.bin_move(path, target_bin_path=target_bin, dry_run=dry_run),
        f"Bin move {'previewed' if dry_run else 'completed'}",
    )


@app.command("bin-import")
def bin_import(
    file_path: str,
    source_clips_path: str | None = typer.Option(None, "--source-clips", help="Optional source clips search directory"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing a DRB media pool folder"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.import_folder(file_path, source_clips_path=source_clips_path, dry_run=dry_run),
        f"Media pool folder import {'previewed' if dry_run else 'completed'}",
    )


@app.command("list")
def list_media(
    bin_path: str = typer.Option("", "--bin", help="Media pool bin path"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(lambda: service.list(bin_path), "Media listed")


@app.command("relink")
def relink_media(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    path: str = typer.Option(..., "--path", help="Existing file or folder path used for relinking"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without relinking media"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.relink(media_id=media_id, path=path, dry_run=dry_run),
        f"Media relink {'previewed' if dry_run else 'completed'}",
    )


@app.command("selected")
def selected_media() -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(service.selected, "Selected media retrieved")


@app.command("select")
def select_media(
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without selecting media"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.select(media_id=media_id, dry_run=dry_run),
        f"Media select {'previewed' if dry_run else 'completed'}",
    )


@app.command("move-clips")
def move_clips(
    media_id: list[str] | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id. May be repeated."),
    bin_path: str = typer.Option(..., "--bin", help="Target media pool bin path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without moving clips"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.move_clips(media_ids=media_id or [], bin_path=bin_path, dry_run=dry_run),
        f"Media move {'previewed' if dry_run else 'completed'}",
    )


@app.command("unlink")
def unlink_media(
    media_id: list[str] | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id. May be repeated."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without unlinking media"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.unlink(media_ids=media_id or [], dry_run=dry_run),
        f"Media unlink {'previewed' if dry_run else 'completed'}",
    )


@app.command("import")
def import_media(
    path: str,
    bin_path: str = typer.Option("", "--bin", help="Target media pool bin path"),
    recursive: bool = typer.Option(True, "--recursive/--no-recursive", help="Import directory files recursively"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without importing media"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.import_media(path, bin_path=bin_path, recursive=recursive, dry_run=dry_run),
        f"Media import {'previewed' if dry_run else 'completed'}",
    )


@app.command("import-tree")
def import_tree(
    path: str,
    bin_path: str = typer.Option("", "--bin", help="Target media pool bin path"),
    include_root: bool = typer.Option(False, "--include-root", help="Create a bin for the source folder itself"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without creating bins or importing media"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.import_tree(path, bin_path=bin_path, include_root=include_root, dry_run=dry_run),
        f"Media tree import {'previewed' if dry_run else 'completed'}",
    )


@metadata_app.command("get")
def metadata_get(
    property_name: str | None = typer.Argument(None, help="Clip property name. Omit to return all properties."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.metadata_get(media_id=media_id, property_name=property_name),
        "Media metadata retrieved",
    )


@metadata_app.command("set")
def metadata_set(
    assignment: list[str] = typer.Argument(..., help="Clip property assignment as KEY=VALUE. May be repeated."),
    media_id: str = typer.Option(..., "--media-id", help="Media pool clip id or unique id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without setting clip properties"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.metadata_set(media_id=media_id, properties=_parse_assignments(assignment), dry_run=dry_run),
        f"Media metadata set {'previewed' if dry_run else 'completed'}",
    )


@metadata_app.command("export")
def metadata_export(
    file_path: str,
    media_id: list[str] | None = typer.Option(None, "--media-id", help="Media pool clip id or unique id. May be repeated."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow replacing an existing output file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without exporting metadata"),
) -> None:
    ctx = get_context()
    service = MediaService(ctx.adapter)
    ctx.run(
        lambda: service.metadata_export(file_path=file_path, media_ids=media_id or [], overwrite=overwrite, dry_run=dry_run),
        f"Media metadata export {'previewed' if dry_run else 'completed'}",
    )


def _parse_assignments(assignments: list[str]) -> dict[str, Any]:
    parsed = {}
    for item in assignments:
        if "=" not in item:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Media metadata property must use KEY=VALUE format",
                {"property": item},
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


app.add_typer(metadata_app, name="metadata")
