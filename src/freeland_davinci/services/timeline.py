from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter


class TimelineService:
    TRACK_TYPES = ("video", "audio", "subtitle")
    APPEND_TRACK_TYPES = ("all", "video", "audio")
    APPEND_MEDIA_TYPES = {"video": 1, "audio": 2}
    SUBTITLE_EXTENSIONS = (".srt", ".vtt", ".ttml", ".dfxp", ".xml", ".itt", ".scc")

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def list(self) -> dict:
        project = self.adapter.current_project()
        current = project.GetCurrentTimeline()
        timelines = []
        for index in range(1, self._timeline_count(project) + 1):
            timeline = project.GetTimelineByIndex(index)
            if timeline is not None:
                timelines.append(self._timeline_summary(timeline, index=index, current=current))
        return {"timelines": timelines, "count": len(timelines)}

    def current(self) -> dict:
        timeline = self.adapter.current_timeline()
        return {"timeline": self._timeline_summary(timeline)}

    def identity(self, timeline_name: str | None = None) -> dict:
        project = self.adapter.current_project()
        timeline = self._resolve_timeline(timeline_name)
        return {
            "project": {
                "name": self._safe_call(project, "GetName"),
                "unique_id": self._safe_call(project, "GetUniqueId"),
            },
            "timeline": {
                "name": self._safe_call(timeline, "GetName"),
                "unique_id": self._safe_call(timeline, "GetUniqueId"),
            },
        }

    def create(
        self,
        name: str,
        fps: str = "25",
        start_timecode: str | None = None,
        settings: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> dict:
        name = self._validate_name(name)
        fps = self._validate_fps(fps)
        start_timecode = self._validate_timecode(start_timecode) if start_timecode else None
        requested_settings = self._validate_settings(settings or {})
        requested_settings["timelineFrameRate"] = fps
        project = self.adapter.current_project()
        existing = self._find_timeline(project, name)

        if dry_run:
            return {
                "timeline": {
                    "name": name,
                    "frame_rate": fps,
                    "start_timecode": start_timecode,
                    "settings": requested_settings,
                },
                "exists": existing is not None,
                "would_create": existing is None,
                "dry_run": True,
            }

        if existing is not None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Timeline already exists: {name}")

        for setting_name, setting_value in requested_settings.items():
            current_value = self._safe_call(project, "GetSetting", setting_name)
            if current_value in (setting_value, str(setting_value)):
                continue
            set_project_setting = self._safe_call(project, "SetSetting", setting_name, setting_value)
            if set_project_setting is False:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to set project setting before creating timeline: {setting_name}",
                    {"timeline": name, "setting": setting_name, "value": setting_value, "current_value": current_value},
                )

        timeline = self.adapter.media_pool().CreateEmptyTimeline(name)
        if timeline is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to create timeline: {name}")

        if start_timecode:
            set_start_timecode = self._safe_call(timeline, "SetStartTimecode", start_timecode)
            if set_start_timecode is False:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to set timeline start timecode: {start_timecode}",
                    {"timeline": name, "created": True},
                )

        return {
            "timeline": self._timeline_summary(timeline),
            "created": True,
            "dry_run": False,
        }

    def switch(self, name: str) -> dict:
        name = self._validate_name(name)
        project = self.adapter.current_project()
        timeline = self._find_timeline(project, name)
        if timeline is None:
            raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {name}")

        if not project.SetCurrentTimeline(timeline):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to switch timeline: {name}")

        return {"timeline": self._timeline_summary(timeline, current=timeline), "switched": True}

    def tracks(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        tracks = {}
        for track_type in self.TRACK_TYPES:
            count = self._safe_int(timeline.GetTrackCount(track_type))
            tracks[track_type] = [self._track_summary(timeline, track_type, index) for index in range(1, count + 1)]
        return {"timeline": self._timeline_summary(timeline), "tracks": tracks}

    def track_add(
        self,
        track_type: str,
        timeline_name: str | None = None,
        index: int | None = None,
        audio_type: str = "mono",
        dry_run: bool = False,
    ) -> dict:
        track_type = self._validate_timeline_track_type(track_type)
        index = self._validate_optional_positive_int(index, "index")
        audio_type = self._validate_text(audio_type, "audio_type") if track_type == "audio" else None
        timeline = self._resolve_timeline(timeline_name)
        before_count = self._safe_int(timeline.GetTrackCount(track_type))
        track_options = self._track_add_options(track_type, index, audio_type)
        planned_index = index if index is not None and index <= before_count else before_count + 1

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "track_type": track_type,
                "index": planned_index,
                "audio_type": audio_type,
                "track_count": before_count,
                "would_add": True,
                "dry_run": True,
            }

        added = self._add_track(timeline, track_type, track_options, audio_type)
        if added is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to add {track_type} track",
                {"track_type": track_type, "index": index, "audio_type": audio_type},
            )

        after_count = self._safe_int(timeline.GetTrackCount(track_type))
        return {
            "timeline": self._timeline_summary(timeline),
            "track_type": track_type,
            "index": index or after_count,
            "audio_type": audio_type,
            "track_count": after_count,
            "added": True,
            "dry_run": False,
        }

    def track_delete(
        self,
        track_type: str,
        track_index: int,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline, track_type, track_index = self._resolve_track(timeline_name, track_type, track_index)
        track = self._track_summary(timeline, track_type, track_index)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "track": track,
                "would_delete": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "DeleteTrack", track_type, track_index) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to delete track: {track_type} {track_index}")

        return {
            "timeline": self._timeline_summary(timeline),
            "track": track,
            "deleted": True,
            "dry_run": False,
        }

    def track_enable(
        self,
        track_type: str,
        track_index: int,
        enabled: bool,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline, track_type, track_index = self._resolve_track(timeline_name, track_type, track_index)
        return self._track_bool_set(
            timeline=timeline,
            track_type=track_type,
            track_index=track_index,
            field="enabled",
            value=bool(enabled),
            getter="GetIsTrackEnabled",
            setter="SetTrackEnable",
            dry_run=dry_run,
        )

    def track_lock(
        self,
        track_type: str,
        track_index: int,
        locked: bool,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline, track_type, track_index = self._resolve_track(timeline_name, track_type, track_index)
        return self._track_bool_set(
            timeline=timeline,
            track_type=track_type,
            track_index=track_index,
            field="locked",
            value=bool(locked),
            getter="GetIsTrackLocked",
            setter="SetTrackLock",
            dry_run=dry_run,
        )

    def track_rename(
        self,
        track_type: str,
        track_index: int,
        name: str,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline, track_type, track_index = self._resolve_track(timeline_name, track_type, track_index)
        name = self._validate_text(name, "name")
        before = self._track_summary(timeline, track_type, track_index)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "track": before,
                "name": name,
                "would_rename": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "SetTrackName", track_type, track_index, name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to rename track: {track_type} {track_index}")

        return {
            "timeline": self._timeline_summary(timeline),
            "track": self._track_summary(timeline, track_type, track_index),
            "previous_name": before["name"],
            "renamed": True,
            "dry_run": False,
        }

    def subtitle_track_ensure(
        self,
        track_index: int,
        name: str | None = None,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        track_index = self._validate_positive_int(track_index, "track_index")
        name = self._validate_text(name, "name") if name is not None else None
        before_count = self._safe_int(timeline.GetTrackCount("subtitle"))
        add_count = max(track_index - before_count, 0)
        before_track = self._track_summary(timeline, "subtitle", track_index) if before_count >= track_index else None
        would_rename = bool(name) and (before_track is None or before_track["name"] != name)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "track_index": track_index,
                "name": name,
                "current_track_count": before_count,
                "tracks_to_add": add_count,
                "track": before_track,
                "would_add_tracks": add_count > 0,
                "would_rename": would_rename,
                "dry_run": True,
            }

        self._ensure_subtitle_track_count(timeline, track_index)
        renamed = False
        if name is not None:
            if self._safe_call(timeline, "SetTrackName", "subtitle", track_index, name) is not True:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to rename subtitle track: {track_index}",
                    {"track_index": track_index, "name": name},
                )
            renamed = True

        after_count = self._safe_int(timeline.GetTrackCount("subtitle"))
        return {
            "timeline": self._timeline_summary(timeline),
            "track_index": track_index,
            "name": name,
            "previous_track_count": before_count,
            "track_count": after_count,
            "added_count": max(after_count - before_count, 0),
            "track": self._track_summary(timeline, "subtitle", track_index),
            "renamed": renamed,
            "ensured": True,
            "dry_run": False,
        }

    def subtitle_import_file(
        self,
        file_path: str,
        track_index: int,
        timeline_name: str | None = None,
        record_frame: int | None = None,
        track_name: str | None = None,
        ensure_track: bool = True,
        dry_run: bool = False,
    ) -> dict:
        source = self._validate_subtitle_file(file_path)
        track_index = self._validate_positive_int(track_index, "track_index")
        record_frame = self._validate_optional_frame(record_frame, "record_frame")
        track_name = self._validate_text(track_name, "track_name") if track_name is not None else None
        project = self.adapter.current_project()
        timeline = self._resolve_timeline(timeline_name)
        before_track_count = self._safe_int(timeline.GetTrackCount("subtitle"))
        missing_tracks = max(track_index - before_track_count, 0)
        if not ensure_track and missing_tracks:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Subtitle track does not exist: {track_index}",
                {"track_index": track_index, "track_count": before_track_count},
            )

        target_record_frame = record_frame if record_frame is not None else self._safe_int(timeline.GetStartFrame())
        api_notes = self._subtitle_import_api_notes()
        before_counts = self._subtitle_item_counts(timeline)
        unsupported_target_track = track_index > 1
        if unsupported_target_track:
            payload = {
                "timeline": self._timeline_summary(timeline),
                "path": str(source),
                "track_index": track_index,
                "record_frame": target_record_frame,
                "track_name": track_name,
                "ensure_track": ensure_track,
                "backend": "api",
                "current_track_count": before_track_count,
                "tracks_to_add": missing_tracks if ensure_track else 0,
                "supported": False,
                "api_notes": api_notes,
                "reason": (
                    "Resolve scripting does not expose a documented SRT import API that can place subtitles "
                    "on an arbitrary subtitle track at a requested recordFrame. MediaPool.AppendToTimeline "
                    "only verified reliably for subtitle track 1 with clipInfo recordFrame."
                ),
                "fallback": "Use Resolve UI import or an interchange workflow for aligned multi-language subtitle tracks.",
                "would_import_subtitles": False,
                "dry_run": dry_run,
            }
            if dry_run:
                return payload
            raise DavinciError(
                ErrorCode.UNSUPPORTED_OPERATION,
                "Subtitle import to target tracks greater than 1 is not exposed by Resolve scripting API",
                payload,
            )

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "path": str(source),
                "track_index": track_index,
                "record_frame": target_record_frame,
                "track_name": track_name,
                "ensure_track": ensure_track,
                "backend": "api",
                "current_track_count": before_track_count,
                "tracks_to_add": missing_tracks if ensure_track else 0,
                "append_clip_info": {
                    "trackIndex": track_index,
                    "recordFrame": target_record_frame,
                },
                "api_notes": api_notes,
                "would_import_subtitles": True,
                "dry_run": True,
            }

        previous_timeline = project.GetCurrentTimeline()
        changed_timeline = previous_timeline is not timeline
        if changed_timeline and not project.SetCurrentTimeline(timeline):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to select timeline before subtitle import: {timeline.GetName()}",
            )

        try:
            if ensure_track:
                self._ensure_subtitle_track_count(timeline, track_index)
            if track_name is not None:
                if self._safe_call(timeline, "SetTrackName", "subtitle", track_index, track_name) is not True:
                    raise DavinciError(
                        ErrorCode.OPERATION_FAILED,
                        f"Failed to rename subtitle track before import: {track_index}",
                        {"track_index": track_index, "track_name": track_name},
                    )

            before_counts = self._subtitle_item_counts(timeline)
            imported = self.adapter.media_pool().ImportMedia([str(source)])
            imported_items = self._normalize_media_pool_items(imported)
            if not imported_items:
                raise DavinciError(
                    ErrorCode.IMPORT_FAILED,
                    f"Failed to import subtitle file into media pool: {source}",
                    {"path": str(source), "track_index": track_index, "api_notes": api_notes},
                )

            media_item = imported_items[0]
            append_clip_info = {
                "mediaPoolItem": media_item,
                "trackIndex": track_index,
                "recordFrame": target_record_frame,
            }
            appended = self.adapter.media_pool().AppendToTimeline([append_clip_info])
            appended_items = self._normalize_appended_items(appended)
            if not appended_items:
                raise DavinciError(
                    ErrorCode.IMPORT_FAILED,
                    f"Failed to append subtitle media item to timeline: {source}",
                    {
                        "path": str(source),
                        "track_index": track_index,
                        "record_frame": target_record_frame,
                        "media_pool_item": self._media_pool_item_summary(media_item),
                        "api_notes": api_notes,
                    },
                )

            after_counts = self._subtitle_item_counts(timeline)
        finally:
            if changed_timeline and previous_timeline is not None:
                project.SetCurrentTimeline(previous_timeline)

        target_before = before_counts.get(track_index, 0)
        target_after = after_counts.get(track_index, 0)
        target_delta = target_after - target_before
        if target_delta <= 0:
            raise DavinciError(
                ErrorCode.IMPORT_FAILED,
                "Subtitle import completed but target track item delta was not verified",
                {
                    "path": str(source),
                    "track_index": track_index,
                    "subtitle_item_counts_before": before_counts,
                    "subtitle_item_counts_after": after_counts,
                    "backend": "api",
                    "api_notes": api_notes,
                },
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "path": str(source),
            "track_index": track_index,
            "record_frame": target_record_frame,
            "track_name": track_name,
            "backend": "api",
            "api_notes": api_notes,
            "media_pool_item": self._media_pool_item_summary(media_item),
            "previous_track_count": before_track_count,
            "track_count": self._safe_int(timeline.GetTrackCount("subtitle")),
            "subtitle_item_counts_before": before_counts,
            "subtitle_item_counts_after": after_counts,
            "target_track_item_delta": target_delta,
            "target_track_verified": True,
            "appended_count": len(appended_items),
            "items": [self._timeline_item_summary(item) for item in appended_items],
            "imported": True,
            "dry_run": False,
        }

    def subtitle_region_add(
        self,
        track_index: int,
        name: str,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        track_index = self._validate_positive_int(track_index, "track_index")
        name = self._validate_text(name, "name")
        track_count = self._safe_int(timeline.GetTrackCount("subtitle"))

        payload = {
            "timeline": self._timeline_summary(timeline),
            "track_index": track_index,
            "track_count": track_count,
            "track_exists": track_index <= track_count,
            "name": name,
            "supported": False,
            "api_available": False,
            "reason": (
                "Resolve scripting exposes subtitle tracks, media-pool subtitle import, timeline append, "
                "timeline item listing, and auto-caption creation, but no subtitle region create/update API."
            ),
            "fallback": "Use separate subtitle tracks for bilingual subtitles when scripting automation is required.",
            "dry_run": dry_run,
        }
        if dry_run:
            payload["would_add_region"] = False
            return payload

        raise DavinciError(
            ErrorCode.UNSUPPORTED_OPERATION,
            "Subtitle regions are not exposed by Resolve scripting API",
            payload,
        )

    def marker_list(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        markers = self._markers(timeline)
        return {
            "timeline": self._timeline_summary(timeline),
            "markers": markers,
            "count": len(markers),
        }

    def marker_add(
        self,
        frame: float,
        color: str,
        name: str,
        note: str = "",
        duration: float = 1,
        custom_data: str = "",
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        frame = self._validate_number(frame, "frame", minimum=0, allow_zero=True)
        duration = self._validate_number(duration, "duration", minimum=0, allow_zero=False)
        color = self._validate_text(color, "color")
        name = self._validate_text(name, "name")
        note = note or ""
        custom_data = custom_data or ""
        timeline = self._resolve_timeline(timeline_name)
        marker = {
            "frame": self._normalize_number(frame),
            "color": color,
            "name": name,
            "note": note,
            "duration": self._normalize_number(duration),
            "custom_data": custom_data,
        }

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "marker": marker,
                "would_add": True,
                "dry_run": True,
            }

        if not timeline.AddMarker(frame, color, name, note, duration, custom_data):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to add marker at frame: {frame}")

        return {
            "timeline": self._timeline_summary(timeline),
            "marker": marker,
            "added": True,
            "dry_run": False,
        }

    def marker_update(
        self,
        frame: float,
        color: str | None = None,
        name: str | None = None,
        note: str | None = None,
        duration: float | None = None,
        custom_data: str | None = None,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        frame = self._validate_number(frame, "frame", minimum=0, allow_zero=True)
        if all(value is None for value in (color, name, note, duration, custom_data)):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "At least one marker field is required")
        timeline = self._resolve_timeline(timeline_name)
        existing = self._marker_at_frame(timeline, frame)
        if existing is None:
            raise DavinciError(ErrorCode.MARKER_NOT_FOUND, f"Timeline marker not found at frame: {frame}")

        updated = {
            "frame": self._normalize_number(frame),
            "color": self._validate_text(color, "color") if color is not None else existing["color"],
            "name": self._validate_text(name, "name") if name is not None else existing["name"],
            "note": note if note is not None else existing.get("note", ""),
            "duration": (
                self._normalize_number(self._validate_number(duration, "duration", minimum=0, allow_zero=False))
                if duration is not None
                else existing["duration"]
            ),
            "custom_data": custom_data if custom_data is not None else existing.get("custom_data", ""),
        }

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "marker": updated,
                "previous_marker": existing,
                "would_update": True,
                "dry_run": True,
            }

        if custom_data is not None and all(value is None for value in (color, name, note, duration)):
            if self._safe_call(timeline, "UpdateMarkerCustomData", frame, custom_data) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to update marker custom data at frame: {frame}")
        else:
            if self._safe_call(timeline, "DeleteMarkerAtFrame", frame) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to replace marker at frame: {frame}")
            if self._safe_call(
                timeline,
                "AddMarker",
                frame,
                updated["color"],
                updated["name"],
                updated["note"],
                updated["duration"],
                updated["custom_data"],
            ) is not True:
                raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to recreate marker at frame: {frame}")

        return {
            "timeline": self._timeline_summary(timeline),
            "marker": updated,
            "previous_marker": existing,
            "updated": True,
            "dry_run": False,
        }

    def marker_delete(
        self,
        frame: float | None = None,
        color: str | None = None,
        custom_data: str | None = None,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        selectors = [frame is not None, bool(color), bool(custom_data)]
        if sum(1 for selected in selectors if selected) != 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Use exactly one marker selector: frame, color, or custom_data")

        timeline = self._resolve_timeline(timeline_name)
        selector: dict[str, Any]
        markers: list[dict]
        if frame is not None:
            frame = self._validate_number(frame, "frame", minimum=0, allow_zero=True)
            marker = self._marker_at_frame(timeline, frame)
            if marker is None:
                raise DavinciError(ErrorCode.MARKER_NOT_FOUND, f"Timeline marker not found at frame: {frame}")
            selector = {"frame": self._normalize_number(frame)}
            markers = [marker]
            delete_method = ("DeleteMarkerAtFrame", frame)
        elif color:
            color = self._validate_text(color, "color")
            selector = {"color": color}
            markers = [marker for marker in self._markers(timeline) if marker["color"] == color or color == "All"]
            delete_method = ("DeleteMarkersByColor", color)
        else:
            custom_data = self._validate_text(custom_data or "", "custom_data")
            selector = {"custom_data": custom_data}
            markers = [marker for marker in self._markers(timeline) if marker.get("custom_data") == custom_data]
            delete_method = ("DeleteMarkerByCustomData", custom_data)

        if not markers:
            raise DavinciError(ErrorCode.MARKER_NOT_FOUND, "No timeline markers match selector", selector)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "selector": selector,
                "markers": markers,
                "would_delete": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, delete_method[0], delete_method[1]) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to delete timeline markers", selector)

        return {
            "timeline": self._timeline_summary(timeline),
            "selector": selector,
            "markers": markers,
            "deleted": True,
            "dry_run": False,
        }

    def append(
        self,
        media_id: str,
        timeline_name: str | None = None,
        track_type: str = "all",
        track_index: int = 1,
        start_frame: int | None = None,
        end_frame: int | None = None,
        record_frame: int | None = None,
        dry_run: bool = False,
        media_pool_item: Any | None = None,
    ) -> dict:
        media_id = self._validate_text(media_id, "media_id")
        track_type = self._validate_append_track_type(track_type)
        track_index = self._validate_positive_int(track_index, "track_index")
        start_frame = self._validate_optional_frame(start_frame, "start_frame")
        end_frame = self._validate_optional_frame(end_frame, "end_frame")
        record_frame = self._validate_optional_frame(record_frame, "record_frame")
        if start_frame is not None and end_frame is not None and end_frame < start_frame:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "end_frame must be greater than or equal to start_frame",
                {"start_frame": start_frame, "end_frame": end_frame},
            )

        project = self.adapter.current_project()
        timeline = self._resolve_timeline(timeline_name)
        clip = media_pool_item or self._find_media_pool_clip(media_id)
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")

        clip_info = self._append_clip_info(
            clip=clip,
            media_id=media_id,
            track_type=track_type,
            track_index=track_index,
            start_frame=start_frame,
            end_frame=end_frame,
            record_frame=record_frame,
        )

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "clip_info": self._public_clip_info(clip_info),
                "would_append": True,
                "dry_run": True,
            }

        previous_timeline = project.GetCurrentTimeline()
        changed_timeline = previous_timeline is not timeline
        if changed_timeline and not project.SetCurrentTimeline(timeline):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to select timeline before append: {timeline.GetName()}",
            )

        before_end_frame = self._safe_call(timeline, "GetEndFrame")
        try:
            appended = self.adapter.media_pool().AppendToTimeline([self._resolve_clip_info(clip_info)])
        finally:
            if changed_timeline and previous_timeline is not None:
                project.SetCurrentTimeline(previous_timeline)

        appended_items = self._normalize_appended_items(appended)
        if not appended_items:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to append clip to timeline: {media_id}",
                {"timeline": timeline.GetName(), "media_id": media_id},
            )
        item_summaries = [self._timeline_item_summary(item) for item in appended_items]
        after_end_frame = self._safe_call(timeline, "GetEndFrame")
        if self._is_noop_append(before_end_frame, after_end_frame, item_summaries):
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Append returned no usable timeline item and did not change timeline duration: {media_id}",
                {
                    "timeline": timeline.GetName(),
                    "media_id": media_id,
                    "before_end_frame": before_end_frame,
                    "after_end_frame": after_end_frame,
                    "items": item_summaries,
                },
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "clip_info": self._public_clip_info(clip_info),
            "appended": True,
            "appended_count": len(appended_items),
            "items": item_summaries,
            "dry_run": False,
        }

    def append_batch(
        self,
        clips: list[dict[str, Any]],
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        """Append a deterministic batch in one Resolve API call."""

        if not isinstance(clips, list) or not clips:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "clips must be a non-empty list")
        if len(clips) > 1000:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "clips cannot contain more than 1000 entries")

        project = self.adapter.current_project()
        timeline = self._resolve_timeline(timeline_name)
        media_cache: dict[str, Any] = {}
        clip_infos: list[dict[str, Any]] = []
        expected: list[dict[str, Any]] = []
        for index, raw in enumerate(clips):
            if not isinstance(raw, dict):
                raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"clips[{index}] must be an object")
            media_id = self._validate_text(raw.get("media_id"), f"clips[{index}].media_id")
            track_type = self._validate_append_track_type(raw.get("track_type", "video"))
            if track_type == "all":
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"clips[{index}].track_type must be video or audio for deterministic batching",
                )
            track_index = self._validate_positive_int(raw.get("track_index", 1), f"clips[{index}].track_index")
            start_frame = self._validate_optional_frame(raw.get("start_frame"), f"clips[{index}].start_frame")
            end_frame = self._validate_optional_frame(raw.get("end_frame"), f"clips[{index}].end_frame")
            record_frame = self._validate_optional_frame(raw.get("record_frame"), f"clips[{index}].record_frame")
            if start_frame is None or end_frame is None or record_frame is None:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"clips[{index}] requires start_frame, end_frame, and record_frame",
                )
            if end_frame <= start_frame:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"clips[{index}].end_frame must be greater than start_frame",
                )
            clip = media_cache.get(media_id)
            if clip is None:
                clip = self._find_media_pool_clip(media_id)
                if clip is None:
                    raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
                media_cache[media_id] = clip
            info = self._append_clip_info(
                clip=clip,
                media_id=media_id,
                track_type=track_type,
                track_index=track_index,
                start_frame=start_frame,
                end_frame=end_frame,
                record_frame=record_frame,
            )
            clip_infos.append(info)
            expected.append(
                {
                    "index": index,
                    "track_type": track_type,
                    "track_index": track_index,
                    "start_frame": record_frame,
                    "end_frame": record_frame + end_frame - start_frame,
                    "duration": end_frame - start_frame,
                }
            )

        self._assert_batch_ranges_do_not_overlap(expected)
        self._assert_batch_target_ranges_are_empty(timeline, expected)
        public_infos = [self._public_clip_info(info) for info in clip_infos]
        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "clip_infos": public_infos,
                "expected_items": expected,
                "would_append": True,
                "append_call_count": 1,
                "dry_run": True,
            }

        involved_tracks = sorted({(entry["track_type"], entry["track_index"]) for entry in expected})
        before_ids = self._timeline_item_ids(timeline, involved_tracks)
        previous_timeline = project.GetCurrentTimeline()
        changed_timeline = previous_timeline is not timeline
        if changed_timeline and not project.SetCurrentTimeline(timeline):
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to select timeline before append: {timeline.GetName()}")
        appended_items: list[Any] = []
        try:
            appended = self.adapter.media_pool().AppendToTimeline(
                [self._resolve_clip_info(info) for info in clip_infos]
            )
            appended_items = self._normalize_appended_items(appended)
        except BaseException as exc:
            recovery = self._rollback_batch_items(timeline, before_ids, involved_tracks, appended_items)
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Batch append failed",
                {
                    "exception": str(exc) or type(exc).__name__,
                    "rollback": recovery,
                    "unknown_state": recovery.get("verified") is not True,
                },
            ) from exc
        finally:
            if changed_timeline and previous_timeline is not None:
                project.SetCurrentTimeline(previous_timeline)

        summaries = [self._timeline_item_summary(item) for item in appended_items]
        differences = self._batch_append_differences(expected, summaries)
        if differences:
            recovery = self._rollback_batch_items(timeline, before_ids, involved_tracks, appended_items)
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Batch append readback verification failed",
                {
                    "differences": differences,
                    "items": summaries,
                    "rollback": recovery,
                    "unknown_state": recovery.get("verified") is not True,
                },
            )
        return {
            "timeline": self._timeline_summary(timeline),
            "clip_infos": public_infos,
            "appended": True,
            "appended_count": len(summaries),
            "append_call_count": 1,
            "items": summaries,
            "verified": True,
            "dry_run": False,
        }

    def _assert_batch_ranges_do_not_overlap(self, expected: list[dict[str, Any]]) -> None:
        ordered = sorted(expected, key=lambda item: (item["track_type"], item["track_index"], item["start_frame"]))
        for previous, current in zip(ordered, ordered[1:]):
            same_track = (previous["track_type"], previous["track_index"]) == (
                current["track_type"],
                current["track_index"],
            )
            if same_track and current["start_frame"] < previous["end_frame"]:
                raise DavinciError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Batch clip ranges overlap",
                    {"previous": previous, "current": current},
                )

    def _assert_batch_target_ranges_are_empty(self, timeline: Any, expected: list[dict[str, Any]]) -> None:
        by_track: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for entry in expected:
            by_track.setdefault((entry["track_type"], entry["track_index"]), []).append(entry)
        for (track_type, track_index), ranges in by_track.items():
            for item in self._safe_call(timeline, "GetItemListInTrack", track_type, track_index) or []:
                summary = self._timeline_item_summary(item)
                item_start = summary.get("start_frame")
                item_end = summary.get("end_frame")
                if not isinstance(item_start, (int, float)) or not isinstance(item_end, (int, float)):
                    continue
                for target in ranges:
                    if item_start < target["end_frame"] and item_end > target["start_frame"]:
                        raise DavinciError(
                            ErrorCode.INVALID_ARGUMENT,
                            "Batch target range is not empty",
                            {"target": target, "existing_item": summary},
                        )

    def _timeline_item_ids(self, timeline: Any, tracks: list[tuple[str, int]]) -> set[str]:
        result: set[str] = set()
        for track_type, track_index in tracks:
            for item in self._safe_call(timeline, "GetItemListInTrack", track_type, track_index) or []:
                item_id = self._safe_call(item, "GetUniqueId")
                if isinstance(item_id, str) and item_id:
                    result.add(item_id)
        return result

    def _batch_append_differences(self, expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> list[dict[str, Any]]:
        differences: list[dict[str, Any]] = []
        if len(actual) != len(expected):
            differences.append({"field": "count", "expected": len(expected), "actual": len(actual)})
            return differences
        for expected_item, actual_item in zip(expected, actual):
            for field in ("start_frame", "end_frame", "duration", "track_type", "track_index"):
                value = actual_item.get(field)
                if value is not None and value != expected_item[field]:
                    differences.append(
                        {"index": expected_item["index"], "field": field, "expected": expected_item[field], "actual": value}
                    )
        return differences

    def _rollback_batch_items(
        self,
        timeline: Any,
        before_ids: set[str],
        tracks: list[tuple[str, int]],
        returned_items: list[Any],
    ) -> dict[str, Any]:
        current: dict[str, Any] = {}
        for track_type, track_index in tracks:
            for item in self._safe_call(timeline, "GetItemListInTrack", track_type, track_index) or []:
                item_id = self._safe_call(item, "GetUniqueId")
                if isinstance(item_id, str) and item_id and item_id not in before_ids:
                    current[item_id] = item
        for item in returned_items:
            item_id = self._safe_call(item, "GetUniqueId")
            if isinstance(item_id, str) and item_id and item_id not in before_ids:
                current[item_id] = item
        if not current:
            return {"attempted": False, "deleted_ids": [], "verified": True}
        deleted = self._safe_call(timeline, "DeleteClips", list(current.values()), False) is True
        remaining = self._timeline_item_ids(timeline, tracks) - before_ids
        return {
            "attempted": True,
            "deleted_ids": sorted(current),
            "delete_returned": deleted,
            "remaining_new_ids": sorted(remaining),
            "verified": deleted and not remaining,
        }

    def _resolve_timeline(self, timeline_name: str | None = None) -> Any:
        if timeline_name:
            project = self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_name(timeline_name))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _timeline_count(self, project: Any) -> int:
        return self._safe_int(project.GetTimelineCount())

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        for index in range(1, self._timeline_count(project) + 1):
            timeline = project.GetTimelineByIndex(index)
            if timeline is not None and timeline.GetName() == name:
                return timeline
        return None

    def _timeline_summary(self, timeline: Any, index: int | None = None, current: Any | None = None) -> dict:
        summary = {
            "name": timeline.GetName(),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "width": self._safe_call(timeline, "GetSetting", "timelineResolutionWidth"),
            "height": self._safe_call(timeline, "GetSetting", "timelineResolutionHeight"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }
        if index is not None:
            summary["index"] = index
        if current is not None:
            summary["current"] = self._is_current_timeline(timeline, current)
        return summary

    def _track_summary(self, timeline: Any, track_type: str, track_index: int) -> dict:
        return {
            "index": track_index,
            "name": self._safe_call(timeline, "GetTrackName", track_type, track_index) or "",
            "enabled": self._safe_call(timeline, "GetIsTrackEnabled", track_type, track_index),
            "locked": self._safe_call(timeline, "GetIsTrackLocked", track_type, track_index),
            "sub_type": self._safe_call(timeline, "GetTrackSubType", track_type, track_index) or "",
        }

    def _resolve_track(self, timeline_name: str | None, track_type: str, track_index: int) -> tuple[Any, str, int]:
        timeline = self._resolve_timeline(timeline_name)
        track_type = self._validate_timeline_track_type(track_type)
        track_index = self._validate_positive_int(track_index, "track_index")
        count = self._safe_int(timeline.GetTrackCount(track_type))
        if track_index > count:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Track does not exist: {track_type} {track_index}",
                {"track_type": track_type, "track_index": track_index, "track_count": count},
            )
        return timeline, track_type, track_index

    def _track_bool_set(
        self,
        timeline: Any,
        track_type: str,
        track_index: int,
        field: str,
        value: bool,
        getter: str,
        setter: str,
        dry_run: bool,
    ) -> dict:
        before = self._safe_call(timeline, getter, track_type, track_index)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "track": self._track_summary(timeline, track_type, track_index),
                field: value,
                f"would_set_{field}": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, setter, track_type, track_index, value) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                f"Failed to set track {field}: {track_type} {track_index}",
                {"track_type": track_type, "track_index": track_index, field: value},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "track": self._track_summary(timeline, track_type, track_index),
            f"previous_{field}": before,
            f"{field}_set": True,
            "dry_run": False,
        }

    def _ensure_subtitle_track_count(self, timeline: Any, track_index: int) -> None:
        while self._safe_int(timeline.GetTrackCount("subtitle")) < track_index:
            before_count = self._safe_int(timeline.GetTrackCount("subtitle"))
            if self._add_track(timeline, "subtitle", None, None) is not True:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    f"Failed to add subtitle track {before_count + 1}",
                    {"track_index": track_index, "track_count": before_count},
                )
            after_count = self._safe_int(timeline.GetTrackCount("subtitle"))
            if after_count <= before_count:
                raise DavinciError(
                    ErrorCode.OPERATION_FAILED,
                    "Subtitle track add returned success but track count did not increase",
                    {"track_index": track_index, "track_count": before_count},
                )

    def _subtitle_import_api_notes(self) -> dict[str, bool | str]:
        return {
            "direct_subtitle_insert_api": False,
            "subtitle_region_api": False,
            "uses_media_pool_import_media": True,
            "uses_media_pool_append_to_timeline": True,
            "uses_import_into_timeline": False,
            "import_into_timeline_documented_for_aaf": True,
            "append_to_timeline_media_type_omitted_for_subtitles": True,
            "arbitrary_subtitle_target_track_supported": False,
            "target_track_requires_live_verification": True,
        }

    def _media_pool_item_summary(self, item: Any) -> dict:
        properties = self._safe_call(item, "GetClipProperty") or {}
        return {
            "name": self._safe_call(item, "GetName"),
            "media_id": self._safe_call(item, "GetMediaId"),
            "unique_id": self._safe_call(item, "GetUniqueId"),
            "type": properties.get("Type"),
            "path": properties.get("File Path"),
            "duration": properties.get("Duration"),
            "start_timecode": properties.get("Start TC"),
            "end_timecode": properties.get("End TC"),
        }

    def _normalize_media_pool_items(self, imported: Any) -> list[Any]:
        if imported is None or imported is False:
            return []
        if isinstance(imported, list):
            return [item for item in imported if item is not None]
        if isinstance(imported, tuple):
            return [item for item in imported if item is not None]
        if imported is True:
            return []
        return [imported]

    def _subtitle_item_counts(self, timeline: Any) -> dict[int, int]:
        counts = {}
        track_count = self._safe_int(timeline.GetTrackCount("subtitle"))
        for index in range(1, track_count + 1):
            counts[index] = len(self._safe_call(timeline, "GetItemListInTrack", "subtitle", index) or [])
        return counts

    def _track_add_options(self, track_type: str, index: int | None, audio_type: str | None) -> dict | None:
        options: dict[str, Any] = {}
        if index is not None:
            options["index"] = index
        if track_type == "audio" and audio_type is not None:
            options["audioType"] = audio_type
        return options or None

    def _add_track(self, timeline: Any, track_type: str, options: dict | None, audio_type: str | None) -> Any:
        method = getattr(timeline, "AddTrack", None)
        if method is None:
            return None
        if options is not None:
            return method(track_type, options)
        if track_type == "audio" and audio_type is not None:
            return method(track_type, audio_type)
        try:
            return method(track_type)
        except TypeError:
            return method(track_type, {})

    def _marker_summary(self, frame: Any, marker: dict) -> dict:
        return {
            "frame": self._normalize_number(float(frame)),
            "color": marker.get("color"),
            "name": marker.get("name"),
            "note": marker.get("note", ""),
            "duration": self._normalize_number(float(marker.get("duration", 0))),
            "custom_data": marker.get("customData", ""),
        }

    def _markers(self, timeline: Any) -> list[dict]:
        markers = [self._marker_summary(frame, marker) for frame, marker in (timeline.GetMarkers() or {}).items()]
        markers.sort(key=lambda marker: marker["frame"])
        return markers

    def _marker_at_frame(self, timeline: Any, frame: float) -> dict | None:
        normalized = self._normalize_number(frame)
        for marker in self._markers(timeline):
            if marker["frame"] == normalized:
                return marker
        return None

    def _append_clip_info(
        self,
        clip: Any,
        media_id: str,
        track_type: str,
        track_index: int,
        start_frame: int | None,
        end_frame: int | None,
        record_frame: int | None,
    ) -> dict:
        clip_info = {
            "media_pool_item": clip,
            "media_id": media_id,
            "clip_name": self._safe_call(clip, "GetName"),
            "track_type": track_type,
        }
        if track_type != "all":
            clip_info["track_index"] = track_index
            clip_info["media_type"] = self.APPEND_MEDIA_TYPES[track_type]
        if start_frame is not None:
            clip_info["start_frame"] = start_frame
        if end_frame is not None:
            clip_info["end_frame"] = end_frame
        if record_frame is not None:
            clip_info["record_frame"] = record_frame
        return clip_info

    def _resolve_clip_info(self, clip_info: dict) -> dict:
        resolve_info = {"mediaPoolItem": clip_info["media_pool_item"]}
        if "media_type" in clip_info:
            resolve_info["mediaType"] = clip_info["media_type"]
        if "track_index" in clip_info:
            resolve_info["trackIndex"] = clip_info["track_index"]
        for public_key, resolve_key in [
            ("start_frame", "startFrame"),
            ("end_frame", "endFrame"),
            ("record_frame", "recordFrame"),
        ]:
            if public_key in clip_info:
                resolve_info[resolve_key] = clip_info[public_key]
        return resolve_info

    def _public_clip_info(self, clip_info: dict) -> dict:
        public = {
            "media_id": clip_info["media_id"],
            "clip_name": clip_info["clip_name"],
            "track_type": clip_info["track_type"],
        }
        for key in ["track_index", "media_type"]:
            if key in clip_info:
                public[key] = clip_info[key]
        for key in ["start_frame", "end_frame", "record_frame"]:
            if key in clip_info:
                public[key] = clip_info[key]
        return public

    def _timeline_item_summary(self, item: Any) -> dict:
        track_type = self._safe_call(item, "GetTrackType")
        track_index = self._safe_call(item, "GetTrackIndex")
        if track_type is None or track_index is None:
            track_type_and_index = self._safe_call(item, "GetTrackTypeAndIndex")
            if isinstance(track_type_and_index, (list, tuple)) and len(track_type_and_index) >= 2:
                track_type = track_type_and_index[0]
                track_index = track_type_and_index[1]
        media_pool_item = self._safe_call(item, "GetMediaPoolItem")
        summary = {
            "id": self._safe_call(item, "GetUniqueId"),
            "name": self._safe_call(item, "GetName"),
            "start_frame": self._safe_call(item, "GetStart"),
            "end_frame": self._safe_call(item, "GetEnd"),
            "duration": self._safe_call(item, "GetDuration"),
            "track_type": track_type,
            "track_index": track_index,
        }
        if media_pool_item is not None:
            summary["media_pool_item"] = {
                "name": self._safe_call(media_pool_item, "GetName"),
                "media_id": self._safe_call(media_pool_item, "GetMediaId"),
                "unique_id": self._safe_call(media_pool_item, "GetUniqueId"),
            }
        return summary

    def _normalize_appended_items(self, appended: Any) -> list[Any]:
        if appended is None or appended is False:
            return []
        if isinstance(appended, list):
            return [item for item in appended if item is not None]
        if isinstance(appended, tuple):
            return [item for item in appended if item is not None]
        if appended is True:
            return [appended]
        return [appended]

    def _is_noop_append(self, before_end_frame: Any, after_end_frame: Any, item_summaries: list[dict]) -> bool:
        if before_end_frame != after_end_frame:
            return False
        for item in item_summaries:
            if any(item.get(key) is not None for key in ("name", "start_frame", "end_frame")):
                return False
        return True

    def _find_media_pool_clip(self, media_id: str) -> Any | None:
        root = self.adapter.media_pool().GetRootFolder()
        return self._find_media_pool_clip_in_folder(root, media_id)

    def _find_media_pool_clip_in_folder(self, folder: Any, media_id: str) -> Any | None:
        for clip in folder.GetClipList() or []:
            if self._safe_call(clip, "GetMediaId") == media_id:
                return clip
        for child in folder.GetSubFolderList() or []:
            found = self._find_media_pool_clip_in_folder(child, media_id)
            if found is not None:
                return found
        return None

    def _is_current_timeline(self, timeline: Any, current: Any) -> bool:
        if timeline is current:
            return True
        return self._safe_call(timeline, "GetName") == self._safe_call(current, "GetName")

    def _validate_name(self, name: str) -> str:
        return self._validate_text(name, "name")

    def _validate_fps(self, fps: str) -> str:
        return self._validate_text(str(fps), "fps")

    def _validate_timecode(self, timecode: str) -> str:
        value = self._validate_text(timecode, "start_timecode")
        parts = value.split(":")
        if len(parts) != 4 or any(not part.isdigit() or len(part) != 2 for part in parts):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "start_timecode must use HH:MM:SS:FF format",
                {"value": timecode},
            )
        return value

    def _validate_settings(self, settings: dict[str, str]) -> dict[str, str]:
        validated = {}
        for key, value in settings.items():
            key = self._validate_text(key, "setting key")
            validated[key] = self._validate_text(str(value), f"setting {key}")
        return validated

    def _validate_append_track_type(self, track_type: str) -> str:
        track_type = self._validate_text(track_type, "track_type").lower()
        if track_type not in self.APPEND_TRACK_TYPES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "track_type must be all, video, or audio",
                {"track_type": track_type, "valid_track_types": list(self.APPEND_TRACK_TYPES)},
            )
        return track_type

    def _validate_timeline_track_type(self, track_type: str) -> str:
        track_type = self._validate_text(track_type, "track_type").lower()
        if track_type not in self.TRACK_TYPES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "track_type must be video, audio, or subtitle",
                {"track_type": track_type, "valid_track_types": list(self.TRACK_TYPES)},
            )
        return track_type

    def _validate_positive_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 1")
        return number

    def _validate_optional_positive_int(self, value: Any, field: str) -> int | None:
        if value is None:
            return None
        return self._validate_positive_int(value, field)

    def _validate_optional_frame(self, value: Any, field: str) -> int | None:
        if value is None:
            return None
        try:
            frame = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if frame < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 0")
        return frame

    def _validate_subtitle_file(self, file_path: str) -> Path:
        source = Path(self._validate_text(file_path, "file_path")).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")
        if not source.is_file():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path is not a file: {source}")
        if source.suffix.lower() not in self.SUBTITLE_EXTENSIONS:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "Unsupported subtitle file extension",
                {"path": str(source), "valid_extensions": list(self.SUBTITLE_EXTENSIONS)},
            )
        return source

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _validate_number(self, value: float, field: str, minimum: float, allow_zero: bool) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be numeric") from exc
        if not math.isfinite(number):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be finite")
        if number < minimum or (number == minimum and not allow_zero):
            comparator = ">=" if allow_zero else ">"
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be {comparator} {minimum}")
        return number

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)

    def _safe_int(self, value: Any) -> int:
        if value is None:
            return 0
        return int(value)

    def _normalize_number(self, value: float) -> int | float:
        if float(value).is_integer():
            return int(value)
        return value
