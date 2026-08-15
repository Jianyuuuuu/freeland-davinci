import typer

from .app import app as app_app
from .clip import app as clip_app
from .color import app as color_app
from .deliver import app as deliver_app
from .demo import app as demo_app
from .doctor import app as doctor_app
from .export import app as export_app
from .fairlight import app as fairlight_app
from .fusion import app as fusion_app
from .inspect import app as inspect_app
from .item import app as item_app
from .manual import app as manual_app
from .media import app as media_app
from .project import app as project_app
from .render import app as render_app
from .storage import app as storage_app
from .timeline import app as timeline_app
from .timeline_advanced import app as timeline_advanced_app

cli = typer.Typer(
    name="davinci",
    help="DaVinci Resolve CLI primitives",
    add_completion=False,
)

cli.add_typer(app_app, name="app")
cli.add_typer(clip_app, name="clip")
cli.add_typer(color_app, name="color")
cli.add_typer(deliver_app, name="deliver")
cli.add_typer(demo_app, name="demo")
cli.add_typer(doctor_app, name="doctor")
cli.add_typer(export_app, name="export")
cli.add_typer(fairlight_app, name="fairlight")
cli.add_typer(fusion_app, name="fusion")
cli.add_typer(media_app, name="media")
cli.add_typer(project_app, name="project")
cli.add_typer(render_app, name="render")
cli.add_typer(storage_app, name="storage")
cli.add_typer(timeline_app, name="timeline")
cli.add_typer(timeline_advanced_app, name="timeline-advanced")
cli.add_typer(inspect_app, name="inspect")
cli.add_typer(item_app, name="item")
cli.add_typer(manual_app, name="manual")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
