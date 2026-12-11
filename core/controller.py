"""Single Source of Truth controller managing ProjectState, Undo/Redo, and Qt Signals."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional
import uuid

from PySide6.QtCore import QObject, QRecursiveMutex, QMutexLocker, Signal

from core.state import (
    AudioMixConfig,
    BlurBox,
    Clip,
    MediaAsset,
    ProjectState,
    SubtitleSegment,
    SubtitleStyle,
    TrackType,
)


class ProjectController(QObject):
    """Thread-safe controller for all timeline, subtitle, audio, and AI mutations."""

    state_changed = Signal(object)
    playhead_changed = Signal(float)
    selection_changed = Signal(str, str)
    task_progress = Signal(str, int)
    error_occurred = Signal(str)

    MAX_HISTORY = 50
    MIN_CLIP_DURATION = 0.1

    def __init__(self, initial_state: Optional[ProjectState] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._mutex = QRecursiveMutex()
        self._state: ProjectState = initial_state or ProjectState()
        self._undo_stack: list[str] = []
        self._redo_stack: list[str] = []

    @property
    def state(self) -> ProjectState:
        with QMutexLocker(self._mutex):
            return self._state

    def snapshot(self) -> str:
        """Capture an atomic JSON snapshot for AI batch rollback."""
        with QMutexLocker(self._mutex):
            return self._state.model_dump_json()

    def restore_snapshot(self, json_str: str) -> ProjectState:
        """Restore a snapshot without pushing a new undo frame."""
        with QMutexLocker(self._mutex):
            self._state = ProjectState.model_validate_json(json_str)
            snapshot_copy = self._state.model_copy(deep=True)
        self.state_changed.emit(snapshot_copy)
        return snapshot_copy

    def _push_undo(self) -> None:
        self._undo_stack.append(self._state.model_dump_json())
        if len(self._undo_stack) > self.MAX_HISTORY:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def _mutate(self, fn: Callable[[ProjectState], None], push_undo: bool = True) -> ProjectState:
        with QMutexLocker(self._mutex):
            if push_undo:
                self._push_undo()
            fn(self._state)
            snapshot_copy = self._state.model_copy(deep=True)
        self.state_changed.emit(snapshot_copy)
        return snapshot_copy

    def can_undo(self) -> bool:
        with QMutexLocker(self._mutex):
            return bool(self._undo_stack)

    def can_redo(self) -> bool:
        with QMutexLocker(self._mutex):
            return bool(self._redo_stack)

    def undo(self) -> bool:
        with QMutexLocker(self._mutex):
            if not self._undo_stack:
                return False
            self._redo_stack.append(self._state.model_dump_json())
            self._state = ProjectState.model_validate_json(self._undo_stack.pop())
            snapshot_copy = self._state.model_copy(deep=True)
            ph = self._state.playhead_sec
        self.state_changed.emit(snapshot_copy)
        self.playhead_changed.emit(ph)
        return True

    def redo(self) -> bool:
        with QMutexLocker(self._mutex):
            if not self._redo_stack:
                return False
            self._undo_stack.append(self._state.model_dump_json())
            self._state = ProjectState.model_validate_json(self._redo_stack.pop())
            snapshot_copy = self._state.model_copy(deep=True)
            ph = self._state.playhead_sec
        self.state_changed.emit(snapshot_copy)
        self.playhead_changed.emit(ph)
        return True

    def load_state(self, new_state: ProjectState) -> None:
        with QMutexLocker(self._mutex):
            self._undo_stack.clear()
            self._redo_stack.clear()
            self._state = new_state
            snapshot_copy = self._state.model_copy(deep=True)
            ph = self._state.playhead_sec
        self.state_changed.emit(snapshot_copy)
        self.playhead_changed.emit(ph)

    def set_playhead(self, sec: float) -> None:
        clamped = max(0.0, float(sec))
        with QMutexLocker(self._mutex):
            if abs(self._state.playhead_sec - clamped) < 1e-4:
                return
            self._state.playhead_sec = clamped
            self.playhead_changed.emit(clamped)

    def select_clip(self, track_id: Optional[str], clip_id: Optional[str]) -> None:
        with QMutexLocker(self._mutex):
            self._state.selected_track_id = track_id
            self._state.selected_clip_id = clip_id
            self.selection_changed.emit(track_id or "", clip_id or "")

    def import_video(
        self,
        path: str,
        duration_sec: float,
        width: int,
        height: int,
        fps: float = 30.0,
        has_audio: bool = True,
        replace_v1: bool = True,
    ) -> MediaAsset:
        """Register a MediaAsset and place it on V1_Video."""
        asset = MediaAsset(
            path=str(Path(path).resolve()),
            filename=Path(path).name,
            duration_sec=max(0.1, float(duration_sec)),
            width=max(16, int(width)),
            height=max(16, int(height)),
            fps=max(1.0, float(fps)),
            has_audio=bool(has_audio),
        )

        def apply(st: ProjectState) -> None:
            st.assets[asset.id] = asset
            st.width = asset.width
            st.height = asset.height
            st.fps = asset.fps
            st.name = Path(path).stem
            v_track = st.get_track("V1_Video")
            if v_track is not None:
                start_at = 0.0 if replace_v1 else (
                    max((c.end_sec for c in v_track.clips), default=0.0)
                )
                if replace_v1:
                    v_track.clips.clear()
                    for tid in ("A1_BGM", "A2_Dub_VI", "T1_Subtitle"):
                        t = st.get_track(tid)
                        if t:
                            t.clips.clear()
                    st.subtitles.clear()
                    st.blur_boxes.clear()
                clip = Clip(
                    asset_id=asset.id,
                    name=asset.filename,
                    start_sec=start_at,
                    duration_sec=asset.duration_sec,
                    source_in_sec=0.0,
                    source_out_sec=asset.duration_sec,
                    volume=1.0 if asset.has_audio else 0.0,
                )
                v_track.clips.append(clip)
                st.selected_track_id = v_track.id
                st.selected_clip_id = clip.id
                st.playhead_sec = 0.0

        self._mutate(apply, push_undo=True)
        return asset

    def import_audio(
        self,
        path: str,
        duration_sec: float,
        track_id: str = "A1_BGM",
        start_sec: float = 0.0,
        replace_existing: bool = True,
    ) -> MediaAsset:
        """Import an external music/audio file (.mp3/.wav/...) onto A1_BGM or A2_Dub_VI."""
        asset = MediaAsset(
            path=str(Path(path).resolve()),
            filename=Path(path).name,
            duration_sec=max(0.1, float(duration_sec)),
            width=0,
            height=0,
            fps=30.0,
            has_audio=True,
        )

        def apply(st: ProjectState) -> None:
            st.assets[asset.id] = asset
            target_track = st.get_track(track_id)
            if target_track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if target_track.locked:
                raise ValueError(f"Track '{track_id}' is locked")
            if replace_existing:
                target_track.clips.clear()
            clip = Clip(
                asset_id=asset.id,
                name=asset.filename,
                start_sec=max(0.0, float(start_sec)),
                duration_sec=asset.duration_sec,
                source_in_sec=0.0,
                source_out_sec=asset.duration_sec,
                volume=1.0,
            )
            target_track.clips.append(clip)
            target_track.clips.sort(key=lambda c: c.start_sec)
            st.selected_track_id = target_track.id
            st.selected_clip_id = clip.id

        self._mutate(apply, push_undo=True)
        return asset

    def register_asset(self, asset: MediaAsset) -> MediaAsset:
        def apply(st: ProjectState) -> None:
            st.assets[asset.id] = asset

        self._mutate(apply, push_undo=False)
        return asset

    def add_clip(self, track_id: str, clip: Clip, clear_existing: bool = False) -> Clip:
        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if track.locked:
                raise ValueError(f"Track '{track_id}' is locked")
            if clear_existing:
                track.clips.clear()
            track.clips.append(clip)
            track.clips.sort(key=lambda c: c.start_sec)

        self._mutate(apply, push_undo=True)
        return clip

    def move_clip(self, track_id: str, clip_id: str, new_start_sec: float) -> Clip:
        new_start = max(0.0, float(new_start_sec))
        moved: list[Clip] = []

        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if track.locked:
                raise ValueError(f"Track '{track_id}' is locked")
            for clip in track.clips:
                if clip.id == clip_id:
                    clip.start_sec = new_start
                    moved.append(clip)
                    break
            if not moved:
                raise ValueError(f"Clip '{clip_id}' not found on '{track_id}'")
            track.clips.sort(key=lambda c: c.start_sec)

        self._mutate(apply, push_undo=True)
        return moved[0]

    def trim_clip(self, track_id: str, clip_id: str, new_start_sec: float, new_end_sec: float) -> Clip:
        """Trim/resize a clip by setting timeline start_sec and end_sec while updating source_in/out."""
        s = max(0.0, float(new_start_sec))
        e = float(new_end_sec)
        if e - s < self.MIN_CLIP_DURATION:
            raise ValueError(f"Clip duration must be >= {self.MIN_CLIP_DURATION}s")
        updated: list[Clip] = []

        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if track.locked:
                raise ValueError(f"Track '{track_id}' is locked")
            target = next((c for c in track.clips if c.id == clip_id), None)
            if target is None:
                raise ValueError(f"Clip '{clip_id}' not found on '{track_id}'")

            old_start = target.start_sec
            old_end = target.end_sec
            delta_left = s - old_start
            delta_right = e - old_end

            new_src_in = max(0.0, target.source_in_sec + delta_left * target.speed)
            new_src_out = target.source_out_sec + delta_right * target.speed

            asset = st.assets.get(target.asset_id)
            if asset and asset.duration_sec > 0 and track.track_type != TrackType.SUBTITLE:
                new_src_out = min(asset.duration_sec, new_src_out)

            new_dur = e - s
            if new_src_out <= new_src_in:
                new_src_out = new_src_in + max(self.MIN_CLIP_DURATION, new_dur * target.speed)

            target.start_sec = s
            target.duration_sec = new_dur
            target.source_in_sec = new_src_in
            target.source_out_sec = new_src_out

            # Keep SubtitleSegment synchronized if editing T1_Subtitle clip
            if track.track_type == TrackType.SUBTITLE:
                seg_id = target.metadata.get("segment_id") or target.asset_id
                seg = next((x for x in st.subtitles if x.id == seg_id), None)
                if seg:
                    seg.start_sec = s
                    seg.end_sec = e

            track.clips.sort(key=lambda c: c.start_sec)
            updated.append(target)

        self._mutate(apply, push_undo=True)
        return updated[0]

    def split_clip(self, track_id: str, timestamp_sec: float, clip_id: Optional[str] = None) -> tuple[Clip, Clip]:
        """Split a clip covering timestamp_sec into two consecutive clips."""
        ts = float(timestamp_sec)
        result: list[tuple[Clip, Clip]] = []

        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if track.locked:
                raise ValueError(f"Track '{track_id}' is locked")

            target = None
            for c in track.clips:
                if clip_id and c.id != clip_id:
                    continue
                if c.start_sec + 0.05 < ts < c.end_sec - 0.05:
                    target = c
                    break
            if target is None:
                raise ValueError(f"No splittable clip at {ts:.2f}s on track '{track_id}'")

            left_dur = ts - target.start_sec
            right_dur = target.end_sec - ts
            split_src = target.source_in_sec + left_dur * target.speed

            left_clip = Clip(
                id=target.id,
                asset_id=target.asset_id,
                name=target.name,
                start_sec=target.start_sec,
                duration_sec=left_dur,
                source_in_sec=target.source_in_sec,
                source_out_sec=split_src,
                volume=target.volume,
                speed=target.speed,
                metadata=dict(target.metadata),
            )
            right_clip = Clip(
                id=f"clip_{uuid.uuid4().hex[:8]}",
                asset_id=target.asset_id,
                name=target.name,
                start_sec=ts,
                duration_sec=right_dur,
                source_in_sec=split_src,
                source_out_sec=target.source_out_sec,
                volume=target.volume,
                speed=target.speed,
                metadata=dict(target.metadata),
            )

            idx = track.clips.index(target)
            track.clips[idx : idx + 1] = [left_clip, right_clip]
            st.selected_track_id = track.id
            st.selected_clip_id = right_clip.id
            result.append((left_clip, right_clip))

        self._mutate(apply, push_undo=True)
        return result[0]

    def delete_clip(self, track_id: str, clip_id: str) -> None:
        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            if track.locked:
                raise ValueError(f"Track '{track_id}' is locked")
            before = len(track.clips)
            removed = next((c for c in track.clips if c.id == clip_id), None)
            track.clips = [c for c in track.clips if c.id != clip_id]
            if len(track.clips) == before:
                raise ValueError(f"Clip '{clip_id}' not found on '{track_id}'")
            if track.track_type == TrackType.SUBTITLE and removed:
                seg_id = removed.metadata.get("segment_id") or removed.asset_id
                st.subtitles = [s for s in st.subtitles if s.id != seg_id]
            if st.selected_clip_id == clip_id:
                st.selected_clip_id = None

        self._mutate(apply, push_undo=True)

    def set_track_muted(self, track_id: str, muted: bool) -> None:
        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            track.muted = bool(muted)

        self._mutate(apply, push_undo=True)

    def set_track_locked(self, track_id: str, locked: bool) -> None:
        def apply(st: ProjectState) -> None:
            track = st.get_track(track_id)
            if track is None:
                raise ValueError(f"Track '{track_id}' not found")
            track.locked = bool(locked)

        self._mutate(apply, push_undo=True)

    def replace_subtitles(self, segments: list[SubtitleSegment]) -> None:
        """Replace SubtitleSegments and regenerate synchronized T1_Subtitle clips."""

        def apply(st: ProjectState) -> None:
            st.subtitles = list(segments)
            t_sub = st.get_track("T1_Subtitle")
            if t_sub is not None:
                t_sub.clips = [
                    Clip(
                        id=f"subclip_{seg.id}",
                        asset_id=seg.id,
                        name=seg.vi_text[:28] or seg.source_text[:28] or seg.id,
                        start_sec=seg.start_sec,
                        duration_sec=seg.duration_sec,
                        source_in_sec=0.0,
                        source_out_sec=seg.duration_sec,
                        metadata={"segment_id": seg.id, "vi_text": seg.vi_text},
                    )
                    for seg in segments
                ]

        self._mutate(apply, push_undo=True)

    def update_subtitle(
        self,
        segment_id: str,
        new_text: Optional[str] = None,
        font_size: Optional[int] = None,
        color: Optional[str] = None,
        position: Optional[str] = None,
        font_name: Optional[str] = None,
        bg_style: Optional[str] = None,
        animation: Optional[str] = None,
    ) -> list[str]:
        """Update one subtitle segment (or 'all' for style-only updates)."""
        updated_ids: list[str] = []

        def apply(st: ProjectState) -> None:
            targets = st.subtitles if segment_id == "all" else [s for s in st.subtitles if s.id == segment_id]
            if not targets:
                raise ValueError(f"Subtitle segment '{segment_id}' not found")
            t_sub = st.get_track("T1_Subtitle")
            for seg in targets:
                if new_text is not None and segment_id != "all":
                    seg.vi_text = new_text
                style_data = seg.style.model_dump()
                if font_size is not None:
                    style_data["font_size"] = int(font_size)
                if color is not None:
                    style_data["primary_color"] = color
                if position is not None:
                    style_data["position"] = position
                if font_name is not None:
                    style_data["font_name"] = font_name
                if bg_style is not None:
                    style_data["bg_style"] = bg_style
                if animation is not None:
                    style_data["animation"] = animation
                seg.style = SubtitleStyle.model_validate(style_data)
                if t_sub:
                    for clip in t_sub.clips:
                        if clip.metadata.get("segment_id") == seg.id or clip.asset_id == seg.id:
                            clip.name = seg.vi_text[:28]
                            clip.metadata["vi_text"] = seg.vi_text
                updated_ids.append(seg.id)

        self._mutate(apply, push_undo=True)
        return updated_ids

    def set_blur_boxes(self, boxes: list[BlurBox]) -> None:
        def apply(st: ProjectState) -> None:
            st.blur_boxes = list(boxes)

        self._mutate(apply, push_undo=True)

    def add_blur_box(self, box: BlurBox) -> None:
        def apply(st: ProjectState) -> None:
            st.blur_boxes.append(box)

        self._mutate(apply, push_undo=True)

    def clear_blur_boxes(self) -> None:
        def apply(st: ProjectState) -> None:
            st.blur_boxes.clear()

        self._mutate(apply, push_undo=True)

    def update_audio_mix(
        self,
        bgm_volume: Optional[float] = None,
        dub_volume: Optional[float] = None,
        auto_ducking: Optional[bool] = None,
    ) -> AudioMixConfig:
        updated: list[AudioMixConfig] = []

        def apply(st: ProjectState) -> None:
            data = st.audio_mix.model_dump()
            if bgm_volume is not None:
                data["bgm_volume"] = float(bgm_volume)
            if dub_volume is not None:
                data["dub_volume"] = float(dub_volume)
            if auto_ducking is not None:
                data["auto_ducking"] = bool(auto_ducking)
            st.audio_mix = AudioMixConfig.model_validate(data)
            updated.append(st.audio_mix)

        self._mutate(apply, push_undo=True)
        return updated[0]

    def set_tts_preferences(
        self,
        engine: str,
        voice: str,
        male_voice: Optional[str] = None,
        female_voice: Optional[str] = None,
    ) -> None:
        def apply(st: ProjectState) -> None:
            st.tts_engine = engine  # type: ignore[assignment]
            if voice:
                st.tts_voice = voice
            if male_voice:
                st.tts_male_voice = male_voice
            if female_voice:
                st.tts_female_voice = female_voice

        self._mutate(apply, push_undo=False)

    def set_dubbing_options(
        self,
        auto_speaker_dubbing: Optional[bool] = None,
        dub_style: Optional[str] = None,
        custom_dub_style: Optional[str] = None,
    ) -> None:
        def apply(st: ProjectState) -> None:
            if auto_speaker_dubbing is not None:
                st.auto_speaker_dubbing = bool(auto_speaker_dubbing)
            if dub_style is not None:
                st.dub_style = dub_style
            if custom_dub_style is not None:
                st.custom_dub_style = custom_dub_style

        self._mutate(apply, push_undo=False)

    def apply_dubbing_result(
        self,
        *,
        bgm_asset: Optional[MediaAsset],
        bgm_clip: Optional[Clip],
        dub_assets: list[MediaAsset],
        dub_clips: list[Clip],
        subtitles: list[SubtitleSegment],
        engine: str,
        voice: str,
        speaker_voices: Optional[dict[str, dict[str, Any]]] = None,
        dub_style: Optional[str] = None,
    ) -> ProjectState:
        """Atomically commit BGM, all Vietnamese dub clips, and subtitles in ONE state_changed emit."""

        def apply(st: ProjectState) -> None:
            if bgm_asset is not None:
                st.assets[bgm_asset.id] = bgm_asset
                t_bgm = st.get_track("A1_BGM")
                if t_bgm is not None and not t_bgm.locked:
                    t_bgm.clips = [bgm_clip] if bgm_clip is not None else []

            for da in dub_assets:
                st.assets[da.id] = da

            t_dub = st.get_track("A2_Dub_VI")
            if t_dub is not None and not t_dub.locked:
                t_dub.clips = sorted(dub_clips, key=lambda c: c.start_sec)

            st.subtitles = list(subtitles)
            t_sub = st.get_track("T1_Subtitle")
            if t_sub is not None and not t_sub.locked:
                t_sub.clips = [
                    Clip(
                        id=f"subclip_{seg.id}",
                        asset_id=seg.id,
                        name=seg.vi_text[:28] or seg.source_text[:28] or seg.id,
                        start_sec=seg.start_sec,
                        duration_sec=seg.duration_sec,
                        source_in_sec=0.0,
                        source_out_sec=seg.duration_sec,
                        metadata={
                            "segment_id": seg.id,
                            "vi_text": seg.vi_text,
                            "speaker_id": seg.speaker_id,
                            "speaker_gender": seg.speaker_gender,
                            "voice_id": seg.voice_id,
                        },
                    )
                    for seg in subtitles
                ]

            st.tts_engine = engine  # type: ignore[assignment]
            st.tts_voice = voice
            if speaker_voices is not None:
                st.speaker_voices = dict(speaker_voices)
            if dub_style is not None:
                st.dub_style = dub_style

        return self._mutate(apply, push_undo=True)

    def begin_dubbing_session(
        self,
        *,
        bgm_asset: Optional[MediaAsset],
        bgm_clip: Optional[Clip],
        engine: str,
        voice: str,
        dub_style: Optional[str] = None,
    ) -> ProjectState:
        """Start a progressive dubbing run with a single undo snapshot and immediate BGM placement."""

        def apply(st: ProjectState) -> None:
            if bgm_asset is not None:
                st.assets[bgm_asset.id] = bgm_asset
                t_bgm = st.get_track("A1_BGM")
                if t_bgm is not None and not t_bgm.locked:
                    t_bgm.clips = [bgm_clip] if bgm_clip is not None else []

            t_dub = st.get_track("A2_Dub_VI")
            if t_dub is not None and not t_dub.locked:
                t_dub.clips = []
            t_sub = st.get_track("T1_Subtitle")
            if t_sub is not None and not t_sub.locked:
                t_sub.clips = []
            st.subtitles = []
            st.speaker_voices = {}
            st.tts_engine = engine  # type: ignore[assignment]
            st.tts_voice = voice
            if dub_style is not None:
                st.dub_style = dub_style

        return self._mutate(apply, push_undo=True)

    def append_dubbing_batch(
        self,
        *,
        dub_assets: list[MediaAsset],
        dub_clips: list[Clip],
        subtitles: list[SubtitleSegment],
        speaker_voices: Optional[dict[str, dict[str, Any]]] = None,
    ) -> ProjectState:
        """Progressively append one completed batch of dubbed audio & subtitles to the live UI."""

        def apply(st: ProjectState) -> None:
            for da in dub_assets:
                st.assets[da.id] = da

            t_dub = st.get_track("A2_Dub_VI")
            if t_dub is not None and not t_dub.locked:
                existing_ids = {c.id for c in t_dub.clips}
                merged = list(t_dub.clips) + [c for c in dub_clips if c.id not in existing_ids]
                t_dub.clips = sorted(merged, key=lambda c: c.start_sec)

            existing_sub_ids = {s.id for s in st.subtitles}
            new_subs = [s for s in subtitles if s.id not in existing_sub_ids]
            st.subtitles = sorted(list(st.subtitles) + new_subs, key=lambda s: s.start_sec)

            t_sub = st.get_track("T1_Subtitle")
            if t_sub is not None and not t_sub.locked:
                t_sub.clips = [
                    Clip(
                        id=f"subclip_{seg.id}",
                        asset_id=seg.id,
                        name=seg.vi_text[:28] or seg.source_text[:28] or seg.id,
                        start_sec=seg.start_sec,
                        duration_sec=seg.duration_sec,
                        source_in_sec=0.0,
                        source_out_sec=seg.duration_sec,
                        metadata={
                            "segment_id": seg.id,
                            "vi_text": seg.vi_text,
                            "speaker_id": seg.speaker_id,
                            "speaker_gender": seg.speaker_gender,
                            "voice_id": seg.voice_id,
                        },
                    )
                    for seg in st.subtitles
                ]

            if speaker_voices is not None:
                st.speaker_voices = dict(speaker_voices)

        return self._mutate(apply, push_undo=False)
