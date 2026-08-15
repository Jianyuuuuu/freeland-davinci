from __future__ import annotations

import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.item import ItemService


class ColorService:
    ALBUM_TYPES = ("still", "powergrade")
    GRAPH_SOURCES = ("item", "timeline", "group-pre", "group-post")
    CACHE_VALUES = (-1, 0, 1)
    GRADE_MODES = (0, 1, 2)
    STILL_FORMATS = ("dpx", "cin", "tif", "jpg", "png", "ppm", "bmp", "xpm", "drx")

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def refresh_lut_list(self, dry_run: bool = False) -> dict:
        project = self.adapter.current_project()
        if dry_run:
            return {"would_refresh": True, "dry_run": True}
        if project.RefreshLUTList() is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to refresh Resolve LUT list")
        return {"refreshed": True, "dry_run": False}

    def album_list(self, album_type: str = "still") -> dict:
        album_type = self._validate_album_type(album_type)
        gallery = self._gallery()
        albums = self._albums(gallery, album_type)
        return {
            "album_type": album_type,
            "albums": [self._album_summary(gallery, album, index, album_type) for index, album in enumerate(albums, start=1)],
            "count": len(albums),
        }

    def album_current(self) -> dict:
        gallery = self._gallery()
        album = gallery.GetCurrentStillAlbum()
        if album is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "No current gallery still album is available")
        return {"album_type": "still", "album": self._album_summary(gallery, album, None, "still")}

    def album_create(self, album_type: str = "still", name: str | None = None, dry_run: bool = False) -> dict:
        album_type = self._validate_album_type(album_type)
        name = self._validate_text(name, "name") if name else None
        gallery = self._gallery()
        exists = bool(name and self._find_album(gallery, album_type, name))
        if dry_run:
            return {
                "album_type": album_type,
                "name": name,
                "exists": exists,
                "would_create": not exists,
                "dry_run": True,
            }
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Gallery {album_type} album already exists: {name}")

        create = gallery.CreateGalleryStillAlbum if album_type == "still" else gallery.CreateGalleryPowerGradeAlbum
        album = create()
        if album is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create gallery {album_type} album")
        if name and gallery.SetAlbumName(album, name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename new gallery {album_type} album: {name}")
        return {
            "album_type": album_type,
            "album": self._album_summary(gallery, album, None, album_type),
            "created": True,
            "dry_run": False,
        }

    def album_rename(self, name: str, new_name: str, album_type: str = "still", dry_run: bool = False) -> dict:
        album_type = self._validate_album_type(album_type)
        name = self._validate_text(name, "name")
        new_name = self._validate_text(new_name, "new_name")
        gallery = self._gallery()
        album = self._require_album(gallery, album_type, name)
        exists = bool(self._find_album(gallery, album_type, new_name))

        if dry_run:
            return {
                "album_type": album_type,
                "name": name,
                "new_name": new_name,
                "exists": exists,
                "would_rename": name != new_name and not exists,
                "dry_run": True,
            }
        if exists and name != new_name:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Gallery {album_type} album already exists: {new_name}")
        if name == new_name:
            return {"album_type": album_type, "name": name, "new_name": new_name, "renamed": False, "dry_run": False}
        if gallery.SetAlbumName(album, new_name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename gallery {album_type} album: {name}")
        return {"album_type": album_type, "name": name, "new_name": new_name, "renamed": True, "dry_run": False}

    def still_list(self, album_name: str | None = None, album_type: str = "still") -> dict:
        album_type = self._validate_album_type(album_type)
        gallery, album = self._resolve_album(album_name, album_type)
        stills = self._stills(album)
        return {
            "album_type": album_type,
            "album": self._album_summary(gallery, album, None, album_type),
            "stills": [self._still_summary(album, still, index) for index, still in enumerate(stills, start=1)],
            "count": len(stills),
        }

    def still_import(
        self,
        file_paths: list[str],
        album_name: str | None = None,
        album_type: str = "still",
        dry_run: bool = False,
    ) -> dict:
        paths = [str(self._validate_input_path(path, "file_path")) for path in file_paths]
        if not paths:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one still file path is required")
        gallery, album = self._resolve_album(album_name, album_type)
        if dry_run:
            return {
                "album_type": album_type,
                "album": self._album_summary(gallery, album, None, album_type),
                "paths": paths,
                "would_import": True,
                "dry_run": True,
            }
        if album.ImportStills(paths) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to import gallery stills", {"paths": paths})
        return {
            "album_type": album_type,
            "album": self._album_summary(gallery, album, None, album_type),
            "paths": paths,
            "imported": True,
            "dry_run": False,
        }

    def still_grab(
        self,
        album_name: str | None = None,
        timeline_name: str | None = None,
        timecode: str | None = None,
        label: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        gallery, album = self._resolve_album(album_name, "still")
        timeline = self._resolve_timeline_for_grab(timeline_name)
        timecode = self._validate_text(timecode, "timecode") if timecode else None
        label = self._validate_text(label, "label") if label else None
        if dry_run:
            return {
                "album_type": "still",
                "album": self._album_summary(gallery, album, None, "still"),
                "timeline": self._timeline_summary(timeline),
                "timecode": timecode,
                "label": label,
                "would_grab": True,
                "dry_run": True,
            }

        self._open_color_page()
        self._set_current_still_album(gallery, album, "still")
        self._set_timeline_timecode(timeline, timecode)
        still = self._safe_call(timeline, "GrabStill")
        if still is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to grab gallery still from current timeline clip")
        if label and self._safe_call(album, "SetLabel", still, label) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to label grabbed gallery still: {label}")
        still_index = self._still_index(album, still)
        return {
            "album_type": "still",
            "album": self._album_summary(gallery, album, None, "still"),
            "timeline": self._timeline_summary(timeline),
            "timecode": timecode,
            "still": self._still_summary(album, still, still_index),
            "grabbed": True,
            "dry_run": False,
        }

    def still_grab_all(
        self,
        frame_source: int = 1,
        album_name: str | None = None,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        frame_source = int(frame_source)
        if frame_source not in (1, 2):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "frame_source must be 1 (first frame) or 2 (middle frame)")
        gallery, album = self._resolve_album(album_name, "still")
        timeline = self._resolve_timeline_for_grab(timeline_name)
        if dry_run:
            return {
                "album_type": "still",
                "album": self._album_summary(gallery, album, None, "still"),
                "timeline": self._timeline_summary(timeline),
                "frame_source": frame_source,
                "would_grab_all": True,
                "dry_run": True,
            }

        self._open_color_page()
        self._set_current_still_album(gallery, album, "still")
        grabbed = self._safe_list(self._safe_call(timeline, "GrabAllStills", frame_source))
        if not grabbed:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to grab gallery stills from timeline clips")
        return {
            "album_type": "still",
            "album": self._album_summary(gallery, album, None, "still"),
            "timeline": self._timeline_summary(timeline),
            "frame_source": frame_source,
            "stills": [self._still_summary(album, still, self._still_index(album, still)) for still in grabbed],
            "count": len(grabbed),
            "grabbed": True,
            "dry_run": False,
        }

    def still_export(
        self,
        folder_path: str,
        file_prefix: str,
        export_format: str,
        album_name: str | None = None,
        album_type: str = "still",
        still_indices: list[int] | None = None,
        dry_run: bool = False,
    ) -> dict:
        folder = self._validate_directory(folder_path, "folder_path")
        file_prefix = self._validate_text(file_prefix, "file_prefix")
        export_format = self._validate_format(export_format)
        gallery, album = self._resolve_album(album_name, album_type)
        stills = self._select_stills(album, still_indices)
        if dry_run:
            return {
                "album_type": album_type,
                "album": self._album_summary(gallery, album, None, album_type),
                "folder_path": str(folder),
                "file_prefix": file_prefix,
                "format": export_format,
                "still_indices": still_indices or "all",
                "count": len(stills),
                "would_export": True,
                "dry_run": True,
            }
        fallback, fallback_error = self._export_stills_from_local_gallery_cache(
            folder=folder,
            file_prefix=file_prefix,
            export_format=export_format,
            album_name=self._safe_call(gallery, "GetAlbumName", album),
            album_type=album_type,
            still_indices=still_indices,
        )
        if fallback:
            return {
                "album_type": album_type,
                "album": self._album_summary(gallery, album, None, album_type),
                "folder_path": str(folder),
                "file_prefix": file_prefix,
                "format": export_format,
                "count": fallback["count"],
                "attempts": 0,
                "exported": True,
                "fallback": fallback,
                "dry_run": False,
            }

        attempts = self._export_stills_with_retry(
            gallery=gallery,
            album=album,
            album_type=album_type,
            stills=stills,
            folder_path=str(folder),
            file_prefix=file_prefix,
            export_format=export_format,
            still_indices=still_indices,
        )
        if attempts == 0:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to export gallery stills",
                {
                    "album": self._album_summary(gallery, album, None, album_type),
                    "format": export_format,
                    "count": len(stills),
                    "attempts": 3,
                    "fallback": fallback_error,
                    "hint": "Resolve returned False from GalleryStillAlbum.ExportStills; this can happen with newly grabbed or imported GalleryStill objects in a live Resolve session.",
                },
            )
        return {
            "album_type": album_type,
            "album": self._album_summary(gallery, album, None, album_type),
            "folder_path": str(folder),
            "file_prefix": file_prefix,
            "format": export_format,
            "count": len(stills),
            "attempts": attempts,
            "exported": True,
            "dry_run": False,
        }

    def color_group_list(self) -> dict:
        groups = self._color_groups()
        return {"groups": [self._color_group_summary(group, index) for index, group in enumerate(groups, start=1)], "count": len(groups)}

    def color_group_add(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        project = self.adapter.current_project()
        exists = bool(self._find_color_group(name))
        if dry_run:
            return {"name": name, "exists": exists, "would_add": not exists, "dry_run": True}
        if exists:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Color group already exists: {name}")
        group = project.AddColorGroup(name)
        if group is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add color group: {name}")
        return {"group": self._color_group_summary(group), "added": True, "dry_run": False}

    def color_group_rename(self, name: str, new_name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        new_name = self._validate_text(new_name, "new_name")
        group = self._require_color_group(name)
        exists = bool(self._find_color_group(new_name))
        if dry_run:
            return {"name": name, "new_name": new_name, "exists": exists, "would_rename": name != new_name and not exists, "dry_run": True}
        if exists and name != new_name:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Color group already exists: {new_name}")
        if name == new_name:
            return {"name": name, "new_name": new_name, "renamed": False, "dry_run": False}
        if group.SetName(new_name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename color group: {name}")
        return {"name": name, "new_name": new_name, "renamed": True, "dry_run": False}

    def color_group_delete(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        group = self._require_color_group(name)
        clip_count = len(self._safe_list(self._safe_call(group, "GetClipsInTimeline", self.adapter.current_timeline())))
        if dry_run:
            return {"name": name, "clip_count": clip_count, "would_delete": True, "dry_run": True}
        if self.adapter.current_project().DeleteColorGroup(group) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete color group: {name}")
        return {"name": name, "clip_count": clip_count, "deleted": True, "dry_run": False}

    def graph_info(self, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_count = self._node_count(graph)
        return {
            "source": source,
            "num_nodes": node_count,
            "nodes": [self._node_summary(graph, index) for index in range(1, node_count + 1)],
        }

    def graph_lut_get(self, node_index: int, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        return {"source": source, "node_index": node_index, "lut": graph.GetLUT(node_index)}

    def graph_lut_set(self, node_index: int, lut_path: str, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        lut_path = self._validate_text(lut_path, "lut_path")
        current = self._safe_call(graph, "GetLUT", node_index)
        if dry_run:
            return {
                "source": source,
                "node_index": node_index,
                "lut_path": lut_path,
                "current_lut": current,
                "would_set_lut": True,
                "dry_run": True,
            }
        if graph.SetLUT(node_index, lut_path) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set LUT on node {node_index}")
        return {"source": source, "node_index": node_index, "lut_path": lut_path, "previous_lut": current, "set": True, "dry_run": False}

    def graph_cache_get(self, node_index: int, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        return {"source": source, "node_index": node_index, "cache_mode": graph.GetNodeCacheMode(node_index)}

    def graph_cache_set(self, node_index: int, cache_value: int, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        cache_value = self._validate_cache_value(cache_value)
        current = self._safe_call(graph, "GetNodeCacheMode", node_index)
        if dry_run:
            return {
                "source": source,
                "node_index": node_index,
                "cache_mode": cache_value,
                "current_cache_mode": current,
                "would_set_cache": True,
                "dry_run": True,
            }
        if graph.SetNodeCacheMode(node_index, cache_value) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set cache mode on node {node_index}")
        return {
            "source": source,
            "node_index": node_index,
            "cache_mode": cache_value,
            "previous_cache_mode": current,
            "set": True,
            "dry_run": False,
        }

    def graph_node_label(self, node_index: int, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        return {"source": source, "node_index": node_index, "label": graph.GetNodeLabel(node_index)}

    def graph_node_tools(self, node_index: int, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        tools = self._safe_list(graph.GetToolsInNode(node_index))
        return {"source": source, "node_index": node_index, "tools": tools, "count": len(tools)}

    def graph_node_enabled_set(self, node_index: int, enabled: bool, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        node_index = self._validate_node_index(graph, node_index)
        if dry_run:
            return {"source": source, "node_index": node_index, "enabled": enabled, "would_set_enabled": True, "dry_run": True}
        if graph.SetNodeEnabled(node_index, enabled) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set node enabled state on node {node_index}")
        return {"source": source, "node_index": node_index, "enabled": enabled, "set": True, "dry_run": False}

    def graph_apply_grade_from_drx(self, path: str, grade_mode: int, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        drx_path = self._validate_input_path(path, "path")
        grade_mode = self._validate_grade_mode(grade_mode)
        if dry_run:
            return {
                "source": source,
                "path": str(drx_path),
                "grade_mode": grade_mode,
                "would_apply_grade": True,
                "dry_run": True,
            }
        if graph.ApplyGradeFromDRX(str(drx_path), grade_mode) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to apply DRX grade: {drx_path}")
        return {"source": source, "path": str(drx_path), "grade_mode": grade_mode, "applied": True, "dry_run": False}

    def graph_apply_arri_cdl_lut(self, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        if dry_run:
            return {"source": source, "would_apply_arri_cdl_lut": True, "dry_run": True}
        if graph.ApplyArriCdlLut() is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to apply ARRI CDL and LUT")
        return {"source": source, "applied": True, "dry_run": False}

    def graph_reset_all_grades(self, dry_run: bool = False, **target: Any) -> dict:
        source, graph = self._resolve_graph(**target)
        if dry_run:
            return {"source": source, "would_reset_all_grades": True, "dry_run": True}
        if graph.ResetAllGrades() is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to reset all grades")
        return {"source": source, "reset": True, "dry_run": False}

    def _gallery(self) -> Any:
        gallery = self.adapter.current_project().GetGallery()
        if gallery is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Could not get project gallery")
        return gallery

    def _albums(self, gallery: Any, album_type: str) -> list[Any]:
        albums = gallery.GetGalleryStillAlbums() if album_type == "still" else gallery.GetGalleryPowerGradeAlbums()
        return self._safe_list(albums)

    def _resolve_album(self, album_name: str | None, album_type: str) -> tuple[Any, Any]:
        album_type = self._validate_album_type(album_type)
        gallery = self._gallery()
        if album_name:
            return gallery, self._require_album(gallery, album_type, self._validate_text(album_name, "album_name"))
        if album_type != "still":
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "PowerGrade album operations require --album")
        album = gallery.GetCurrentStillAlbum()
        if album is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "No current gallery still album is available")
        return gallery, album

    def _find_album(self, gallery: Any, album_type: str, name: str) -> Any | None:
        for album in self._albums(gallery, album_type):
            if gallery.GetAlbumName(album) == name:
                return album
        return None

    def _require_album(self, gallery: Any, album_type: str, name: str) -> Any:
        album = self._find_album(gallery, album_type, name)
        if album is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Gallery {album_type} album not found: {name}")
        return album

    def _album_summary(self, gallery: Any, album: Any, index: int | None, album_type: str) -> dict:
        summary = {
            "name": gallery.GetAlbumName(album),
            "album_type": album_type,
            "still_count": len(self._stills(album)),
        }
        if index is not None:
            summary["index"] = index
        return summary

    def _stills(self, album: Any) -> list[Any]:
        return self._safe_list(album.GetStills())

    def _still_summary(self, album: Any, still: Any, index: int) -> dict:
        return {"index": index, "label": self._safe_call(album, "GetLabel", still)}

    def _still_index(self, album: Any, still: Any) -> int:
        stills = self._stills(album)
        for index, candidate in enumerate(stills, start=1):
            if candidate == still:
                return index
        return len(stills)

    def _select_stills(self, album: Any, still_indices: list[int] | None) -> list[Any]:
        stills = self._stills(album)
        if not stills:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Gallery album contains no stills")
        if not still_indices:
            return stills
        selected = []
        for raw_index in still_indices:
            index = self._validate_positive_int(raw_index, "still_index")
            if index > len(stills):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Gallery still index not found: {index}", {"count": len(stills)})
            selected.append(stills[index - 1])
        return selected

    def _export_stills_with_retry(
        self,
        gallery: Any,
        album: Any,
        album_type: str,
        stills: list[Any],
        folder_path: str,
        file_prefix: str,
        export_format: str,
        still_indices: list[int] | None,
    ) -> int:
        for attempt in range(1, 4):
            self._open_color_page()
            self._set_current_still_album(gallery, album, album_type)
            if self._safe_call(album, "ExportStills", stills, folder_path, file_prefix, export_format) is True:
                return attempt
            if attempt < 3:
                time.sleep(0.25)
                stills = self._select_stills(album, still_indices)
        return 0

    def _export_stills_from_local_gallery_cache(
        self,
        folder: Path,
        file_prefix: str,
        export_format: str,
        album_name: str | None,
        album_type: str,
        still_indices: list[int] | None,
    ) -> tuple[dict | None, dict]:
        if album_type != "still":
            return None, {"available": False, "reason": "local gallery cache fallback only supports still albums"}
        if export_format in {"cin", "drx", "xpm"}:
            return None, {"available": False, "reason": f"local gallery cache fallback cannot create {export_format} exports"}

        db_path = self._local_project_db_path()
        if db_path is None:
            return None, {"available": False, "reason": "current project database path could not be resolved"}

        try:
            rows = self._local_gallery_still_rows(db_path, album_name, still_indices)
        except sqlite3.Error as exc:
            return None, {"available": False, "reason": f"could not read local gallery cache metadata: {exc}"}

        if not rows:
            return None, {"available": False, "reason": "no matching local gallery cache stills found", "project_db": str(db_path)}

        exported_files = []
        for output_index, row in enumerate(rows, start=1):
            source = self._find_local_gallery_dpx(row["gallery_path"], row["still_id"])
            if source is None:
                return None, {
                    "available": False,
                    "reason": "local gallery DPX file was not found",
                    "project_db": str(db_path),
                    "still_id": row["still_id"],
                    "gallery_path": row["gallery_path"],
                }
            destination = folder / f"{file_prefix}_{output_index}.{export_format}"
            conversion_error = self._copy_or_convert_gallery_dpx(source, destination, export_format)
            if conversion_error:
                return None, conversion_error | {"project_db": str(db_path), "source": str(source)}
            exported_files.append(str(destination))

        return {
            "method": "local_gallery_cache",
            "project_db": str(db_path),
            "count": len(exported_files),
            "files": exported_files,
        }, {"available": True}

    def _local_project_db_path(self) -> Path | None:
        project_name = self._safe_call(self.adapter.current_project(), "GetName")
        if not project_name:
            return None
        users_root = (
            Path.home()
            / "Library"
            / "Application Support"
            / "Blackmagic Design"
            / "DaVinci Resolve"
            / "Resolve Project Library"
            / "Resolve Projects"
            / "Users"
        )
        if not users_root.exists():
            return None
        candidates = []
        for project_dir in users_root.glob("*/Projects/*"):
            if project_dir.name == project_name:
                db_path = project_dir / "Project.db"
                if db_path.exists():
                    candidates.append(db_path)
        if not candidates:
            return None
        return max(candidates, key=lambda path: path.stat().st_mtime)

    def _local_gallery_still_rows(
        self,
        db_path: Path,
        album_name: str | None,
        still_indices: list[int] | None,
    ) -> list[dict]:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            view = self._local_gallery_view(connection, album_name)
            if view is None:
                return []
            records = connection.execute(
                """
                select
                    r.rowid as row_index,
                    r.Label as label,
                    r.Ref0 as still_id,
                    s.GalleryPath as gallery_path,
                    s.Width as width,
                    s.Height as height
                from "Gallery::GyStillRef" r
                join "Gallery::GyStill" s
                    on s."Gallery::GyStill_id" = r.Ref0
                where r."Gallery::GyView_id" = ?
                order by r.rowid
                """,
                (view["Gallery::GyView_id"],),
            ).fetchall()
        finally:
            connection.close()

        if still_indices:
            selected = []
            for raw_index in still_indices:
                index = self._validate_positive_int(raw_index, "still_index")
                if index > len(records):
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Gallery still index not found: {index}", {"count": len(records)})
                selected.append(records[index - 1])
            records = selected

        return [
            {
                "label": record["label"],
                "still_id": record["still_id"],
                "gallery_path": record["gallery_path"],
                "width": record["width"],
                "height": record["height"],
            }
            for record in records
        ]

    def _local_gallery_view(self, connection: sqlite3.Connection, album_name: str | None) -> sqlite3.Row | None:
        normalized = (album_name or "").strip()
        if normalized:
            row = connection.execute(
                'select * from "Gallery::GyView" where ViewName = ? order by rowid limit 1',
                (normalized,),
            ).fetchone()
            if row is not None:
                return row
        if normalized in {"", "Still 1"}:
            return connection.execute('select * from "Gallery::GyView" order by rowid limit 1').fetchone()
        return None

    def _find_local_gallery_dpx(self, gallery_path: str | None, still_id: str) -> Path | None:
        if not gallery_path or not still_id:
            return None
        root = Path(gallery_path).expanduser()
        if not root.exists():
            return None
        direct = root / f"{still_id}.dpx"
        if direct.exists():
            return direct
        matches = list(root.glob(f"*/{still_id}.dpx"))
        if not matches:
            matches = list(root.rglob(f"{still_id}.dpx"))
        return matches[0] if matches else None

    def _copy_or_convert_gallery_dpx(self, source: Path, destination: Path, export_format: str) -> dict | None:
        if export_format == "dpx":
            shutil.copyfile(source, destination)
            return None

        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            return {"available": False, "reason": f"ffmpeg is required to convert local gallery DPX to {export_format}"}

        completed = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-frames:v",
                "1",
                str(destination),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0 or not destination.exists():
            return {
                "available": False,
                "reason": f"ffmpeg failed to convert local gallery DPX to {export_format}",
                "stderr": completed.stderr[-1000:],
            }
        return None

    def _set_current_still_album(self, gallery: Any, album: Any, album_type: str) -> None:
        if album_type == "still":
            self._safe_call(gallery, "SetCurrentStillAlbum", album)

    def _open_color_page(self) -> None:
        self._safe_call(self.adapter.resolve, "OpenPage", "color")

    def _resolve_timeline_for_grab(self, timeline_name: str | None) -> Any:
        project = self.adapter.current_project()
        timeline = ItemService(self.adapter)._resolve_timeline(timeline_name)
        current = self._safe_call(project, "GetCurrentTimeline")
        if timeline_name and timeline != current and self._safe_call(project, "SetCurrentTimeline", timeline) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to switch timeline for still grab: {timeline_name}")
        return timeline

    def _set_timeline_timecode(self, timeline: Any, timecode: str | None) -> None:
        if timecode and self._safe_call(timeline, "SetCurrentTimecode", timecode) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set timeline timecode for still grab: {timecode}")

    def _timeline_summary(self, timeline: Any) -> dict:
        return {"name": self._safe_call(timeline, "GetName"), "timecode": self._safe_call(timeline, "GetCurrentTimecode")}

    def _color_groups(self) -> list[Any]:
        return self._safe_list(self.adapter.current_project().GetColorGroupsList())

    def _find_color_group(self, name: str) -> Any | None:
        for group in self._color_groups():
            if group.GetName() == name:
                return group
        return None

    def _require_color_group(self, name: str) -> Any:
        group = self._find_color_group(name)
        if group is None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Color group not found: {name}")
        return group

    def _color_group_summary(self, group: Any, index: int | None = None) -> dict:
        summary = {"name": group.GetName()}
        if index is not None:
            summary["index"] = index
        return summary

    def _resolve_graph(
        self,
        source: str = "item",
        timeline_name: str | None = None,
        group_name: str | None = None,
        layer_index: int | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
    ) -> tuple[dict, Any]:
        source = self._validate_graph_source(source)
        if source == "timeline":
            timeline = ItemService(self.adapter)._resolve_timeline(timeline_name)
            graph = timeline.GetNodeGraph()
            return {"type": "timeline", "timeline": self._safe_call(timeline, "GetName")}, self._require_graph(graph)
        if source in ("group-pre", "group-post"):
            if not group_name:
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, "group_name is required for color group graph sources")
            group = self._require_color_group(self._validate_text(group_name, "group_name"))
            graph = group.GetPreClipNodeGraph() if source == "group-pre" else group.GetPostClipNodeGraph()
            return {"type": source, "group": group.GetName()}, self._require_graph(graph)

        item_service = ItemService(self.adapter)
        timeline, item = item_service._target(timeline_name, track_type, track_index, item_index, name, item_id, current)
        layer_index = self._validate_positive_int(layer_index or 1, "layer_index")
        graph = item.GetNodeGraph(layer_index)
        return {
            "type": "item",
            "timeline": self._safe_call(timeline, "GetName"),
            "item": item_service._item_summary(item),
            "layer_index": layer_index,
        }, self._require_graph(graph)

    def _require_graph(self, graph: Any) -> Any:
        if graph is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Color node graph is not available")
        return graph

    def _node_summary(self, graph: Any, node_index: int) -> dict:
        return {
            "index": node_index,
            "label": self._safe_call(graph, "GetNodeLabel", node_index),
            "lut": self._safe_call(graph, "GetLUT", node_index),
            "cache_mode": self._safe_call(graph, "GetNodeCacheMode", node_index),
            "tools": self._safe_list(self._safe_call(graph, "GetToolsInNode", node_index)),
        }

    def _node_count(self, graph: Any) -> int:
        try:
            count = int(graph.GetNumNodes() or 0)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Graph node count is not available") from exc
        return count

    def _validate_node_index(self, graph: Any, node_index: int) -> int:
        node_index = self._validate_positive_int(node_index, "node_index")
        node_count = self._node_count(graph)
        if node_index > node_count:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Graph node index not found: {node_index}", {"num_nodes": node_count})
        return node_index

    def _validate_album_type(self, album_type: str) -> str:
        album_type = self._validate_text(album_type, "album_type").lower()
        if album_type not in self.ALBUM_TYPES:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "album_type must be still or powergrade", {"album_type": album_type})
        return album_type

    def _validate_graph_source(self, source: str) -> str:
        source = self._validate_text(source, "source").lower()
        if source not in self.GRAPH_SOURCES:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Invalid graph source", {"source": source, "valid_sources": list(self.GRAPH_SOURCES)})
        return source

    def _validate_cache_value(self, value: int) -> int:
        value = int(value)
        if value not in self.CACHE_VALUES:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "cache_value must be -1, 0, or 1", {"cache_value": value})
        return value

    def _validate_grade_mode(self, value: int) -> int:
        value = int(value)
        if value not in self.GRADE_MODES:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "grade_mode must be 0, 1, or 2", {"grade_mode": value})
        return value

    def _validate_format(self, value: str) -> str:
        value = self._validate_text(value, "format").lower().lstrip(".")
        if value not in self.STILL_FORMATS:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Unsupported still export format", {"format": value, "valid_formats": list(self.STILL_FORMATS)})
        return value

    def _validate_input_path(self, file_path: str, field: str) -> Path:
        path = Path(self._validate_text(file_path, field)).expanduser().resolve()
        if not path.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} does not exist: {path}")
        return path

    def _validate_directory(self, directory: str, field: str) -> Path:
        path = self._validate_input_path(directory, field)
        if not path.is_dir():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is not a directory: {path}")
        return path

    def _validate_positive_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 1")
        return number

    def _validate_text(self, value: str | None, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        if obj is None:
            return None
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _safe_list(self, value: Any) -> list[Any]:
        if value is None:
            return []
        return list(value)
