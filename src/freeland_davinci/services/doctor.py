"""First-run diagnostics for local DaVinci Resolve automation."""

from __future__ import annotations

import platform
import sys
from typing import Any

from freeland_davinci.resolve import DavinciError, ResolveAdapter


class DoctorService:
    """Report readiness without changing Resolve or opening a project."""

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def check(self) -> dict[str, Any]:
        paths = self.adapter.paths
        path_checks = {
            "scripting_api": {"path": str(paths.api_path), "exists": paths.api_path.exists()},
            "scripting_modules": {"path": str(paths.modules_path), "exists": paths.modules_path.exists()},
            "scripting_library": {"path": str(paths.lib_path), "exists": paths.lib_path.exists()},
        }
        process = self.adapter.connection_diagnostics()
        bridge: dict[str, Any] = {"ready": False, "error": None}
        project: dict[str, Any] = {"open": False, "name": None}

        if all(item["exists"] for item in path_checks.values()):
            try:
                product = self.adapter.product()
                bridge = {"ready": True, "product": product, "error": None}
                try:
                    current_project = self.adapter.current_project()
                    project = {"open": True, "name": current_project.GetName()}
                except DavinciError as exc:
                    project = {"open": False, "name": None, "error": exc.message, "code": exc.code.value}
            except DavinciError as exc:
                bridge = {"ready": False, "error": exc.message, "code": exc.code.value, "details": exc.details}

        recommendations = []
        if not all(item["exists"] for item in path_checks.values()):
            recommendations.append("Install DaVinci Resolve, then run this command again to locate its scripting API.")
        if not bridge["ready"]:
            recommendations.append(
                "Open Resolve and set Preferences > System > General > External scripting using to Local; restart Resolve after changing it."
            )
        if bridge["ready"] and not project["open"]:
            recommendations.append("Open a project, or use `davinci demo start --dry-run` before creating an isolated demo project.")
        if not recommendations:
            recommendations.append("Ready for read-only commands. Use `davinci demo start --dry-run` before your first write operation.")

        return {
            "ready": bool(bridge["ready"] and project["open"]),
            "system": {"platform": platform.system(), "python": sys.version.split()[0]},
            "paths": path_checks,
            "process": process,
            "bridge": bridge,
            "project": project,
            "recommendations": recommendations,
        }
