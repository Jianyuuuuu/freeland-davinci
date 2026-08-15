from __future__ import annotations

from pathlib import Path
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.item import ItemService


class TimelineAdvancedService:
    MARK_TYPES = ("all", "video", "audio")
    AUTO_CAPTION_LANGUAGES = {
        "auto": "AUTO_CAPTION_AUTO",
        "danish": "AUTO_CAPTION_DANISH",
        "dutch": "AUTO_CAPTION_DUTCH",
        "english": "AUTO_CAPTION_ENGLISH",
        "french": "AUTO_CAPTION_FRENCH",
        "german": "AUTO_CAPTION_GERMAN",
        "italian": "AUTO_CAPTION_ITALIAN",
        "japanese": "AUTO_CAPTION_JAPANESE",
        "korean": "AUTO_CAPTION_KOREAN",
        "mandarin-simplified": "AUTO_CAPTION_MANDARIN_SIMPLIFIED",
        "mandarin-traditional": "AUTO_CAPTION_MANDARIN_TRADITIONAL",
        "norwegian": "AUTO_CAPTION_NORWEGIAN",
        "portuguese": "AUTO_CAPTION_PORTUGUESE",
        "russian": "AUTO_CAPTION_RUSSIAN",
        "spanish": "AUTO_CAPTION_SPANISH",
        "swedish": "AUTO_CAPTION_SWEDISH",
    }
    AUTO_CAPTION_PRESETS = {
        "default": "AUTO_CAPTION_SUBTITLE_DEFAULT",
        "subtitle-default": "AUTO_CAPTION_SUBTITLE_DEFAULT",
        "teletext": "AUTO_CAPTION_TELETEXT",
        "netflix": "AUTO_CAPTION_NETFLIX",
    }
    AUTO_CAPTION_LINE_BREAKS = {
        "single": "AUTO_CAPTION_LINE_SINGLE",
        "double": "AUTO_CAPTION_LINE_DOUBLE",
    }
    GENERATOR_TYPES = {
        "standard": "InsertGeneratorIntoTimeline",
        "fusion": "InsertFusionGeneratorIntoTimeline",
        "ofx": "InsertOFXGeneratorIntoTimeline",
    }
    TITLE_TYPES = {
        "standard": "InsertTitleIntoTimeline",
        "fusion": "InsertFusionTitleIntoTimeline",
    }

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def current_timecode(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        return {"timeline": self._timeline_summary(timeline), "timecode": self._safe_call(timeline, "GetCurrentTimecode")}

    def set_current_timecode(self, timecode: str, timeline_name: str | None = None, dry_run: bool = False) -> dict:
        timecode = self._validate_timecode(timecode, "timecode")
        timeline = self._resolve_timeline(timeline_name)
        current = self._safe_call(timeline, "GetCurrentTimecode")

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "current_timecode": current,
                "timecode": timecode,
                "would_set_timecode": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "SetCurrentTimecode", timecode) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to set current timecode: {timecode}")

        return {
            "timeline": self._timeline_summary(timeline),
            "previous_timecode": current,
            "timecode": self._safe_call(timeline, "GetCurrentTimecode"),
            "timecode_set": True,
            "dry_run": False,
        }

    def unique_id(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        unique_id = self._safe_call(timeline, "GetUniqueId")
        if not unique_id:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Timeline unique id is unavailable")
        return {"timeline": self._timeline_summary(timeline), "unique_id": unique_id}

    def duplicate(self, timeline_name: str | None = None, name: str | None = None, dry_run: bool = False) -> dict:
        project = self.adapter.current_project()
        timeline = self._resolve_timeline(timeline_name, project=project)
        duplicate_name = self._validate_text(name, "name") if name is not None else None
        if duplicate_name and self._find_timeline(project, duplicate_name) is not None:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Timeline already exists: {duplicate_name}")

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "name": duplicate_name,
                "would_duplicate": True,
                "dry_run": True,
            }

        method = getattr(timeline, "DuplicateTimeline", None)
        if method is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Timeline duplication is unavailable")
        duplicated = method(duplicate_name) if duplicate_name else method()
        if duplicated is None or duplicated is False:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to duplicate timeline",
                {"timeline": self._safe_call(timeline, "GetName"), "name": duplicate_name},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "duplicate": self._timeline_summary(duplicated),
            "duplicated": True,
            "dry_run": False,
        }

    def delete(self, timeline_names: list[str], dry_run: bool = False) -> dict:
        names = self._validate_names(timeline_names, "timeline_names")
        project = self.adapter.current_project()
        timelines = []
        for name in names:
            timeline = self._find_timeline(project, name)
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {name}")
            timelines.append(timeline)
        summaries = [self._timeline_summary(timeline) for timeline in timelines]

        if dry_run:
            return {"timelines": summaries, "count": len(summaries), "would_delete": True, "dry_run": True}

        if self._safe_call(self.adapter.media_pool(), "DeleteTimelines", timelines) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to delete timelines", {"timeline_names": names})

        return {"timelines": summaries, "count": len(summaries), "deleted": True, "dry_run": False}

    def import_timeline_from_file(self, file_path: str, options: dict[str, Any] | None = None, dry_run: bool = False) -> dict:
        source = self._validate_existing_path(file_path)
        options = self._validate_options(options or {})

        if dry_run:
            return {"path": str(source), "options": options, "would_import_timeline": True, "dry_run": True}

        timeline = self._safe_call(self.adapter.media_pool(), "ImportTimelineFromFile", str(source), options)
        if timeline is None or timeline is False:
            raise DavinciError(ErrorCode.IMPORT_FAILED, f"Failed to import timeline from file: {source}")

        return {
            "path": str(source),
            "options": options,
            "timeline": self._timeline_summary(timeline),
            "imported": True,
            "dry_run": False,
        }

    def import_into_timeline(
        self,
        file_path: str,
        timeline_name: str | None = None,
        options: dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> dict:
        source = self._validate_existing_path(file_path)
        options = self._validate_options(options or {})
        timeline = self._resolve_timeline(timeline_name)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "path": str(source),
                "options": options,
                "would_import_into_timeline": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "ImportIntoTimeline", str(source), options) is not True:
            raise DavinciError(ErrorCode.IMPORT_FAILED, f"Failed to import into timeline: {source}")

        return {
            "timeline": self._timeline_summary(timeline),
            "path": str(source),
            "options": options,
            "imported": True,
            "dry_run": False,
        }

    def mark_get(self, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        return {"timeline": self._timeline_summary(timeline), "marks": self._safe_call(timeline, "GetMarkInOut") or {}}

    def mark_set(
        self,
        in_frame: int,
        out_frame: int,
        mark_type: str = "all",
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        mark_type = self._validate_mark_type(mark_type)
        in_frame = self._validate_frame(in_frame, "in_frame")
        out_frame = self._validate_frame(out_frame, "out_frame")
        if out_frame < in_frame:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "out_frame must be greater than or equal to in_frame",
                {"in_frame": in_frame, "out_frame": out_frame},
            )
        timeline = self._resolve_timeline(timeline_name)
        previous = self._safe_call(timeline, "GetMarkInOut") or {}
        mark = {"in": in_frame, "out": out_frame, "type": mark_type}

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "mark": mark,
                "previous_marks": previous,
                "would_set_mark": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "SetMarkInOut", in_frame, out_frame, mark_type) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to set timeline mark in/out", mark)

        return {
            "timeline": self._timeline_summary(timeline),
            "mark": mark,
            "previous_marks": previous,
            "marks": self._safe_call(timeline, "GetMarkInOut") or {},
            "mark_set": True,
            "dry_run": False,
        }

    def mark_clear(self, mark_type: str = "all", timeline_name: str | None = None, dry_run: bool = False) -> dict:
        mark_type = self._validate_mark_type(mark_type)
        timeline = self._resolve_timeline(timeline_name)
        previous = self._safe_call(timeline, "GetMarkInOut") or {}

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "type": mark_type,
                "previous_marks": previous,
                "would_clear_mark": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "ClearMarkInOut", mark_type) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to clear timeline mark in/out", {"type": mark_type})

        return {
            "timeline": self._timeline_summary(timeline),
            "type": mark_type,
            "previous_marks": previous,
            "marks": self._safe_call(timeline, "GetMarkInOut") or {},
            "mark_cleared": True,
            "dry_run": False,
        }

    def detect_scene_cuts(self, timeline_name: str | None = None, dry_run: bool = False) -> dict:
        timeline = self._resolve_timeline(timeline_name)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "would_detect_scene_cuts": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "DetectSceneCuts") is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to detect scene cuts on timeline")

        return {
            "timeline": self._timeline_summary(timeline),
            "detected_scene_cuts": True,
            "dry_run": False,
        }

    def create_subtitles_from_audio(
        self,
        timeline_name: str | None = None,
        language: str = "auto",
        preset: str = "default",
        chars_per_line: int = 42,
        line_break: str = "single",
        gap: int = 0,
        dry_run: bool = False,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        settings = self._auto_caption_settings(
            language=language,
            preset=preset,
            chars_per_line=chars_per_line,
            line_break=line_break,
            gap=gap,
        )

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "settings": settings,
                "would_create_subtitles": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "CreateSubtitlesFromAudio", settings) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to create subtitles from timeline audio", settings)

        return {
            "timeline": self._timeline_summary(timeline),
            "settings": settings,
            "created_subtitles": True,
            "dry_run": False,
        }

    def insert_generator(
        self,
        name: str,
        generator_type: str = "standard",
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        generator_type = self._validate_choice(generator_type, "generator_type", self.GENERATOR_TYPES)
        name = self._validate_text(name, "name")
        return self._insert(
            timeline_name=timeline_name,
            method_name=self.GENERATOR_TYPES[generator_type],
            kind="generator",
            variant=generator_type,
            name=name,
            dry_run=dry_run,
        )

    def insert_fusion_composition(self, timeline_name: str | None = None, dry_run: bool = False) -> dict:
        return self._insert(
            timeline_name=timeline_name,
            method_name="InsertFusionCompositionIntoTimeline",
            kind="fusion_composition",
            variant="fusion",
            name=None,
            dry_run=dry_run,
        )

    def create_fusion_clip(
        self,
        timeline_name: str | None = None,
        track_type: str = "video",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
        dry_run: bool = False,
    ) -> dict:
        item_service = ItemService(self.adapter)
        timeline, item = item_service._target(
            timeline_name,
            track_type,
            track_index,
            item_index,
            name,
            item_id,
            current,
        )
        source = item_service._item_summary(item, track_type=track_type, track_index=track_index)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "source_items": [source],
                "would_create_fusion_clip": True,
                "dry_run": True,
            }

        fusion_clip = self._safe_call(timeline, "CreateFusionClip", [item])
        if fusion_clip is None or fusion_clip is False:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to create Fusion clip from timeline item",
                {"source_items": [source]},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "source_items": [source],
            "fusion_clip": item_service._item_summary(fusion_clip),
            "created": True,
            "dry_run": False,
        }

    def insert_title(
        self,
        name: str,
        title_type: str = "standard",
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        title_type = self._validate_choice(title_type, "title_type", self.TITLE_TYPES)
        name = self._validate_text(name, "name")
        return self._insert(
            timeline_name=timeline_name,
            method_name=self.TITLE_TYPES[title_type],
            kind="title",
            variant=title_type,
            name=name,
            dry_run=dry_run,
        )

    def _insert(
        self,
        timeline_name: str | None,
        method_name: str,
        kind: str,
        variant: str,
        name: str | None,
        dry_run: bool,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        request = {"kind": kind, "variant": variant, "name": name}

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "insert": request,
                f"would_insert_{kind}": True,
                "dry_run": True,
            }

        method = getattr(timeline, method_name, None)
        if method is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Timeline insert method is unavailable: {method_name}")
        item = method(name) if name is not None else method()
        if item is None or item is False:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to insert timeline {kind}", request)

        return {
            "timeline": self._timeline_summary(timeline),
            "insert": request,
            "item": self._timeline_item_summary(item),
            "inserted": True,
            "dry_run": False,
        }

    def _resolve_timeline(self, timeline_name: str | None = None, project: Any | None = None) -> Any:
        if timeline_name:
            project = project or self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_text(timeline_name, "timeline"))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        count = int(project.GetTimelineCount() or 0)
        for index in range(1, count + 1):
            timeline = project.GetTimelineByIndex(index)
            if timeline is not None and self._safe_call(timeline, "GetName") == name:
                return timeline
        return None

    def _timeline_summary(self, timeline: Any) -> dict:
        return {
            "name": self._safe_call(timeline, "GetName"),
            "unique_id": self._safe_call(timeline, "GetUniqueId"),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }

    def _timeline_item_summary(self, item: Any) -> dict:
        return {
            "name": self._safe_call(item, "GetName"),
            "unique_id": self._safe_call(item, "GetUniqueId"),
            "start_frame": self._safe_call(item, "GetStart"),
            "end_frame": self._safe_call(item, "GetEnd"),
            "track_type": self._safe_call(item, "GetTrackType"),
            "track_index": self._safe_call(item, "GetTrackIndex"),
        }

    def _validate_existing_path(self, file_path: str) -> Path:
        source = Path(self._validate_text(file_path, "file_path")).expanduser().resolve()
        if not source.exists():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path does not exist: {source}")
        if not source.is_file():
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"Path is not a file: {source}")
        return source

    def _validate_options(self, options: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(options, dict):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "options must be a dictionary")
        validated = {}
        for key, value in options.items():
            validated[self._validate_text(str(key), "option key")] = value
        return validated

    def _validate_names(self, values: list[str], field: str) -> list[str]:
        if not values:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        names = [self._validate_text(value, field) for value in values]
        if len(set(names)) != len(names):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} contains duplicate names")
        return names

    def _validate_mark_type(self, mark_type: str) -> str:
        mark_type = self._validate_text(mark_type, "type").lower()
        if mark_type not in self.MARK_TYPES:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                "type must be all, video, or audio",
                {"type": mark_type, "valid_types": list(self.MARK_TYPES)},
            )
        return mark_type

    def _validate_choice(self, value: str, field: str, choices: dict[str, str]) -> str:
        value = self._validate_text(value, field).lower().replace("_", "-")
        if value not in choices:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field} must be one of: {', '.join(choices)}",
                {field: value, "valid_values": list(choices)},
            )
        return value

    def _validate_frame(self, value: Any, field: str) -> int:
        try:
            frame = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if frame < 0:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 0")
        return frame

    def _validate_timecode(self, timecode: str, field: str) -> str:
        value = self._validate_text(timecode, field)
        normalized = value.replace(";", ":")
        parts = normalized.split(":")
        if len(parts) != 4 or any(not part.isdigit() or len(part) != 2 for part in parts):
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field} must use HH:MM:SS:FF or HH:MM:SS;FF format",
                {"value": timecode},
            )
        return value

    def _auto_caption_settings(
        self,
        language: str,
        preset: str,
        chars_per_line: int,
        line_break: str,
        gap: int,
    ) -> dict:
        language = self._validate_choice(language, "language", self.AUTO_CAPTION_LANGUAGES)
        preset = self._validate_choice(preset, "preset", self.AUTO_CAPTION_PRESETS)
        line_break = self._validate_choice(line_break, "line_break", self.AUTO_CAPTION_LINE_BREAKS)
        chars_per_line = self._validate_int_range(chars_per_line, "chars_per_line", 1, 60)
        gap = self._validate_int_range(gap, "gap", 0, 10)

        return {
            self._constant("SUBTITLE_LANGUAGE"): self._constant(self.AUTO_CAPTION_LANGUAGES[language]),
            self._constant("SUBTITLE_CAPTION_PRESET"): self._constant(self.AUTO_CAPTION_PRESETS[preset]),
            self._constant("SUBTITLE_CHARS_PER_LINE"): chars_per_line,
            self._constant("SUBTITLE_LINE_BREAK"): self._constant(self.AUTO_CAPTION_LINE_BREAKS[line_break]),
            self._constant("SUBTITLE_GAP"): gap,
        }

    def _validate_int_range(self, value: Any, field: str, minimum: int, maximum: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < minimum or number > maximum:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"{field} must be between {minimum} and {maximum}",
                {field: number, "minimum": minimum, "maximum": maximum},
            )
        return number

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
        if not value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} is required")
        return value

    def _constant(self, name: str) -> Any:
        return getattr(self.adapter.resolve, name, name)

    def _safe_call(self, obj: Any, method_name: str, *args: Any) -> Any:
        method = getattr(obj, method_name, None)
        if method is None:
            return None
        return method(*args)
