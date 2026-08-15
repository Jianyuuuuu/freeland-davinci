from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class ProjectService:
    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def list(self) -> dict:
        manager = self.adapter.project_manager()
        projects = self._as_list(manager.GetProjectListInCurrentFolder())
        return {"projects": projects, "count": len(projects)}

    def current(self) -> dict:
        project = self.adapter.current_project()
        return {"project": {"name": project.GetName()}}

    def create(self, name: str, media_location_path: str | None = None, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        manager = self.adapter.project_manager()
        projects = self._project_list(manager)
        exists = name in projects
        media_location = self._validate_directory(media_location_path, "media_location_path") if media_location_path else None

        if dry_run:
            return {
                "project": {"name": name},
                "media_location_path": str(media_location) if media_location else None,
                "exists": exists,
                "would_create": not exists,
                "dry_run": True,
            }
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project already exists in current folder: {name}")

        if media_location:
            project = manager.CreateProject(name, str(media_location))
        else:
            project = manager.CreateProject(name)
        if not project:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create project: {name}")
        return {
            "project": {"name": project.GetName() if hasattr(project, "GetName") else name},
            "media_location_path": str(media_location) if media_location else None,
            "created": True,
            "dry_run": False,
        }

    def open(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        manager = self.adapter.project_manager()
        projects = self._project_list(manager)
        if name not in projects:
            raise DavinciError(ErrorCode.PROJECT_NOT_FOUND, f"Project not found: {name}")
        if dry_run:
            return {"project": {"name": name}, "exists": True, "would_open": True, "dry_run": True}

        project = manager.LoadProject(name)
        if not project:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to open project: {name}")
        return {"project": {"name": name}, "opened": True, "dry_run": False}

    def rename(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        project = self.adapter.current_project()
        current_name = project.GetName()
        projects = self._project_list(self.adapter.project_manager())
        exists = name in projects and name != current_name

        if dry_run:
            return {
                "project": {"name": current_name},
                "new_name": name,
                "exists": exists,
                "would_rename": name != current_name and not exists,
                "dry_run": True,
            }
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project already exists in current folder: {name}")
        if name == current_name:
            return {"project": {"name": current_name}, "new_name": name, "renamed": False, "dry_run": False}
        if not project.SetName(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename project to: {name}")
        return {"project": {"name": current_name}, "new_name": name, "renamed": True, "dry_run": False}

    def save(self) -> dict:
        manager = self.adapter.project_manager()
        project = self.adapter.current_project()
        save_project = getattr(manager, "SaveProject", None)
        saved = bool(save_project()) if save_project else bool(project.SaveProject())
        if not saved:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to save current project")
        return {"project": {"name": project.GetName()}, "saved": True}

    def settings_get(self, setting: str | None = None) -> dict:
        project = self.adapter.current_project()
        if setting is None:
            settings = project.GetSetting() or {}
            count = len(settings) if hasattr(settings, "__len__") else 0
            return {"settings": settings, "count": count}

        setting = self._validate_text(setting, "setting")
        value = project.GetSetting(setting)
        return {"setting": setting, "value": value, "exists": value not in (None, "")}

    def settings_set(self, settings: dict[str, Any], dry_run: bool = False) -> dict:
        settings = self._validate_settings(settings)
        project = self.adapter.current_project()
        current = {key: project.GetSetting(key) for key in settings}

        if dry_run:
            return {"settings": settings, "current": current, "would_set": True, "dry_run": True}

        applied = {}
        for key, value in settings.items():
            if not project.SetSetting(key, value):
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to set project setting: {key}",
                    {"setting": key, "value": value, "current": current.get(key), "applied": applied},
                )
            applied[key] = value
        return {"settings": applied, "set": True, "dry_run": False}

    def preset_list(self) -> dict:
        presets = self.adapter.current_project().GetPresetList() or []
        return {"presets": presets, "names": self._preset_names(presets), "count": len(presets)}

    def preset_set(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        project = self.adapter.current_project()
        presets = project.GetPresetList() or []
        names = self._preset_names(presets)
        exists = name in names
        if dry_run:
            return {"preset": name, "exists": exists, "would_set": exists, "dry_run": True}
        if not exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project preset not found: {name}", {"available_presets": names})
        if not project.SetPreset(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set project preset: {name}")
        return {"preset": name, "set": True, "dry_run": False}

    def folder_current(self) -> dict:
        manager = self.adapter.project_manager()
        return {"folder": manager.GetCurrentFolder()}

    def folder_list(self) -> dict:
        manager = self.adapter.project_manager()
        projects = self._project_list(manager)
        folders = self._folder_list(manager)
        return {
            "folder": manager.GetCurrentFolder(),
            "folders": folders,
            "projects": projects,
            "folder_count": len(folders),
            "project_count": len(projects),
        }

    def folder_create(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        manager = self.adapter.project_manager()
        folders = self._folder_list(manager)
        exists = name in folders
        if dry_run:
            return {"folder": name, "exists": exists, "would_create": not exists, "dry_run": True}
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project folder already exists: {name}")
        if not manager.CreateFolder(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create project folder: {name}")
        return {"folder": name, "created": True, "dry_run": False}

    def folder_open(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        manager = self.adapter.project_manager()
        folders = self._folder_list(manager)
        if name not in folders:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project folder not found: {name}", {"folders": folders})
        if dry_run:
            return {"folder": name, "exists": True, "would_open": True, "dry_run": True}
        if not manager.OpenFolder(name):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to open project folder: {name}")
        return {"folder": manager.GetCurrentFolder(), "opened": True, "dry_run": False}

    def folder_root(self, dry_run: bool = False) -> dict:
        manager = self.adapter.project_manager()
        current = manager.GetCurrentFolder()
        if dry_run:
            return {"folder": current, "would_open_root": True, "dry_run": True}
        if not manager.GotoRootFolder():
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to open root project folder")
        return {"folder": manager.GetCurrentFolder(), "opened": True, "dry_run": False}

    def folder_parent(self, dry_run: bool = False) -> dict:
        manager = self.adapter.project_manager()
        current = manager.GetCurrentFolder()
        if dry_run:
            return {"folder": current, "would_open_parent": True, "dry_run": True}
        if not manager.GotoParentFolder():
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to open parent project folder")
        return {"folder": manager.GetCurrentFolder(), "opened": True, "dry_run": False}

    def import_project(self, file_path: str, project_name: str | None = None, dry_run: bool = False) -> dict:
        path = self._validate_input_path(file_path, "file_path")
        project_name = self._validate_text(project_name, "project_name") if project_name else None
        exists = project_name in self._project_list(self.adapter.project_manager()) if project_name else False

        if dry_run:
            return {
                "path": str(path),
                "project_name": project_name,
                "exists": exists,
                "would_import": not exists,
                "dry_run": True,
            }
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project already exists in current folder: {project_name}")

        manager = self.adapter.project_manager()
        imported = manager.ImportProject(str(path), project_name) if project_name else manager.ImportProject(str(path))
        if not imported:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to import project: {path}")
        return {"path": str(path), "project_name": project_name, "imported": True, "dry_run": False}

    def restore_project(self, file_path: str, project_name: str | None = None, dry_run: bool = False) -> dict:
        path = self._validate_input_path(file_path, "file_path")
        project_name = self._validate_text(project_name, "project_name") if project_name else None
        exists = project_name in self._project_list(self.adapter.project_manager()) if project_name else False

        if dry_run:
            return {
                "path": str(path),
                "project_name": project_name,
                "exists": exists,
                "would_restore": not exists,
                "dry_run": True,
            }
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Project already exists in current folder: {project_name}")

        manager = self.adapter.project_manager()
        restored = manager.RestoreProject(str(path), project_name) if project_name else manager.RestoreProject(str(path))
        if not restored:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to restore project: {path}")
        return {"path": str(path), "project_name": project_name, "restored": True, "dry_run": False}

    def archive(
        self,
        file_path: str,
        project_name: str | None = None,
        archive_src_media: bool = True,
        archive_render_cache: bool = True,
        archive_proxy_media: bool = False,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        project = self.adapter.current_project()
        requested_project = project_name is not None
        project_name = self._validate_text(project_name, "project_name") if requested_project else project.GetName()
        projects = self._project_list(self.adapter.project_manager())
        if project_name not in projects:
            if dry_run and not requested_project and project_name == project.GetName():
                projects = [project_name, *projects]
            else:
                raise DavinciError(ErrorCode.PROJECT_NOT_FOUND, f"Project not found: {project_name}")

        archive_options = {
            "archive_src_media": archive_src_media,
            "archive_render_cache": archive_render_cache,
            "archive_proxy_media": archive_proxy_media,
        }
        if dry_run:
            return {
                "project": project_name,
                "path": str(output),
                "overwrite": overwrite,
                **archive_options,
                "would_archive": True,
                "dry_run": True,
            }

        if not self.adapter.project_manager().ArchiveProject(
            project_name,
            str(output),
            archive_src_media,
            archive_render_cache,
            archive_proxy_media,
        ):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to archive project: {project_name}")
        return {
            "project": project_name,
            "path": str(output),
            **archive_options,
            "archived": True,
            "dry_run": False,
        }

    def database_current(self) -> dict:
        database = self.adapter.project_manager().GetCurrentDatabase() or {}
        return {"database": database}

    def database_list(self) -> dict:
        databases = self.adapter.project_manager().GetDatabaseList() or []
        return {"databases": databases, "count": len(databases)}

    def _project_list(self, manager: Any) -> list[str]:
        return [str(project) for project in self._as_list(manager.GetProjectListInCurrentFolder())]

    def _folder_list(self, manager: Any) -> list[str]:
        return [str(folder) for folder in self._as_list(manager.GetFolderListInCurrentFolder())]

    def _as_list(self, value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, dict):
            return list(value.keys())
        return list(value)

    def _preset_names(self, presets: Any) -> list[str]:
        names = []
        if isinstance(presets, dict):
            names.extend(str(name) for name in presets.keys())
            values = presets.values()
        else:
            values = presets
        for preset in values:
            if isinstance(preset, str):
                names.append(preset)
            elif isinstance(preset, dict):
                name = (
                    preset.get("Name")
                    or preset.get("name")
                    or preset.get("PresetName")
                    or preset.get("presetName")
                    or preset.get("preset_name")
                )
                if name:
                    names.append(str(name))
        return names

    def _validate_settings(self, settings: dict[str, Any]) -> dict[str, str]:
        if not settings:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one project setting is required")
        validated = {}
        for key, value in settings.items():
            validated[self._validate_text(key, "setting key")] = self._validate_text(str(value), f"setting {key}")
        return validated

    def _validate_input_path(self, file_path: str, field: str) -> Path:
        value = self._validate_text(file_path, field)
        path = Path(value).expanduser().resolve()
        if not path.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} does not exist: {path}")
        return path

    def _validate_directory(self, directory: str, field: str) -> Path:
        path = self._validate_input_path(directory, field)
        if not path.is_dir():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is not a directory: {path}")
        return path

    def _validate_output_path(self, file_path: str, overwrite: bool) -> Path:
        value = self._validate_text(file_path, "file_path")
        output = Path(value).expanduser().resolve()
        if not output.parent.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Output directory does not exist: {output.parent}")
        if output.exists() and not overwrite:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Output path already exists: {output}",
                {"hint": "Pass --overwrite to allow replacing it."},
            )
        return output

    def _validate_text(self, value: str | None, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value
