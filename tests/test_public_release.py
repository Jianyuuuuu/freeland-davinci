from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from typer.testing import CliRunner

from freeland_davinci.cli.main import cli
from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.export import ExportService


ROOT = Path(__file__).resolve().parents[1]
RUNNER = CliRunner()
PUBLIC_GROUPS = (
    "app",
    "clip",
    "color",
    "deliver",
    "demo",
    "doctor",
    "export",
    "fairlight",
    "fusion",
    "inspect",
    "item",
    "manual",
    "media",
    "project",
    "render",
    "storage",
    "timeline",
    "timeline-advanced",
)


class PublicReleaseTests(unittest.TestCase):
    def test_top_level_help_exposes_only_supported_groups(self) -> None:
        result = RUNNER.invoke(cli, ["--help"])
        self.assertEqual(result.exit_code, 0, result.output)
        for group in PUBLIC_GROUPS:
            self.assertIn(group, result.output)
        self.assertNotIn("workflow", result.output)

    def test_every_public_group_has_help(self) -> None:
        for group in PUBLIC_GROUPS:
            with self.subTest(group=group):
                result = RUNNER.invoke(cli, [group, "--help"])
                self.assertEqual(result.exit_code, 0, result.output)

    def test_invalid_page_is_rejected_without_connecting_to_resolve(self) -> None:
        adapter = ResolveAdapter(resolve=object())
        with self.assertRaises(DavinciError) as raised:
            adapter.open_page("not-a-resolve-page")
        self.assertEqual(raised.exception.code, ErrorCode.INVALID_ARGUMENT)

    def test_export_refuses_existing_file_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "existing.drp"
            destination.write_text("fixture", encoding="utf-8")
            service = ExportService(adapter=None)  # type: ignore[arg-type]
            with self.assertRaises(DavinciError) as raised:
                service._validate_output_path(str(destination), overwrite=False)
        self.assertEqual(raised.exception.code, ErrorCode.INVALID_ARGUMENT)

    def test_public_tree_has_no_manual_corpus_or_internal_configuration(self) -> None:
        self.assertFalse((ROOT / "registry").exists())
        self.assertFalse((ROOT / "schemas").exists())
        self.assertFalse(any(ROOT.rglob("knowledge_index.json")))

        forbidden = ("/Users/jianyu", "/Users/freeland", "C:\\Users\\jianyu", "aperol", "whisky", "hermes")
        public_files = (ROOT / "README.md", ROOT / "SECURITY.md", ROOT / "CONTRIBUTING.md", ROOT / "pyproject.toml")
        source_files = tuple((ROOT / "src").rglob("*.py"))
        for path in [*public_files, *source_files]:
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            for value in forbidden:
                with self.subTest(path=path, value=value):
                    self.assertNotIn(value.lower(), text)


if __name__ == "__main__":
    unittest.main()
