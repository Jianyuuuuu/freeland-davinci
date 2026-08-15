from __future__ import annotations

import math
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class ItemService:
    TRACK_TYPES = ("video", "audio", "subtitle")
    TRANSFORM_KEYS = (
        "Pan",
        "Tilt",
        "ZoomX",
        "ZoomY",
        "ZoomGang",
        "RotationAngle",
        "AnchorPointX",
        "AnchorPointY",
        "Pitch",
        "Yaw",
        "FlipX",
        "FlipY",
    )
    CROP_KEYS = ("CropLeft", "CropRight", "CropTop", "CropBottom", "CropSoftness", "CropRetain")
    RETIME_KEYS = ("RetimeProcess", "MotionEstimation")

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def list(
        self,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        track_type = self._validate_track_type(track_type)
        track_index = self._validate_positive_int(track_index, "track_index")
        self._validate_track_exists(timeline, track_type, track_index)

        items = [
            self._item_summary(item, index=index, track_type=track_type, track_index=track_index)
            for index, item in enumerate(self._items_in_track(timeline, track_type, track_index), start=1)
        ]
        return {
            "timeline": self._timeline_summary(timeline),
            "track_type": track_type,
            "track_index": track_index,
            "items": items,
            "count": len(items),
        }

    def current(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        item = self._current_video_item(timeline)
        return {"timeline": self._timeline_summary(timeline), "item": self._item_summary(item)}

    def select(
        self,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        item = self._resolve_target_item(
            timeline=timeline,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=False,
        )
        timecode = self._item_start_timecode(timeline, item)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "timecode": timecode,
                "would_select": True,
                "dry_run": True,
            }

        if not self._select_item(timeline, item, timecode):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to select timeline item: {self._safe_call(item, 'GetName')}",
                {"timecode": timecode},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "timecode": timecode,
            "selected": True,
            "dry_run": False,
        }

    def delete(
        self,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
        ripple: bool = False,
        dry_run: bool = False,
    ) -> dict:
        timeline, item = self._target(
            timeline_name,
            track_type,
            track_index,
            item_index,
            name,
            item_id,
            current,
        )
        summary = self._item_summary(item)
        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": summary,
                "ripple": bool(ripple),
                "would_delete": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "DeleteClips", [item], bool(ripple)) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to delete timeline item",
                {"item": summary, "ripple": bool(ripple)},
            )
        if self._find_item_by_summary(timeline, summary) is not None:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Timeline item still exists after DeleteClips",
                {"item": summary, "ripple": bool(ripple)},
            )
        return {
            "timeline": self._timeline_summary(timeline),
            "item": summary,
            "ripple": bool(ripple),
            "deleted": True,
            "dry_run": False,
        }

    def property_get(
        self,
        property_key: str | None = None,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
    ) -> dict:
        timeline, item = self._target(timeline_name, track_type, track_index, item_index, name, item_id, current)
        if property_key:
            property_key = self._validate_text(property_key, "property_key")
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "property": property_key,
                "value": self._get_property(item, property_key),
            }
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "properties": self._get_properties(item),
        }

    def property_set(
        self,
        properties: dict[str, Any],
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
        dry_run: bool = False,
    ) -> dict:
        properties = self._validate_properties(properties)
        timeline, item = self._target(timeline_name, track_type, track_index, item_index, name, item_id, current)
        before = {key: self._get_property(item, key) for key in properties}

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "item": self._item_summary(item),
                "properties": properties,
                "current_values": before,
                "would_set": True,
                "dry_run": True,
            }

        failed = []
        for key, value in properties.items():
            if self._safe_call(item, "SetProperty", key, value) is not True:
                failed.append(key)

        if failed:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to set one or more timeline item properties",
                {"failed_properties": failed, "requested_properties": properties},
            )

        after = {key: self._get_property(item, key) for key in properties}
        return {
            "timeline": self._timeline_summary(timeline),
            "item": self._item_summary(item),
            "properties": after,
            "previous_values": before,
            "set": True,
            "dry_run": False,
        }

    def transform_get(self, **target: Any) -> dict:
        return self._property_group_get("transform", self.TRANSFORM_KEYS, **target)

    def transform_set(self, dry_run: bool = False, **kwargs: Any) -> dict:
        values, target = self._split_properties(kwargs, self._transform_property_map())
        return self._property_group_set("transform", values, dry_run=dry_run, **target)

    def crop_get(self, **target: Any) -> dict:
        return self._property_group_get("crop", self.CROP_KEYS, **target)

    def crop_set(self, dry_run: bool = False, **kwargs: Any) -> dict:
        values, target = self._split_properties(kwargs, self._crop_property_map())
        return self._property_group_set("crop", values, dry_run=dry_run, **target)

    def retime_get(self, **target: Any) -> dict:
        return self._property_group_get("retime", self.RETIME_KEYS, **target)

    def retime_set(self, dry_run: bool = False, **kwargs: Any) -> dict:
        values, target = self._split_properties(kwargs, self._retime_property_map())
        return self._property_group_set("retime", values, dry_run=dry_run, **target)

    def _property_group_get(self, group: str, keys: tuple[str, ...], **target: Any) -> dict:
        result = self.property_get(**target)
        item = self._resolve_target_from_result(result)
        return {
            "timeline": result["timeline"],
            "item": result["item"],
            "group": group,
            "properties": {key: self._get_property(item, key) for key in keys},
        }

    def _property_group_set(self, group: str, properties: dict[str, Any], dry_run: bool, **target: Any) -> dict:
        if not properties:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{group} set requires at least one property")
        result = self.property_set(properties, dry_run=dry_run, **target)
        result["group"] = group
        return result

    def _resolve_target_from_result(self, result: dict) -> Any:
        timeline = self._resolve_timeline(result["timeline"]["name"])
        item = self._find_item_by_summary(timeline, result["item"])
        if item is None:
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, "Timeline item disappeared while reading properties")
        return item

    def _target(
        self,
        timeline_name: str | None,
        track_type: str,
        track_index: int,
        item_index: int | None,
        name: str | None,
        item_id: str | None,
        current: bool,
    ) -> tuple[Any, Any]:
        timeline = self._resolve_timeline(timeline_name)
        item = self._resolve_target_item(
            timeline=timeline,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        )
        return timeline, item

    def _resolve_target_item(
        self,
        timeline: Any,
        track_type: str,
        track_index: int,
        item_index: int | None,
        name: str | None,
        item_id: str | None,
        current: bool,
    ) -> Any:
        selectors = [item_index is not None, bool(name), bool(item_id), current]
        if sum(1 for selected in selectors if selected) > 1:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Use only one item selector: --index, --name, --item-id, or --current",
            )
        if current or not any(selectors):
            return self._current_video_item(timeline)

        track_type = self._validate_track_type(track_type)
        track_index = self._validate_positive_int(track_index, "track_index")
        self._validate_track_exists(timeline, track_type, track_index)
        items = self._items_in_track(timeline, track_type, track_index)

        if item_index is not None:
            item_index = self._validate_positive_int(item_index, "item_index")
            if item_index > len(items):
                raise DavinciError(
                    ErrorCode.ITEM_NOT_FOUND,
                    f"Timeline item index not found: {item_index}",
                    {"track_type": track_type, "track_index": track_index, "count": len(items)},
                )
            return items[item_index - 1]

        if name:
            name = self._validate_text(name, "name")
            for item in items:
                if self._safe_call(item, "GetName") == name:
                    return item
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline item not found by name: {name}")

        if item_id:
            item_id = self._validate_text(item_id, "item_id")
            for item in items:
                if self._item_id(item) == item_id:
                    return item
            raise DavinciError(ErrorCode.ITEM_NOT_FOUND, f"Timeline item not found by id: {item_id}")

        return self._current_video_item(timeline)

    def _current_video_item(self, timeline: Any) -> Any:
        item = self._safe_call(timeline, "GetCurrentVideoItem")
        if item is None:
            raise DavinciError(
                ErrorCode.ITEM_NOT_SELECTED,
                "No current video timeline item is available",
                {"hint": "Move the playhead over a video item or pass --index/--name/--item-id."},
            )
        return item

    def _select_item(self, timeline: Any, item: Any, timecode: str) -> bool:
        set_current_timeline_item = getattr(timeline, "SetCurrentTimelineItem", None)
        if set_current_timeline_item is not None:
            try:
                if set_current_timeline_item(item):
                    return True
            except TypeError:
                pass

        set_current_timecode = getattr(timeline, "SetCurrentTimecode", None)
        if set_current_timecode is None:
            return False
        if set_current_timecode(timecode) is not True:
            return False

        item_track_type, _ = self._track_type_and_index(item)
        current_video_item = getattr(timeline, "GetCurrentVideoItem", None)
        if item_track_type != "video" or current_video_item is None:
            return True
        current = current_video_item()
        return current is not None and self._same_item(current, item)

    def _same_item(self, left: Any, right: Any) -> bool:
        left_id = self._item_id(left)
        right_id = self._item_id(right)
        if left_id and right_id:
            return left_id == right_id
        return (
            self._safe_call(left, "GetName") == self._safe_call(right, "GetName")
            and self._call_frame_method(left, "GetStart") == self._call_frame_method(right, "GetStart")
            and self._call_frame_method(left, "GetEnd") == self._call_frame_method(right, "GetEnd")
        )

    def _items_in_track(self, timeline: Any, track_type: str, track_index: int) -> list[Any]:
        items = self._safe_call(timeline, "GetItemListInTrack", track_type, track_index)
        if items is None:
            return []
        return list(items)

    def _find_item_by_summary(self, timeline: Any, summary: dict) -> Any | None:
        track_type = summary.get("track_type") or "video"
        track_index = summary.get("track_index") or 1
        for item in self._items_in_track(timeline, track_type, int(track_index)):
            if summary.get("id") and self._item_id(item) == summary.get("id"):
                return item
            if (
                self._safe_call(item, "GetName") == summary.get("name")
                and self._call_frame_method(item, "GetStart") == summary.get("start_frame")
                and self._call_frame_method(item, "GetEnd") == summary.get("end_frame")
            ):
                return item
        return None

    def _get_properties(self, item: Any) -> dict:
        properties = self._safe_call(item, "GetProperty")
        if properties is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Timeline item properties are not available")
        return dict(properties)

    def _get_property(self, item: Any, key: str) -> Any:
        value = self._safe_call(item, "GetProperty", key)
        if value is None:
            properties = self._safe_call(item, "GetProperty")
            if isinstance(properties, dict) and key in properties:
                return properties[key]
        return value

    def _validate_properties(self, properties: dict[str, Any]) -> dict[str, Any]:
        if not properties:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one property is required")
        validated = {}
        for key, value in properties.items():
            validated[self._validate_text(key, "property key")] = value
        return validated

    def _split_properties(self, values: dict[str, Any], property_map: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
        properties = {}
        target = {}
        for key, value in values.items():
            if key in property_map:
                if value is not None:
                    properties[property_map[key]] = value
            else:
                target[key] = value
        return properties, target

    def _transform_property_map(self) -> dict[str, str]:
        return {
            "pan": "Pan",
            "tilt": "Tilt",
            "zoom_x": "ZoomX",
            "zoom_y": "ZoomY",
            "zoom_gang": "ZoomGang",
            "rotation": "RotationAngle",
            "anchor_point_x": "AnchorPointX",
            "anchor_point_y": "AnchorPointY",
            "pitch": "Pitch",
            "yaw": "Yaw",
            "flip_x": "FlipX",
            "flip_y": "FlipY",
        }

    def _crop_property_map(self) -> dict[str, str]:
        return {
            "left": "CropLeft",
            "right": "CropRight",
            "top": "CropTop",
            "bottom": "CropBottom",
            "softness": "CropSoftness",
            "retain": "CropRetain",
        }

    def _retime_property_map(self) -> dict[str, str]:
        return {"process": "RetimeProcess", "motion_estimation": "MotionEstimation"}

    def _resolve_timeline(self, timeline_name: str | None = None) -> Any:
        if timeline_name:
            project = self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_text(timeline_name, "timeline_name"))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        for index in range(1, self._safe_int(self._safe_call(project, "GetTimelineCount")) + 1):
            timeline = self._safe_call(project, "GetTimelineByIndex", index)
            if timeline is not None and self._safe_call(timeline, "GetName") == name:
                return timeline
        return None

    def _timeline_summary(self, timeline: Any) -> dict:
        return {
            "name": self._safe_call(timeline, "GetName"),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }

    def _item_summary(
        self,
        item: Any,
        index: int | None = None,
        track_type: str | None = None,
        track_index: int | None = None,
    ) -> dict:
        resolved_track_type, resolved_track_index = self._track_type_and_index(item)
        media_pool_item = self._safe_call(item, "GetMediaPoolItem")
        summary = {
            "id": self._item_id(item),
            "name": self._safe_call(item, "GetName"),
            "start_frame": self._call_frame_method(item, "GetStart"),
            "end_frame": self._call_frame_method(item, "GetEnd"),
            "duration": self._call_frame_method(item, "GetDuration"),
            "source_start_frame": self._safe_call(item, "GetSourceStartFrame"),
            "source_end_frame": self._safe_call(item, "GetSourceEndFrame"),
            "track_type": resolved_track_type or track_type,
            "track_index": resolved_track_index or track_index,
        }
        if index is not None:
            summary["index"] = index
        if media_pool_item is not None:
            summary["media_pool_item"] = {
                "name": self._safe_call(media_pool_item, "GetName"),
                "media_id": self._safe_call(media_pool_item, "GetMediaId"),
                "unique_id": self._safe_call(media_pool_item, "GetUniqueId"),
            }
        return summary

    def _track_type_and_index(self, item: Any) -> tuple[str | None, int | None]:
        pair = self._safe_call(item, "GetTrackTypeAndIndex")
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            return pair[0], pair[1]
        return self._safe_call(item, "GetTrackType"), self._safe_call(item, "GetTrackIndex")

    def _item_id(self, item: Any) -> str | None:
        item_id = self._safe_call(item, "GetUniqueId")
        if item_id:
            return item_id
        media_hash = self._safe_call(item, "GetMediaHash")
        if media_hash:
            return media_hash
        return None

    def _item_start_timecode(self, timeline: Any, item: Any) -> str:
        fps = self._timeline_timecode_fps(timeline)
        start_timecode = self._safe_call(timeline, "GetStartTimecode") or "00:00:00:00"
        timeline_start = self._safe_int(self._safe_call(timeline, "GetStartFrame"))
        item_start = self._safe_int(self._call_frame_method(item, "GetStart"))
        absolute_frame = self._timecode_to_frames(start_timecode, fps) + max(item_start - timeline_start, 0)
        return self._frames_to_timecode(absolute_frame, fps)

    def _timeline_timecode_fps(self, timeline: Any) -> int:
        raw = str(self._safe_call(timeline, "GetSetting", "timelineFrameRate") or "25").replace("DF", "").strip()
        try:
            fps = round(float(raw.split()[0]))
        except (TypeError, ValueError, IndexError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unsupported timeline frame rate for timecode: {raw}") from exc
        if fps <= 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unsupported timeline frame rate for timecode: {raw}")
        return fps

    def _timecode_to_frames(self, timecode: str, fps: int) -> int:
        parts = timecode.replace(";", ":").split(":")
        if len(parts) != 4:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unsupported timeline start timecode: {timecode}")
        try:
            hours, minutes, seconds, frames = [int(part) for part in parts]
        except ValueError as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Unsupported timeline start timecode: {timecode}") from exc
        return (((hours * 60) + minutes) * 60 + seconds) * fps + frames

    def _frames_to_timecode(self, frame: int, fps: int) -> str:
        total_seconds, frames = divmod(frame, fps)
        minutes_total, seconds = divmod(total_seconds, 60)
        hours, minutes = divmod(minutes_total, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"

    def _validate_track_type(self, track_type: str) -> str:
        track_type = self._validate_text(track_type, "track_type").lower()
        if track_type not in self.TRACK_TYPES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "track_type must be video, audio, or subtitle",
                {"track_type": track_type, "valid_track_types": list(self.TRACK_TYPES)},
            )
        return track_type

    def _validate_track_exists(self, timeline: Any, track_type: str, track_index: int) -> None:
        count = self._safe_int(self._safe_call(timeline, "GetTrackCount", track_type))
        if track_index > count:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Track does not exist: {track_type} {track_index}",
                {"track_type": track_type, "track_index": track_index, "track_count": count},
            )

    def _validate_positive_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 1")
        return number

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _call_frame_method(self, item: Any, method_name: str) -> Any:
        method = getattr(item, method_name, None)
        if method is None:
            return None
        try:
            value = method(False)
        except TypeError:
            value = method()
        return self._normalize_number(value)

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        if obj is None:
            return None
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _safe_int(self, value: Any) -> int:
        if value is None:
            return 0
        return int(value)

    def _normalize_number(self, value: Any) -> Any:
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            return int(value)
        return value
