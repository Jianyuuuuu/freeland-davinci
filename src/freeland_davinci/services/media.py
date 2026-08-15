from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class MediaService:
    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def pool_id(self) -> dict:
        unique_id = self._safe_call(self.adapter.media_pool(), "GetUniqueId")
        return {"unique_id": unique_id}

    def bin_list(self) -> dict:
        root = self._root_folder()
        tree = self._serialize_folder(root, path="")
        return {"root": tree}

    def bin_create(self, path: str, dry_run: bool = False) -> dict:
        parts = self._parse_bin_path(path)
        existing = self._find_folder(parts)
        if dry_run:
            return {
                "path": "/".join(parts),
                "exists": existing is not None,
                "would_create": [] if existing else self._missing_parts(parts),
                "dry_run": True,
            }

        folder = self._ensure_folder(parts)
        return {
            "bin": self._folder_summary(folder, "/".join(parts)),
            "created": existing is None,
            "dry_run": False,
        }

    def list(self, bin_path: str | None = None) -> dict:
        parts = self._parse_bin_path(bin_path or "")
        folder = self._find_folder(parts)
        if folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {'/'.join(parts)}")

        clips = [self._serialize_clip(clip) for clip in (folder.GetClipList() or [])]
        return {"bin": self._folder_summary(folder, "/".join(parts)), "clips": clips, "count": len(clips)}

    def ids(self) -> dict:
        """Return the stable identity set for every Media Pool record.

        This is intentionally read-only and project-wide so isolated workflows
        can take a before/after snapshot without depending on the current bin.
        """

        clips = [self._serialize_clip(clip) for clip in self._all_clips()]
        media_ids = sorted(
            {
                str(clip["media_id"])
                for clip in clips
                if isinstance(clip.get("media_id"), str) and clip["media_id"]
            }
        )
        return {"media_ids": media_ids, "count": len(media_ids)}

    def delete_exact(self, media_ids: list[str], dry_run: bool = False) -> dict:
        """Delete only explicitly identified Media Pool records and verify absence.

        This low-level primitive is for ownership-aware rollback and isolated
        validation cleanup. Callers must derive the IDs from records created by
        their own run; broad bin or path based deletion is deliberately absent.
        """

        clips = self._resolve_clips(media_ids)
        identities = [self._clip_identity(clip) for clip in clips]
        resolved_ids = [str(identity["media_id"]) for identity in identities]
        if dry_run:
            return {
                "clips": identities,
                "media_ids": resolved_ids,
                "would_delete": True,
                "verified": False,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "DeleteClips", clips) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to delete exact Media Pool records",
                {"media_ids": resolved_ids},
            )
        remaining = [media_id for media_id in resolved_ids if self._find_clip(media_id) is not None]
        if remaining:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Media Pool records still exist after DeleteClips",
                {"media_ids": resolved_ids, "remaining_media_ids": remaining},
            )
        return {
            "clips": identities,
            "media_ids": resolved_ids,
            "deleted": True,
            "verified": True,
            "dry_run": False,
        }

    def bin_current(self) -> dict:
        media_pool = self.adapter.media_pool()
        folder = self._safe_call(media_pool, "GetCurrentFolder") or self._root_folder()
        path = self._folder_path(folder)
        return {"bin": self._folder_summary(folder, path)}

    def bin_open(self, path: str, dry_run: bool = False) -> dict:
        parts = self._parse_bin_path(path)
        folder = self._find_folder(parts)
        bin_path = "/".join(parts)
        if folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {bin_path}")

        current = self.bin_current()["bin"]
        if dry_run:
            return {"bin": self._folder_summary(folder, bin_path), "current_bin": current, "would_open": True, "dry_run": True}

        if self._safe_call(self.adapter.media_pool(), "SetCurrentFolder", folder) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to open media pool bin: {bin_path}")
        return {"bin": self._folder_summary(folder, bin_path), "opened": True, "dry_run": False}

    def relink(self, media_id: str, path: str, dry_run: bool = False) -> dict:
        media_id = self._validate_text(media_id, "media_id")
        clip = self._find_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")

        source = Path(path).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")
        folder_path = str(source if source.is_dir() else source.parent)
        current_path = (self._safe_call(clip, "GetClipProperty", "File Path") or "") or None

        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "path": str(source),
                "folder_path": folder_path,
                "current_path": current_path,
                "would_relink": True,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "RelinkClips", [clip], folder_path) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to relink media pool clip: {media_id}",
                {"media_id": media_id, "folder_path": folder_path},
            )

        return {
            "clip": self._clip_identity(clip),
            "path": str(source),
            "folder_path": folder_path,
            "previous_path": current_path,
            "new_path": self._safe_call(clip, "GetClipProperty", "File Path"),
            "relinked": True,
            "dry_run": False,
        }

    def metadata_get(self, media_id: str, property_name: str | None = None) -> dict:
        media_id = self._validate_text(media_id, "media_id")
        clip = self._find_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
        if property_name:
            property_name = self._validate_text(property_name, "property_name")
            return {
                "clip": self._clip_identity(clip),
                "property": property_name,
                "value": self._safe_call(clip, "GetClipProperty", property_name),
            }
        return {"clip": self._clip_identity(clip), "properties": self._safe_call(clip, "GetClipProperty") or {}}

    def metadata_set(self, media_id: str, properties: dict[str, Any], dry_run: bool = False) -> dict:
        media_id = self._validate_text(media_id, "media_id")
        properties = self._validate_properties(properties)
        clip = self._find_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
        before = {key: self._safe_call(clip, "GetClipProperty", key) for key in properties}

        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "properties": properties,
                "current_values": before,
                "would_set": True,
                "dry_run": True,
            }

        failed = []
        for key, value in properties.items():
            if self._safe_call(clip, "SetClipProperty", key, value) is not True:
                failed.append(key)
        if failed:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to set one or more media clip properties",
                {"media_id": media_id, "failed_properties": failed, "requested_properties": properties},
            )

        after = {key: self._safe_call(clip, "GetClipProperty", key) for key in properties}
        return {
            "clip": self._clip_identity(clip),
            "properties": after,
            "previous_values": before,
            "set": True,
            "dry_run": False,
        }

    def metadata_export(
        self,
        file_path: str,
        media_ids: list[str] | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        output = self._validate_output_path(file_path, overwrite=overwrite)
        explicit_ids = media_ids is not None and len(media_ids) > 0
        clips = self._resolve_clips(media_ids or []) if explicit_ids else self._all_clips()

        if dry_run:
            return {
                "path": str(output),
                "clips": [self._clip_identity(clip) for clip in clips],
                "count": len(clips),
                "overwrite": overwrite,
                "would_export": True,
                "dry_run": True,
            }

        media_pool = self.adapter.media_pool()
        if explicit_ids:
            exported = self._safe_call(media_pool, "ExportMetadata", str(output), clips)
        else:
            exported = self._safe_call(media_pool, "ExportMetadata", str(output))
        if exported is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to export media metadata: {output}")
        return {
            "path": str(output),
            "clips": [self._clip_identity(clip) for clip in clips],
            "count": len(clips),
            "exported": True,
            "dry_run": False,
        }

    def selected(self) -> dict:
        selected = self._as_list(self._safe_call(self.adapter.media_pool(), "GetSelectedClips"))
        clips = [self._serialize_clip(clip) for clip in selected]
        return {"clips": clips, "count": len(clips)}

    def select(self, media_id: str, dry_run: bool = False) -> dict:
        media_id = self._validate_text(media_id, "media_id")
        clip = self._find_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
        current = [self._clip_identity(selected) for selected in self._as_list(self._safe_call(self.adapter.media_pool(), "GetSelectedClips"))]

        if dry_run:
            return {"clip": self._clip_identity(clip), "current_selection": current, "would_select": True, "dry_run": True}

        if self._safe_call(self.adapter.media_pool(), "SetSelectedClip", clip) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to select media pool clip: {media_id}")
        return {"clip": self._clip_identity(clip), "selected": True, "dry_run": False}

    def move_clips(self, media_ids: list[str], bin_path: str, dry_run: bool = False) -> dict:
        clips = self._resolve_clips(media_ids)
        target_parts = self._parse_bin_path(bin_path)
        target_folder = self._find_folder(target_parts)
        target_path = "/".join(target_parts)
        if target_folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Target bin not found: {target_path}")

        if dry_run:
            return {
                "clips": [self._clip_identity(clip) for clip in clips],
                "target_bin": self._folder_summary(target_folder, target_path),
                "would_move": True,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "MoveClips", clips, target_folder) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to move media pool clips", {"target_bin": target_path})
        return {
            "clips": [self._clip_identity(clip) for clip in clips],
            "target_bin": self._folder_summary(target_folder, target_path),
            "moved": True,
            "dry_run": False,
        }

    def bin_move(self, path: str, target_bin_path: str, dry_run: bool = False) -> dict:
        source_parts = self._parse_bin_path(path)
        target_parts = self._parse_bin_path(target_bin_path)
        if not source_parts:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Cannot move the media pool root bin")

        source_path = "/".join(source_parts)
        target_path = "/".join(target_parts)
        if source_parts == target_parts:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Cannot move a bin into itself", {"path": source_path})
        if target_parts[: len(source_parts)] == source_parts:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Cannot move a bin into one of its descendants",
                {"path": source_path, "target_bin": target_path},
            )

        source_folder = self._find_folder(source_parts)
        target_folder = self._find_folder(target_parts)
        if source_folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Source bin not found: {source_path}")
        if target_folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Target bin not found: {target_path}")

        if dry_run:
            return {
                "bin": self._folder_summary(source_folder, source_path),
                "target_bin": self._folder_summary(target_folder, target_path),
                "would_move": True,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "MoveFolders", [source_folder], target_folder) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to move media pool bin: {source_path}")
        return {
            "bin": self._folder_summary(source_folder, self._join_bin_path(target_path, source_folder.GetName())),
            "target_bin": self._folder_summary(target_folder, target_path),
            "moved": True,
            "dry_run": False,
        }

    def unlink(self, media_ids: list[str], dry_run: bool = False) -> dict:
        clips = self._resolve_clips(media_ids)
        current_paths = {self._clip_identity(clip)["media_id"]: self._safe_call(clip, "GetClipProperty", "File Path") for clip in clips}

        if dry_run:
            return {
                "clips": [self._clip_identity(clip) for clip in clips],
                "current_paths": current_paths,
                "would_unlink": True,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "UnlinkClips", clips) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to unlink media pool clips")
        return {
            "clips": [self._clip_identity(clip) for clip in clips],
            "previous_paths": current_paths,
            "unlinked": True,
            "dry_run": False,
        }

    def import_folder(self, file_path: str, source_clips_path: str | None = None, dry_run: bool = False) -> dict:
        source = self._validate_input_path(file_path, "file_path")
        clips_path = self._validate_directory(source_clips_path, "source_clips_path") if source_clips_path else None

        if dry_run:
            return {
                "path": str(source),
                "source_clips_path": str(clips_path) if clips_path else "",
                "would_import": True,
                "dry_run": True,
            }

        imported = self._safe_call(self.adapter.media_pool(), "ImportFolderFromFile", str(source), str(clips_path) if clips_path else "")
        if imported is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to import media pool folder from file: {source}")
        return {"path": str(source), "source_clips_path": str(clips_path) if clips_path else "", "imported": True, "dry_run": False}

    def import_media(
        self,
        path: str,
        bin_path: str | None = None,
        recursive: bool = True,
        dry_run: bool = False,
        include_raw_items: bool = False,
    ) -> dict:
        target_parts = self._parse_bin_path(bin_path or "")
        target_folder = self._find_folder(target_parts)
        if target_folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {'/'.join(target_parts)}")

        import_paths = self._resolve_import_paths(path, recursive)
        if dry_run:
            return {
                "target_bin": "/".join(target_parts),
                "paths": import_paths,
                "count": len(import_paths),
                "dry_run": True,
            }

        media_pool = self.adapter.media_pool()
        if hasattr(media_pool, "SetCurrentFolder"):
            media_pool.SetCurrentFolder(target_folder)

        imported = media_pool.ImportMedia(import_paths)
        if imported is None or len(imported) != len(import_paths):
            raise DavinciError(ErrorCode.IMPORT_FAILED, f"Import failed: {path}")

        clips = [self._serialize_clip(clip, include_raw_item=include_raw_items) for clip in imported]
        return {
            "target_bin": "/".join(target_parts),
            "clips": clips,
            "count": len(clips),
            "dry_run": False,
        }

    def import_tree(
        self,
        path: str,
        bin_path: str | None = None,
        include_root: bool = False,
        dry_run: bool = False,
        include_raw_items: bool = False,
    ) -> dict:
        target_parts = self._parse_bin_path(bin_path or "")
        source, groups = self._resolve_import_groups(path, target_parts, include_root)
        planned_bins = [group["bin_path"] for group in groups]
        would_create_bins = self._missing_bins_for_paths(planned_bins)
        total_files = sum(len(group["paths"]) for group in groups)

        if dry_run:
            return {
                "source": str(source),
                "target_bin": "/".join(target_parts),
                "include_root": include_root,
                "groups": groups,
                "group_count": len(groups),
                "count": total_files,
                "would_create_bins": would_create_bins,
                "dry_run": True,
            }

        media_pool = self.adapter.media_pool()
        imported_groups = []
        for group in groups:
            folder = self._ensure_folder(self._parse_bin_path(group["bin_path"]))
            if hasattr(media_pool, "SetCurrentFolder"):
                media_pool.SetCurrentFolder(folder)
            imported = media_pool.ImportMedia(group["paths"])
            if imported is None or len(imported) != len(group["paths"]):
                raise DavinciError(ErrorCode.IMPORT_FAILED, f"Import failed: {group['bin_path']}")
            imported_groups.append(
                {
                    "bin_path": group["bin_path"],
                    "paths": group["paths"],
                    "clips": [self._serialize_clip(clip, include_raw_item=include_raw_items) for clip in imported],
                    "count": len(imported),
                }
            )

        return {
            "source": str(source),
            "target_bin": "/".join(target_parts),
            "include_root": include_root,
            "groups": imported_groups,
            "group_count": len(imported_groups),
            "count": sum(group["count"] for group in imported_groups),
            "created_bins": would_create_bins,
            "dry_run": False,
        }

    def _root_folder(self) -> Any:
        return self.adapter.media_pool().GetRootFolder()

    def _find_clip(self, media_id: str) -> Any | None:
        return self._find_clip_in_folder(self._root_folder(), media_id)

    def _find_clip_in_folder(self, folder: Any, media_id: str) -> Any | None:
        for clip in folder.GetClipList() or []:
            if self._safe_call(clip, "GetMediaId") == media_id or self._safe_call(clip, "GetUniqueId") == media_id:
                return clip
        for child in folder.GetSubFolderList() or []:
            found = self._find_clip_in_folder(child, media_id)
            if found is not None:
                return found
        return None

    def _parse_bin_path(self, path: str) -> list[str]:
        return [part for part in path.split("/") if part and part != "."]

    def _find_folder(self, parts: list[str]) -> Any | None:
        folder = self._root_folder()
        for part in parts:
            folder = self._find_child(folder, part)
            if folder is None:
                return None
        return folder

    def _ensure_folder(self, parts: list[str]) -> Any:
        media_pool = self.adapter.media_pool()
        folder = self._root_folder()
        for part in parts:
            child = self._find_child(folder, part)
            if child is None:
                child = media_pool.AddSubFolder(folder, part)
                if child is None:
                    raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create bin: {part}")
            folder = child
        return folder

    def _find_child(self, folder: Any, name: str) -> Any | None:
        for child in folder.GetSubFolderList() or []:
            if child.GetName() == name:
                return child
        return None

    def _folder_path(self, target_folder: Any) -> str:
        found = self._find_folder_path(self._root_folder(), target_folder, [])
        if found is None:
            target_name = self._safe_call(target_folder, "GetName")
            found = self._find_folder_path_by_name(self._root_folder(), target_name, []) if target_name else None
        return "/".join(found or [])

    def _find_folder_path(self, folder: Any, target_folder: Any, parts: list[str]) -> list[str] | None:
        if folder is target_folder or folder == target_folder:
            return parts
        for child in folder.GetSubFolderList() or []:
            found = self._find_folder_path(child, target_folder, [*parts, child.GetName()])
            if found is not None:
                return found
        return None

    def _find_folder_path_by_name(self, folder: Any, target_name: str, parts: list[str]) -> list[str] | None:
        if folder.GetName() == target_name:
            return parts
        for child in folder.GetSubFolderList() or []:
            found = self._find_folder_path_by_name(child, target_name, [*parts, child.GetName()])
            if found is not None:
                return found
        return None

    def _join_bin_path(self, *parts: str) -> str:
        return "/".join(part for part in parts if part)

    def _missing_parts(self, parts: list[str]) -> list[str]:
        folder = self._root_folder()
        missing = []
        prefix = []
        for part in parts:
            prefix.append(part)
            if folder is None:
                missing.append("/".join(prefix))
                continue
            child = self._find_child(folder, part)
            if child is None:
                missing.append("/".join(prefix))
                folder = None
                continue
            folder = child
        return missing

    def _serialize_folder(self, folder: Any, path: str) -> dict:
        children = []
        for child in folder.GetSubFolderList() or []:
            child_path = "/".join([segment for segment in [path, child.GetName()] if segment])
            children.append(self._serialize_folder(child, child_path))

        clips = folder.GetClipList() or []
        return {
            "name": folder.GetName(),
            "path": path,
            "clip_count": len(clips),
            "children": children,
        }

    def _folder_summary(self, folder: Any, path: str) -> dict:
        return {
            "name": folder.GetName(),
            "path": path,
            "clip_count": len(folder.GetClipList() or []),
            "child_count": len(folder.GetSubFolderList() or []),
        }

    def _serialize_clip(self, clip: Any, include_raw_item: bool = False) -> dict:
        properties = clip.GetClipProperty() or {}
        data = {
            "name": clip.GetName(),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
            "properties": properties,
        }
        if include_raw_item:
            data["_media_pool_item"] = clip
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

    def _clip_identity(self, clip: Any) -> dict:
        return {
            "name": self._safe_call(clip, "GetName"),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
        }

    def _resolve_clips(self, media_ids: list[str]) -> list[Any]:
        if not media_ids:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one media_id is required")

        clips = []
        missing = []
        seen = set()
        for media_id in media_ids:
            media_id = self._validate_text(media_id, "media_id")
            if media_id in seen:
                continue
            seen.add(media_id)
            clip = self._find_clip(media_id)
            if clip is None:
                missing.append(media_id)
            else:
                clips.append(clip)

        if missing:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, "One or more media pool clips were not found", {"missing_media_ids": missing})
        return clips

    def _all_clips(self) -> list[Any]:
        return self._all_clips_in_folder(self._root_folder())

    def _all_clips_in_folder(self, folder: Any) -> list[Any]:
        clips = list(folder.GetClipList() or [])
        for child in folder.GetSubFolderList() or []:
            clips.extend(self._all_clips_in_folder(child))
        return clips

    def _validate_properties(self, properties: dict[str, Any]) -> dict[str, Any]:
        if not properties:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one property is required")
        validated = {}
        for key, value in properties.items():
            validated[self._validate_text(key, "property key")] = value
        return validated

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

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
                f"Output file already exists: {output}",
                {"hint": "Pass --overwrite to allow replacing it."},
            )
        return output

    def _as_list(self, value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, dict):
            return list(value.values())
        return list(value)

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _resolve_import_paths(self, path: str, recursive: bool) -> list[str]:
        source = Path(path).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")

        if source.is_file():
            return [str(source)]

        if recursive:
            files = [item for item in source.rglob("*") if item.is_file()]
        else:
            files = [item for item in source.iterdir() if item.is_file()]

        return [str(item) for item in sorted(files)]

    def _resolve_import_groups(self, path: str, target_parts: list[str], include_root: bool) -> tuple[Path, list[dict]]:
        source = Path(path).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")

        if source.is_file():
            return source, [{"bin_path": "/".join(target_parts), "paths": [str(source)], "count": 1}]

        files = sorted(item for item in source.rglob("*") if item.is_file())
        grouped: dict[str, list[str]] = {}
        for file_path in files:
            relative_parent = file_path.parent.relative_to(source)
            bin_parts = list(target_parts)
            if include_root:
                bin_parts.append(source.name)
            if str(relative_parent) != ".":
                bin_parts.extend(relative_parent.parts)
            bin_path = "/".join(bin_parts)
            grouped.setdefault(bin_path, []).append(str(file_path))

        return source, [
            {"bin_path": bin_path, "paths": paths, "count": len(paths)}
            for bin_path, paths in sorted(grouped.items(), key=lambda item: item[0])
        ]

    def _missing_bins_for_paths(self, bin_paths: list[str]) -> list[str]:
        missing = []
        seen = set()
        for bin_path in bin_paths:
            for path in self._missing_parts(self._parse_bin_path(bin_path)):
                if path not in seen:
                    seen.add(path)
                    missing.append(path)
        return missing
