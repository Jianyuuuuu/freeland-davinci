from __future__ import annotations

import json
from typing import Any

from freeland_davinci.resolve import DavinciError, ErrorCode, ResolveAdapter
from freeland_davinci.services.item import ItemService


class FairlightService:
    AUDIO_SYNC_MODES = {"timecode": "AUDIO_SYNC_TIMECODE", "waveform": "AUDIO_SYNC_WAVEFORM"}
    AUDIO_SYNC_CHANNELS = {"automatic": "AUDIO_SYNC_CHANNEL_AUTOMATIC", "mix": "AUDIO_SYNC_CHANNEL_MIX"}

    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def preset_list(self) -> dict:
        presets = self._safe_call(self.adapter.resolve, "GetFairlightPresets") or []
        return {"presets": list(presets), "count": len(presets)}

    def preset_apply(self, name: str, dry_run: bool = False) -> dict:
        name = self._validate_text(name, "name")
        project = self.adapter.current_project()
        timeline = self.adapter.current_timeline()
        presets = self.preset_list()["presets"]

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "preset": name,
                "available": name in presets,
                "would_apply": True,
                "dry_run": True,
            }

        if self._safe_call(project, "ApplyFairlightPresetToCurrentTimeline", name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to apply Fairlight preset: {name}")
        return {"timeline": self._timeline_summary(timeline), "preset": name, "applied": True, "dry_run": False}

    def transcription_transcribe(
        self,
        media_id: str | None = None,
        bin_path: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        return self._transcription_action("TranscribeAudio", "transcribe", media_id, bin_path, dry_run)

    def transcription_clear(
        self,
        media_id: str | None = None,
        bin_path: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        return self._transcription_action("ClearTranscription", "clear", media_id, bin_path, dry_run)

    def audio_mapping_get(self, media_id: str) -> dict:
        clip = self._find_clip(self._validate_text(media_id, "media_id"))
        if clip is None:
            raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
        raw = self._safe_call(clip, "GetAudioMapping")
        if raw is None:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Audio mapping is not available for this media pool item")
        return {"clip": self._clip_identity(clip), "mapping": self._parse_json_mapping(raw), "raw": raw}

    def auto_sync_audio(
        self,
        media_ids: list[str],
        mode: str = "timecode",
        channel: str | int | None = None,
        retain_embedded_audio: bool = False,
        retain_video_metadata: bool = False,
        dry_run: bool = False,
    ) -> dict:
        clips = self._resolve_clips(media_ids)
        if len(clips) < 2:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Auto sync requires at least two media pool clips")
        settings = self._audio_sync_settings(mode, channel, retain_embedded_audio, retain_video_metadata)

        if dry_run:
            return {
                "clips": [self._clip_identity(clip) for clip in clips],
                "settings": settings,
                "would_sync": True,
                "dry_run": True,
            }

        if self._safe_call(self.adapter.media_pool(), "AutoSyncAudio", clips, settings) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Failed to auto sync audio")
        return {
            "clips": [self._clip_identity(clip) for clip in clips],
            "settings": settings,
            "synced": True,
            "dry_run": False,
        }

    def voice_isolation_track_get(self, track_index: int, timeline_name: str | None = None) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        track_index = self._validate_audio_track(timeline, track_index)
        state = self._get_voice_state(timeline, track_index)
        return {
            "timeline": self._timeline_summary(timeline),
            "target": {"type": "track", "track_type": "audio", "track_index": track_index},
            "state": state,
        }

    def voice_isolation_track_set(
        self,
        track_index: int,
        enabled: bool,
        amount: int | None = None,
        timeline_name: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        timeline = self._resolve_timeline(timeline_name)
        track_index = self._validate_audio_track(timeline, track_index)
        current = self._get_voice_state(timeline, track_index)
        state = self._voice_state(enabled=enabled, amount=amount, current=current)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "target": {"type": "track", "track_type": "audio", "track_index": track_index},
                "current_state": current,
                "state": state,
                "would_set_voice_isolation": True,
                "dry_run": True,
            }

        if self._safe_call(timeline, "SetVoiceIsolationState", track_index, state) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to set audio track voice isolation",
                {"track_index": track_index, "state": state},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "target": {"type": "track", "track_type": "audio", "track_index": track_index},
            "previous_state": current,
            "state": self._get_voice_state(timeline, track_index),
            "voice_isolation_set": True,
            "dry_run": False,
        }

    def voice_isolation_item_get(
        self,
        timeline_name: str | None = None,
        track_type: str = "audio",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
    ) -> dict:
        timeline, item, item_service = self._voice_target_item(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        )
        state = self._get_voice_state(item)
        return {
            "timeline": self._timeline_summary(timeline),
            "target": {"type": "item"},
            "item": item_service._item_summary(item),
            "state": state,
        }

    def voice_isolation_item_set(
        self,
        enabled: bool,
        amount: int | None = None,
        timeline_name: str | None = None,
        track_type: str = "audio",
        track_index: int = 1,
        item_index: int | None = None,
        name: str | None = None,
        item_id: str | None = None,
        current: bool = False,
        dry_run: bool = False,
    ) -> dict:
        timeline, item, item_service = self._voice_target_item(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=item_index,
            name=name,
            item_id=item_id,
            current=current,
        )
        current_state = self._get_voice_state(item)
        state = self._voice_state(enabled=enabled, amount=amount, current=current_state)
        item_summary = item_service._item_summary(item)

        if dry_run:
            return {
                "timeline": self._timeline_summary(timeline),
                "target": {"type": "item"},
                "item": item_summary,
                "current_state": current_state,
                "state": state,
                "would_set_voice_isolation": True,
                "dry_run": True,
            }

        if self._safe_call(item, "SetVoiceIsolationState", state) is not True:
            raise DavinciError(
                ErrorCode.OPERATION_FAILED,
                "Failed to set timeline item voice isolation",
                {"item": item_summary, "state": state},
            )

        return {
            "timeline": self._timeline_summary(timeline),
            "target": {"type": "item"},
            "item": item_summary,
            "previous_state": current_state,
            "state": self._get_voice_state(item),
            "voice_isolation_set": True,
            "dry_run": False,
        }

    def _transcription_action(
        self,
        method_name: str,
        verb: str,
        media_id: str | None,
        bin_path: str | None,
        dry_run: bool,
    ) -> dict:
        target = self._resolve_transcription_target(media_id, bin_path)
        target_type, target_obj, target_summary = target

        if dry_run:
            return {
                "target_type": target_type,
                "target": target_summary,
                f"would_{verb}": True,
                "dry_run": True,
            }

        if self._safe_call(target_obj, method_name) is not True:
            raise DavinciError(ErrorCode.OPERATION_FAILED, f"Failed to {verb} transcription")
        completed_key = "transcribed" if verb == "transcribe" else "cleared"
        return {"target_type": target_type, "target": target_summary, completed_key: True, "dry_run": False}

    def _resolve_transcription_target(self, media_id: str | None, bin_path: str | None) -> tuple[str, Any, dict]:
        if bool(media_id) == bool(bin_path):
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "Pass exactly one target: --media-id or --bin")
        if media_id:
            media_id = self._validate_text(media_id, "media_id")
            clip = self._find_clip(media_id)
            if clip is None:
                raise DavinciError(ErrorCode.MEDIA_NOT_FOUND, f"Media pool clip not found: {media_id}")
            return "media", clip, self._clip_identity(clip)

        parts = self._parse_bin_path(bin_path or "")
        folder = self._find_folder(parts)
        target_path = "/".join(parts)
        if folder is None:
            raise DavinciError(ErrorCode.BIN_NOT_FOUND, f"Bin not found: {target_path}")
        return "bin", folder, self._folder_summary(folder, target_path)

    def _audio_sync_settings(
        self,
        mode: str,
        channel: str | int | None,
        retain_embedded_audio: bool,
        retain_video_metadata: bool,
    ) -> dict:
        mode_key = self._constant("AUDIO_SYNC_MODE")
        channel_key = self._constant("AUDIO_SYNC_CHANNEL_NUMBER")
        retain_embedded_key = self._constant("AUDIO_SYNC_RETAIN_EMBEDDED_AUDIO")
        retain_metadata_key = self._constant("AUDIO_SYNC_RETAIN_VIDEO_METADATA")
        mode_value = self._constant(self.AUDIO_SYNC_MODES.get(self._validate_text(mode, "mode").lower(), ""))
        if not mode_value:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "mode must be timecode or waveform", {"mode": mode})

        if channel is None:
            channel_value = self._constant("AUDIO_SYNC_CHANNEL_AUTOMATIC") if mode.lower() == "waveform" else 1
        else:
            channel_text = str(channel).lower()
            if channel_text in self.AUDIO_SYNC_CHANNELS:
                channel_value = self._constant(self.AUDIO_SYNC_CHANNELS[channel_text])
            else:
                try:
                    channel_value = int(channel)
                except (TypeError, ValueError) as exc:
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, "channel must be automatic, mix, or an integer") from exc
                if channel_value < 1:
                    raise DavinciError(ErrorCode.INVALID_ARGUMENT, "channel integer must be >= 1")

        return {
            mode_key: mode_value,
            channel_key: channel_value,
            retain_embedded_key: bool(retain_embedded_audio),
            retain_metadata_key: bool(retain_video_metadata),
        }

    def _voice_target_item(
        self,
        timeline_name: str | None,
        track_type: str,
        track_index: int,
        item_index: int | None,
        name: str | None,
        item_id: str | None,
        current: bool,
    ) -> tuple[Any, Any, ItemService]:
        item_service = ItemService(self.adapter)
        default_item_index = 1 if item_index is None and not name and not item_id and not current else item_index
        timeline, item = item_service._target(
            timeline_name=timeline_name,
            track_type=track_type,
            track_index=track_index,
            item_index=default_item_index,
            name=name,
            item_id=item_id,
            current=current,
        )
        return timeline, item, item_service

    def _resolve_timeline(self, timeline_name: str | None = None) -> Any:
        if timeline_name:
            project = self.adapter.current_project()
            timeline = self._find_timeline(project, self._validate_text(timeline_name, "timeline_name"))
            if timeline is None:
                raise DavinciError(ErrorCode.TIMELINE_NOT_FOUND, f"Timeline not found: {timeline_name}")
            return timeline
        return self.adapter.current_timeline()

    def _find_timeline(self, project: Any, name: str) -> Any | None:
        count = int(self._safe_call(project, "GetTimelineCount") or 0)
        for index in range(1, count + 1):
            timeline = self._safe_call(project, "GetTimelineByIndex", index)
            if timeline is not None and self._safe_call(timeline, "GetName") == name:
                return timeline
        return None

    def _validate_audio_track(self, timeline: Any, track_index: int) -> int:
        track_index = self._validate_positive_int(track_index, "track_index")
        count = int(self._safe_call(timeline, "GetTrackCount", "audio") or 0)
        if track_index > count:
            raise DavinciError(
                ErrorCode.INVALID_ARGUMENT,
                f"Audio track does not exist: {track_index}",
                {"track_index": track_index, "track_count": count},
            )
        return track_index

    def _get_voice_state(self, obj: Any, track_index: int | None = None) -> dict:
        raw = (
            self._safe_call(obj, "GetVoiceIsolationState", track_index)
            if track_index is not None
            else self._safe_call(obj, "GetVoiceIsolationState")
        )
        if not isinstance(raw, dict):
            raise DavinciError(ErrorCode.OPERATION_FAILED, "Voice isolation state is not available")
        return self._normalize_voice_state(raw)

    def _voice_state(self, enabled: bool, amount: int | None, current: dict | None = None) -> dict:
        if amount is None:
            amount = current.get("amount", 50) if current else 50
        return {"isEnabled": bool(enabled), "amount": self._validate_amount(amount)}

    def _normalize_voice_state(self, state: dict) -> dict:
        return {
            "isEnabled": bool(state.get("isEnabled", False)),
            "amount": self._validate_amount(state.get("amount", 0)),
        }

    def _validate_amount(self, value: Any) -> int:
        try:
            amount = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "amount must be an integer") from exc
        if amount < 0 or amount > 100:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, "amount must be between 0 and 100", {"amount": amount})
        return amount

    def _validate_positive_int(self, value: Any, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be an integer") from exc
        if number < 1:
            raise DavinciError(ErrorCode.INVALID_ARGUMENT, f"{field} must be >= 1")
        return number

    def _constant(self, name: str) -> Any:
        if not name:
            return None
        return getattr(self.adapter.resolve, name, name)

    def _find_clip(self, media_id: str) -> Any | None:
        return self._find_clip_in_folder(self.adapter.media_pool().GetRootFolder(), media_id)

    def _find_clip_in_folder(self, folder: Any, media_id: str) -> Any | None:
        for clip in self._safe_call(folder, "GetClipList") or []:
            if self._safe_call(clip, "GetMediaId") == media_id or self._safe_call(clip, "GetUniqueId") == media_id:
                return clip
        for child in self._safe_call(folder, "GetSubFolderList") or []:
            found = self._find_clip_in_folder(child, media_id)
            if found is not None:
                return found
        return None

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
        for child in self._safe_call(folder, "GetSubFolderList") or []:
            if self._safe_call(child, "GetName") == name:
                return child
        return None

    def _folder_summary(self, folder: Any, path: str) -> dict:
        return {
            "name": self._safe_call(folder, "GetName"),
            "path": path,
            "clip_count": len(self._safe_call(folder, "GetClipList") or []),
            "child_count": len(self._safe_call(folder, "GetSubFolderList") or []),
        }

    def _clip_identity(self, clip: Any) -> dict:
        return {
            "name": self._safe_call(clip, "GetName"),
            "media_id": self._safe_call(clip, "GetMediaId"),
            "unique_id": self._safe_call(clip, "GetUniqueId"),
        }

    def _timeline_summary(self, timeline: Any) -> dict:
        return {
            "name": self._safe_call(timeline, "GetName"),
            "frame_rate": self._safe_call(timeline, "GetSetting", "timelineFrameRate"),
            "start_frame": self._safe_call(timeline, "GetStartFrame"),
            "end_frame": self._safe_call(timeline, "GetEndFrame"),
            "start_timecode": self._safe_call(timeline, "GetStartTimecode"),
        }

    def _parse_json_mapping(self, raw: Any) -> Any:
        if not isinstance(raw, str):
            return raw
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def _validate_text(self, value: str, field: str) -> str:
        value = (value or "").strip()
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
