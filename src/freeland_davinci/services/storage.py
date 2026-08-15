from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class MediaStorageService:
    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def volumes(self) -> dict:
        paths = self.adapter.media_storage().GetMountedVolumeList() or []
        return {"volumes": list(paths), "count": len(paths)}

    def list(self, path: str) -> dict:
        source = self._validate_existing_path(path)
        media_storage = self.adapter.media_storage()
        folders = media_storage.GetSubFolderList(str(source)) or []
        files = media_storage.GetFileList(str(source)) or []
        return {
            "path": str(source),
            "folders": list(folders),
            "files": list(files),
            "folder_count": len(folders),
            "file_count": len(files),
        }

    def reveal(self, path: str, dry_run: bool = False) -> dict:
        source = self._validate_existing_path(path)
        if dry_run:
            return {"path": str(source), "would_reveal": True, "dry_run": True}
        if self.adapter.media_storage().RevealInStorage(str(source)) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to reveal path in media storage: {source}")
        return {"path": str(source), "revealed": True, "dry_run": False}

    def add(self, paths: list[str], bin_path: str | None = None, dry_run: bool = False) -> dict:
        if not paths:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one path is required")
        import_paths = [str(self._validate_existing_path(path)) for path in paths]
        target_parts = self._parse_bin_path(bin_path or "")
        target_folder = self._find_folder(target_parts)
        if target_folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {'/'.join(target_parts)}")
        target_bin = "/".join(target_parts)

        if dry_run:
            return {
                "target_bin": target_bin,
                "paths": import_paths,
                "count": len(import_paths),
                "would_add": True,
                "dry_run": True,
            }

        media_pool = self.adapter.media_pool()
        if hasattr(media_pool, "SetCurrentFolder"):
            media_pool.SetCurrentFolder(target_folder)
        added = self.adapter.media_storage().AddItemListToMediaPool(import_paths)
        if added is None:
            raise DavinciError(ErrorCode.IMPORT_FAILED, "Media storage add returned no clips")
        clips = [self._serialize_clip(clip) for clip in list(added)]
        return {
            "target_bin": target_bin,
            "clips": clips,
            "count": len(clips),
            "dry_run": False,
        }

    def _validate_existing_path(self, path: str) -> Path:
        value = self._validate_text(path, "path")
        source = Path(value).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")
        return source

    def _parse_bin_path(self, path: str) -> list[str]:
        return [part for part in path.split("/") if part and part != "."]

    def _find_folder(self, parts: list[str]) -> Any | None:
        folder = self.adapter.media_pool().GetRootFolder()
        for part in parts:
            folder = self._find_child(folder, part)
            if folder is None:
                return None
        return folder

    def _find_child(self, folder: Any, name: str) -> Any | None:
        for child in folder.GetSubFolderList() or []:
            if child.GetName() == name:
                return child
        return None

    def _serialize_clip(self, clip: Any) -> dict:
        properties = clip.GetClipProperty() or {}
        data = {
            "name": clip.GetName(),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
            "properties": properties,
        }
        for key, output_key in [
            ("File Path", "path"),
            ("Duration", "duration"),
            ("FPS", "fps"),
            ("Type", "type"),
        ]:
            value = properties.get(key)
            if value not in (None, ""):
                data[output_key] = value
        return data

    def _validate_text(self, value: str, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)
