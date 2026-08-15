from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class ClipService:
    MARK_TYPES = ("all", "video", "audio")

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def info(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        return {"clip": self._serialize_clip(clip)}

    def rename(self, media_id: str, name: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        name = self._validate_text(name, "name")
        current_name = self._safe_call(clip, "GetName")
        if dry_run:
            return {"clip": self._clip_identity(clip), "name": name, "current_name": current_name, "would_rename": True, "dry_run": True}

        if self._safe_call(clip, "SetName", name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename media pool clip: {media_id}")
        return {
            "clip": self._clip_identity(clip),
            "previous_name": current_name,
            "renamed": True,
            "dry_run": False,
        }

    def metadata_get(self, media_id: str, key: str | None = None, third_party: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        method = "GetThirdPartyMetadata" if third_party else "GetMetadata"
        if key:
            key = self._validate_text(key, "key")
            return {"clip": self._clip_identity(clip), "key": key, "third_party": third_party, "value": self._safe_call(clip, method, key)}
        return {"clip": self._clip_identity(clip), "third_party": third_party, "metadata": self._safe_call(clip, method) or {}}

    def metadata_set(self, media_id: str, metadata: dict[str, Any], third_party: bool = False, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        metadata = self._validate_mapping(metadata, "metadata")
        get_method = "GetThirdPartyMetadata" if third_party else "GetMetadata"
        set_method = "SetThirdPartyMetadata" if third_party else "SetMetadata"
        before = {key: self._safe_call(clip, get_method, key) for key in metadata}
        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "third_party": third_party,
                "metadata": metadata,
                "current_values": before,
                "would_set": True,
                "dry_run": True,
            }

        if self._safe_call(clip, set_method, metadata) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to set media pool item metadata",
                {"media_id": media_id, "third_party": third_party, "metadata": metadata},
            )
        after = {key: self._safe_call(clip, get_method, key) for key in metadata}
        return {
            "clip": self._clip_identity(clip),
            "third_party": third_party,
            "metadata": after,
            "previous_values": before,
            "set": True,
            "dry_run": False,
        }

    def markers_list(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        markers = self._normalize_markers(self._safe_call(clip, "GetMarkers") or {})
        return {"clip": self._clip_identity(clip), "markers": markers, "count": len(markers)}

    def marker_add(
        self,
        media_id: str,
        frame: float,
        color: str,
        name: str,
        note: str = "",
        duration: float = 1.0,
        custom_data: str = "",
        dry_run: bool = False,
    ) -> dict:
        clip = self._resolve_clip(media_id)
        frame = self._validate_frame(frame, "frame")
        color = self._validate_text(color, "color")
        name = self._validate_text(name, "name")
        note = str(note or "")
        duration = self._validate_frame(duration, "duration")
        custom_data = str(custom_data or "")
        marker = {"frame": frame, "color": color, "name": name, "note": note, "duration": duration, "customData": custom_data}
        if dry_run:
            return {"clip": self._clip_identity(clip), "marker": marker, "would_add": True, "dry_run": True}

        if self._safe_call(clip, "AddMarker", frame, color, name, note, duration, custom_data) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add marker to media pool clip: {media_id}")
        return {"clip": self._clip_identity(clip), "marker": marker, "added": True, "dry_run": False}

    def marker_get_by_custom_data(self, media_id: str, custom_data: str) -> dict:
        clip = self._resolve_clip(media_id)
        custom_data = self._validate_text(custom_data, "custom_data")
        marker = self._safe_call(clip, "GetMarkerByCustomData", custom_data)
        if not marker:
            raise DavinciError(ErrorCode.MARKER_NOT_FOUND, f"Marker not found by custom data: {custom_data}")
        return {"clip": self._clip_identity(clip), "custom_data": custom_data, "marker": marker}

    def marker_custom_data_get(self, media_id: str, frame: float) -> dict:
        clip = self._resolve_clip(media_id)
        frame = self._validate_frame(frame, "frame")
        return {"clip": self._clip_identity(clip), "frame": frame, "custom_data": self._safe_call(clip, "GetMarkerCustomData", frame)}

    def marker_custom_data_update(self, media_id: str, frame: float, custom_data: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        frame = self._validate_frame(frame, "frame")
        custom_data = self._validate_text(custom_data, "custom_data")
        current = self._safe_call(clip, "GetMarkerCustomData", frame)
        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "frame": frame,
                "custom_data": custom_data,
                "current_custom_data": current,
                "would_update": True,
                "dry_run": True,
            }

        if self._safe_call(clip, "UpdateMarkerCustomData", frame, custom_data) is not True:
            raise DavinciError(ErrorCode.MARKER_NOT_FOUND, f"Marker not found at frame: {frame}")
        return {
            "clip": self._clip_identity(clip),
            "frame": frame,
            "custom_data": custom_data,
            "previous_custom_data": current,
            "updated": True,
            "dry_run": False,
        }

    def marker_delete_by_color(self, media_id: str, color: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        color = self._validate_text(color, "color")
        return self._marker_delete(clip, "DeleteMarkersByColor", [color], {"color": color}, dry_run)

    def marker_delete_at_frame(self, media_id: str, frame: float, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        frame = self._validate_frame(frame, "frame")
        return self._marker_delete(clip, "DeleteMarkerAtFrame", [frame], {"frame": frame}, dry_run)

    def marker_delete_by_custom_data(self, media_id: str, custom_data: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        custom_data = self._validate_text(custom_data, "custom_data")
        return self._marker_delete(clip, "DeleteMarkerByCustomData", [custom_data], {"custom_data": custom_data}, dry_run)

    def flags_list(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        return {"clip": self._clip_identity(clip), "flags": list(self._safe_call(clip, "GetFlagList") or [])}

    def flag_add(self, media_id: str, color: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        color = self._validate_text(color, "color")
        if dry_run:
            return {"clip": self._clip_identity(clip), "color": color, "would_add": True, "dry_run": True}
        if self._safe_call(clip, "AddFlag", color) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add flag to media pool clip: {media_id}")
        return {"clip": self._clip_identity(clip), "color": color, "added": True, "dry_run": False}

    def flags_clear(self, media_id: str, color: str = "All", dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        color = self._validate_text(color, "color")
        current = list(self._safe_call(clip, "GetFlagList") or [])
        if dry_run:
            return {"clip": self._clip_identity(clip), "color": color, "current_flags": current, "would_clear": True, "dry_run": True}
        if self._safe_call(clip, "ClearFlags", color) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to clear clip flags: {media_id}")
        return {"clip": self._clip_identity(clip), "color": color, "previous_flags": current, "cleared": True, "dry_run": False}

    def color_get(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        return {"clip": self._clip_identity(clip), "color": self._safe_call(clip, "GetClipColor")}

    def color_set(self, media_id: str, color: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        color = self._validate_text(color, "color")
        current = self._safe_call(clip, "GetClipColor")
        if dry_run:
            return {"clip": self._clip_identity(clip), "color": color, "current_color": current, "would_set": True, "dry_run": True}
        if self._safe_call(clip, "SetClipColor", color) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set clip color: {media_id}")
        return {"clip": self._clip_identity(clip), "color": color, "previous_color": current, "set": True, "dry_run": False}

    def color_clear(self, media_id: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        current = self._safe_call(clip, "GetClipColor")
        if dry_run:
            return {"clip": self._clip_identity(clip), "current_color": current, "would_clear": True, "dry_run": True}
        if self._safe_call(clip, "ClearClipColor") is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to clear clip color: {media_id}")
        return {"clip": self._clip_identity(clip), "previous_color": current, "cleared": True, "dry_run": False}

    def proxy_link(self, media_id: str, path: str, dry_run: bool = False) -> dict:
        return self._path_mutation(media_id, path, "LinkProxyMedia", "would_link", "linked", dry_run)

    def full_resolution_link(self, media_id: str, path: str, dry_run: bool = False) -> dict:
        return self._path_mutation(media_id, path, "LinkFullResolutionMedia", "would_link", "linked", dry_run)

    def proxy_unlink(self, media_id: str, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        if dry_run:
            return {"clip": self._clip_identity(clip), "would_unlink": True, "dry_run": True}
        if self._safe_call(clip, "UnlinkProxyMedia") is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to unlink proxy media: {media_id}")
        return {"clip": self._clip_identity(clip), "unlinked": True, "dry_run": False}

    def replace(self, media_id: str, path: str, preserve_subclip: bool = False, dry_run: bool = False) -> dict:
        method = "ReplaceClipPreserveSubClip" if preserve_subclip else "ReplaceClip"
        result = self._path_mutation(media_id, path, method, "would_replace", "replaced", dry_run)
        result["preserve_subclip"] = preserve_subclip
        return result

    def audio_mapping(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        raw = self._safe_call(clip, "GetAudioMapping")
        parsed = self._parse_json_payload(raw)
        return {"clip": self._clip_identity(clip), "mapping": parsed, "raw": raw}

    def mark_get(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        return {"clip": self._clip_identity(clip), "marks": self._safe_call(clip, "GetMarkInOut") or {}}

    def mark_set(self, media_id: str, in_frame: int, out_frame: int, mark_type: str = "all", dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        mark_type = self._validate_mark_type(mark_type)
        in_frame = self._validate_non_negative_int(in_frame, "in_frame")
        out_frame = self._validate_non_negative_int(out_frame, "out_frame")
        if out_frame < in_frame:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "out_frame must be >= in_frame")
        current = self._safe_call(clip, "GetMarkInOut") or {}
        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "in_frame": in_frame,
                "out_frame": out_frame,
                "type": mark_type,
                "current_marks": current,
                "would_set": True,
                "dry_run": True,
            }
        if self._safe_call(clip, "SetMarkInOut", in_frame, out_frame, mark_type) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set clip mark in/out: {media_id}")
        return {
            "clip": self._clip_identity(clip),
            "marks": self._safe_call(clip, "GetMarkInOut") or {},
            "previous_marks": current,
            "set": True,
            "dry_run": False,
        }

    def mark_clear(self, media_id: str, mark_type: str = "all", dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        mark_type = self._validate_mark_type(mark_type)
        current = self._safe_call(clip, "GetMarkInOut") or {}
        if dry_run:
            return {"clip": self._clip_identity(clip), "type": mark_type, "current_marks": current, "would_clear": True, "dry_run": True}
        if self._safe_call(clip, "ClearMarkInOut", mark_type) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to clear clip mark in/out: {media_id}")
        return {"clip": self._clip_identity(clip), "type": mark_type, "previous_marks": current, "cleared": True, "dry_run": False}

    def clip_mattes_list(self, media_id: str) -> dict:
        clip = self._resolve_clip(media_id)
        paths = list(self._safe_call(self.adapter.media_pool(), "GetClipMatteList", clip) or [])
        return {"clip": self._clip_identity(clip), "paths": paths, "count": len(paths)}

    def clip_mattes_add(self, media_id: str, paths: list[str], stereo_eye: str | None = None, dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        matte_paths = self._validate_existing_paths(paths)
        stereo_eye = self._validate_stereo_eye(stereo_eye)
        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "paths": matte_paths,
                "stereo_eye": stereo_eye,
                "count": len(matte_paths),
                "would_add": True,
                "dry_run": True,
            }
        args: list[Any] = [clip, matte_paths]
        if stereo_eye is not None:
            args.append(stereo_eye)
        if self._safe_call(self.adapter.media_storage(), "AddClipMattesToMediaPool", *args) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add clip mattes: {media_id}")
        return {"clip": self._clip_identity(clip), "paths": matte_paths, "stereo_eye": stereo_eye, "count": len(matte_paths), "added": True, "dry_run": False}

    def clip_mattes_delete(self, media_id: str, paths: list[str], dry_run: bool = False) -> dict:
        clip = self._resolve_clip(media_id)
        matte_paths = [self._validate_text(path, "path") for path in paths]
        if not matte_paths:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one path is required")
        current = list(self._safe_call(self.adapter.media_pool(), "GetClipMatteList", clip) or [])
        if dry_run:
            return {
                "clip": self._clip_identity(clip),
                "paths": matte_paths,
                "current_paths": current,
                "count": len(matte_paths),
                "would_delete": True,
                "dry_run": True,
            }
        if self._safe_call(self.adapter.media_pool(), "DeleteClipMattes", clip, matte_paths) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete clip mattes: {media_id}")
        return {
            "clip": self._clip_identity(clip),
            "paths": matte_paths,
            "previous_paths": current,
            "count": len(matte_paths),
            "deleted": True,
            "dry_run": False,
        }

    def timeline_mattes_list(self, bin_path: str | None = None) -> dict:
        parts = self._parse_bin_path(bin_path or "")
        folder = self._find_folder(parts)
        if folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {'/'.join(parts)}")
        mattes = [self._serialize_clip(clip) for clip in list(self._safe_call(self.adapter.media_pool(), "GetTimelineMatteList", folder) or [])]
        return {"bin": self._folder_summary(folder, "/".join(parts)), "mattes": mattes, "count": len(mattes)}

    def timeline_mattes_add(self, paths: list[str], bin_path: str | None = None, dry_run: bool = False) -> dict:
        matte_paths = self._validate_existing_paths(paths)
        parts = self._parse_bin_path(bin_path or "")
        folder = self._find_folder(parts)
        if folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {'/'.join(parts)}")
        target_bin = self._folder_summary(folder, "/".join(parts))
        if dry_run:
            return {"target_bin": target_bin, "paths": matte_paths, "count": len(matte_paths), "would_add": True, "dry_run": True}

        media_pool = self.adapter.media_pool()
        if hasattr(media_pool, "SetCurrentFolder"):
            media_pool.SetCurrentFolder(folder)
        added = self._safe_call(self.adapter.media_storage(), "AddTimelineMattesToMediaPool", matte_paths)
        if added is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to add timeline mattes")
        mattes = [self._serialize_clip(clip) for clip in list(added)]
        return {"target_bin": target_bin, "paths": matte_paths, "mattes": mattes, "count": len(mattes), "dry_run": False}

    def _marker_delete(self, clip: Any, method: str, args: list[Any], payload: dict, dry_run: bool) -> dict:
        current = self._normalize_markers(self._safe_call(clip, "GetMarkers") or {})
        if dry_run:
            return {"clip": self._clip_identity(clip), **payload, "current_markers": current, "would_delete": True, "dry_run": True}
        if self._safe_call(clip, method, *args) is not True:
            raise DavinciError(ErrorCode.MARKER_NOT_FOUND, "Failed to delete marker")
        return {"clip": self._clip_identity(clip), **payload, "previous_markers": current, "deleted": True, "dry_run": False}

    def _path_mutation(self, media_id: str, path: str, method: str, dry_key: str, live_key: str, dry_run: bool) -> dict:
        clip = self._resolve_clip(media_id)
        source = self._validate_existing_path(path)
        if dry_run:
            return {"clip": self._clip_identity(clip), "path": str(source), dry_key: True, "dry_run": True}
        if self._safe_call(clip, method, str(source)) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Clip path operation failed: {method}")
        return {"clip": self._clip_identity(clip), "path": str(source), live_key: True, "dry_run": False}

    def _resolve_clip(self, media_id: str) -> Any:
        media_id = self._validate_text(media_id, "media_id")
        clip = self._find_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
        return clip

    def _find_clip(self, media_id: str) -> Any | None:
        return self._find_clip_in_folder(self.adapter.media_pool().GetRootFolder(), media_id)

    def _find_clip_in_folder(self, folder: Any, media_id: str) -> Any | None:
        for clip in folder.GetClipList() or []:
            if self._safe_call(clip, "GetMediaId") == media_id or self._safe_call(clip, "GetUniqueId") == media_id:
                return clip
        for child in folder.GetSubFolderList() or []:
            found = self._find_clip_in_folder(child, media_id)
            if found is not None:
                return found
        return None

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

    def _parse_bin_path(self, path: str) -> list[str]:
        return [part for part in path.split("/") if part and part != "."]

    def _serialize_clip(self, clip: Any) -> dict:
        properties = self._safe_call(clip, "GetClipProperty") or {}
        data = {
            "name": self._safe_call(clip, "GetName"),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
        }
        if properties:
            data["properties"] = properties
        for key, output_key in [("File Path", "path"), ("Duration", "duration"), ("FPS", "fps"), ("Type", "type")]:
            value = properties.get(key) if isinstance(properties, dict) else None
            if value not in (None, ""):
                data[output_key] = value
        return data

    def _clip_identity(self, clip: Any) -> dict:
        return {
            "name": self._safe_call(clip, "GetName"),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
        }

    def _folder_summary(self, folder: Any, path: str) -> dict:
        return {
            "name": self._safe_call(folder, "GetName"),
            "path": path,
            "clip_count": len(self._safe_call(folder, "GetClipList") or []),
            "child_count": len(self._safe_call(folder, "GetSubFolderList") or []),
        }

    def _normalize_markers(self, markers: dict) -> list[dict]:
        normalized = []
        for frame, marker in markers.items():
            item = dict(marker or {})
            item["frame"] = self._normalize_number(frame)
            normalized.append(item)
        return sorted(normalized, key=lambda marker: marker["frame"])

    def _parse_json_payload(self, value: Any) -> Any:
        if not isinstance(value, str) or not value:
            return value
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value

    def _validate_mapping(self, mapping: dict[str, Any], field: str) -> dict[str, Any]:
        if not mapping:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"At least one {field} key is required")
        return {self._validate_text(key, f"{field} key"): value for key, value in mapping.items()}

    def _validate_text(self, value: str, field: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _validate_frame(self, value: Any, field: str) -> float | int:
        try:
            frame = float(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be numeric") from exc
        if frame < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 0")
        return self._normalize_number(frame)

    def _validate_non_negative_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 0")
        return number

    def _validate_mark_type(self, mark_type: str) -> str:
        mark_type = self._validate_text(mark_type, "type").lower()
        if mark_type not in self.MARK_TYPES:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "type must be all, video, or audio", {"type": mark_type})
        return mark_type

    def _validate_stereo_eye(self, stereo_eye: str | None) -> str | None:
        if stereo_eye is None:
            return None
        stereo_eye = self._validate_text(stereo_eye, "stereo_eye").lower()
        if stereo_eye not in ("left", "right"):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "stereo_eye must be left or right", {"stereo_eye": stereo_eye})
        return stereo_eye

    def _validate_existing_path(self, path: str) -> Path:
        value = self._validate_text(path, "path")
        source = Path(value).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")
        return source

    def _validate_existing_paths(self, paths: list[str]) -> list[str]:
        if not paths:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one path is required")
        return [str(self._validate_existing_path(path)) for path in paths]

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        if obj is None:
            return None
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _normalize_number(self, value: Any) -> Any:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
