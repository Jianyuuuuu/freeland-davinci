from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from freeland_davinci.resolve import DavinciError
from freeland_davinci.resolve.paths import ResolvePaths
from freeland_davinci.services.demo import DEMO_PREFIX, DemoService
from freeland_davinci.services.doctor import DoctorService


class FakeManager:
    def __init__(self, projects: list[str] | None = None) -> None:
        self.projects = projects or []
        self.deleted: list[str] = []

    def GetProjectListInCurrentFolder(self) -> list[str]:
        return self.projects

    def GetCurrentProject(self):
        return None

    def DeleteProject(self, name: str) -> bool:
        self.deleted.append(name)
        return True


class FakeDemoAdapter:
    def __init__(self, manager: FakeManager) -> None:
        self.manager = manager

    def project_manager(self) -> FakeManager:
        return self.manager


class FakeDoctorAdapter:
    def __init__(self, paths: ResolvePaths, bridge_error: DavinciError | None = None) -> None:
        self.paths = paths
        self.bridge_error = bridge_error

    def connection_diagnostics(self) -> dict:
        return {"process_state": "not_running", "process_check_performed": True}

    def product(self) -> dict:
        if self.bridge_error:
            raise self.bridge_error
        return {"name": "DaVinci Resolve", "version": "21"}

    def current_project(self):
        raise AssertionError("The doctor must not connect while required local paths are missing")


class FirstRunTests(unittest.TestCase):
    def test_doctor_reports_missing_paths_without_connecting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = FakeDoctorAdapter(ResolvePaths(root / "api", root / "lib", root / "modules"))
            report = DoctorService(adapter).check()  # type: ignore[arg-type]
        self.assertFalse(report["ready"])
        self.assertFalse(report["bridge"]["ready"])
        self.assertIn("Install DaVinci Resolve", report["recommendations"][0])

    def test_demo_plan_never_creates_a_project(self) -> None:
        manager = FakeManager()
        plan = DemoService(FakeDemoAdapter(manager)).start(name="first-run", dry_run=True)  # type: ignore[arg-type]
        self.assertTrue(plan["project"].startswith(DEMO_PREFIX))
        self.assertTrue(plan["would_create"])
        self.assertTrue(plan["dry_run"])
        self.assertEqual(manager.projects, [])

    def test_demo_cleanup_requires_exact_confirmation_and_prefix(self) -> None:
        manager = FakeManager([f"{DEMO_PREFIX}first-run"])
        service = DemoService(FakeDemoAdapter(manager))  # type: ignore[arg-type]
        with self.assertRaises(DavinciError):
            service.cleanup(f"{DEMO_PREFIX}first-run", confirm="wrong")
        with self.assertRaises(DavinciError):
            service.cleanup("real-project", confirm="real-project")
        preview = service.cleanup(f"{DEMO_PREFIX}first-run", confirm=f"{DEMO_PREFIX}first-run", dry_run=True)
        self.assertTrue(preview["would_delete"])
        self.assertEqual(manager.deleted, [])
