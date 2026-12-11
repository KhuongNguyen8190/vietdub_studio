"""Authoritative OTIO-compatible Pydantic v2 project state models for VietDub Studio."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, Field, model_validator


class TrackType(str, Enum):
    """Track categories matching the 4-lane CapCut timeline layout."""

    VIDEO = "VIDEO"
    AUDIO_BGM = "AUDIO_BGM"
    AUDIO_DUB = "AUDIO_DUB"
    SUBTITLE = "SUBTITLE"


DEFAULT_TRACK_DEFS: tuple[tuple[str, str, TrackType], ...] = (
    ("V1_Video", "V1 Video", TrackType.VIDEO),
    ("A1_BGM", "A1 BGM", TrackType.AUDIO_BGM),
    ("A2_Dub_VI", "A2 Dub VI", TrackType.AUDIO_DUB),
    ("T1_Subtitle", "T1 Subtitle", TrackType.SUBTITLE),
)


class MediaAsset(BaseModel):
    """Represents an imported video or generated audio asset on disk."""

    id: str = Field(default_factory=lambda: f"asset_{uuid.uuid4().hex[:8]}")
    path: str
    filename: str = ""
    duration_sec: float = Field(default=0.0, ge=0.0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    fps: float = Field(default=30.0, gt=0.0)
    has_audio: bool = True

    @model_validator(mode="after")
    def _populate_filename(self) -> "MediaAsset":
        if not self.filename and self.path:
            self.filename = Path(self.path).name
        return self


class Clip(BaseModel):
    """A timeline clip placed on a Track, compatible with OTIO Clip schema."""

    id: str = Field(default_factory=lambda: f"clip_{uuid.uuid4().hex[:8]}")
    asset_id: str
    name: str = ""
    start_sec: float = Field(default=0.0, ge=0.0)
    duration_sec: float = Field(gt=0.0)
    source_in_sec: float = Field(default=0.0, ge=0.0)
    source_out_sec: float = Field(gt=0.0)
    volume: float = Field(default=1.0, ge=0.0, le=3.0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def end_sec(self) -> float:
        return self.start_sec + self.duration_sec

    @model_validator(mode="after")
    def _validate_bounds(self) -> "Clip":
        if self.source_out_sec <= self.source_in_sec:
            self.source_out_sec = self.source_in_sec + max(0.05, self.duration_sec * self.speed)
        return self


class SubtitleStyle(BaseModel):
    """Visual styling for a Vietnamese CapCut-style ASS subtitle segment."""

    font_name: str = "Arial"
    font_size: int = Field(default=56, ge=16, le=160)
    primary_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_width: float = Field(default=4.0, ge=0.0, le=16.0)
    bg_style: Literal[
        "black_translucent",
        "black_solid",
        "white_translucent",
        "white_solid",
        "none",
    ] = "black_translucent"
    animation: Literal["none", "typewriter", "fade", "pop"] = "none"
    position: Literal["bottom", "middle", "top"] = "bottom"
    margin_v: int = Field(default=260, ge=10, le=900)
    bold: bool = True


class SubtitleSegment(BaseModel):
    """A single localized Vietnamese subtitle & dubbing segment."""

    id: str = Field(default_factory=lambda: f"seg_{uuid.uuid4().hex[:6]}")
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)
    source_text: str = ""
    vi_text: str
    tts_audio_path: Optional[str] = None
    speaker_id: str = ""
    speaker_gender: Literal["male", "female", "unknown"] = "unknown"
    voice_id: str = ""
    emotion: str = "neutral"
    style: SubtitleStyle = Field(default_factory=SubtitleStyle)

    @property
    def duration_sec(self) -> float:
        return max(0.05, self.end_sec - self.start_sec)

    @model_validator(mode="after")
    def _validate_timing(self) -> "SubtitleSegment":
        if self.end_sec <= self.start_sec:
            self.end_sec = self.start_sec + 0.5
        return self


class BlurBox(BaseModel):
    """Normalized [0..1] bounding box masking burned-in hardsubs."""

    id: str = Field(default_factory=lambda: f"blur_{uuid.uuid4().hex[:6]}")
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(ge=0.02, le=1.0)
    height: float = Field(ge=0.02, le=1.0)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: Optional[float] = Field(default=None, ge=0.0)
    mode: Literal["blur", "delogo"] = "blur"
    strength: int = Field(default=18, ge=2, le=60)


class AudioMixConfig(BaseModel):
    """Master audio mix parameters for BGM and Vietnamese voiceover."""

    bgm_volume: float = Field(default=0.35, ge=0.0, le=2.0)
    dub_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    auto_ducking: bool = True
    duck_threshold: float = Field(default=0.03, ge=0.005, le=0.5)
    duck_ratio: float = Field(default=6.0, ge=1.5, le=20.0)


class Track(BaseModel):
    """Single timeline lane containing non-overlapping or layered clips."""

    id: str
    name: str
    track_type: TrackType
    muted: bool = False
    locked: bool = False
    clips: list[Clip] = Field(default_factory=list)


def default_tracks() -> list[Track]:
    """Return the canonical 4-track CapCut timeline structure."""
    return [
        Track(id=tid, name=tname, track_type=ttype)
        for tid, tname, ttype in DEFAULT_TRACK_DEFS
    ]


class ProjectState(BaseModel):
    """Root serializable project state (Single Source of Truth)."""

    project_id: str = Field(default_factory=lambda: f"proj_{uuid.uuid4().hex[:8]}")
    name: str = "Untitled VietDub"
    fps: float = Field(default=30.0, gt=0.0)
    width: int = Field(default=1080, ge=16)
    height: int = Field(default=1920, ge=16)
    playhead_sec: float = Field(default=0.0, ge=0.0)
    selected_clip_id: Optional[str] = None
    selected_track_id: Optional[str] = None
    assets: dict[str, MediaAsset] = Field(default_factory=dict)
    tracks: list[Track] = Field(default_factory=default_tracks)
    subtitles: list[SubtitleSegment] = Field(default_factory=list)
    blur_boxes: list[BlurBox] = Field(default_factory=list)
    audio_mix: AudioMixConfig = Field(default_factory=AudioMixConfig)
    tts_engine: Literal["tiktok_tts", "edge_tts", "gtts", "vieneu_tts"] = "edge_tts"
    tts_voice: str = "vi-VN-NamMinhNeural"
    tts_male_voice: str = "vi-VN-NamMinhNeural"
    tts_female_voice: str = "vi-VN-HoaiMyNeural"
    auto_speaker_dubbing: bool = True
    dub_style: str = "natural_review"
    custom_dub_style: str = ""
    speaker_voices: dict[str, dict[str, Any]] = Field(default_factory=dict)
    source_language: str = "auto"

    def get_track(self, track_id: str) -> Optional[Track]:
        for track in self.tracks:
            if track.id == track_id:
                return track
        return None

    def total_duration_sec(self) -> float:
        max_end = 0.0
        for track in self.tracks:
            for clip in track.clips:
                max_end = max(max_end, clip.end_sec)
        for seg in self.subtitles:
            max_end = max(max_end, seg.end_sec)
        return max_end

    def primary_video_asset(self) -> Optional[MediaAsset]:
        v_track = self.get_track("V1_Video")
        if v_track and v_track.clips:
            asset = self.assets.get(v_track.clips[0].asset_id)
            if asset:
                return asset
        for asset in self.assets.values():
            if asset.width > 0 and asset.height > 0:
                return asset
        return None

    def save_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return target

    @classmethod
    def load_json(cls, path: str | Path) -> "ProjectState":
        raw = Path(path).read_text(encoding="utf-8")
        return cls.model_validate_json(raw)

    def to_otio_dict(self) -> dict[str, Any]:
        """Export timeline into an OpenTimelineIO-compatible JSON structure."""
        otio_tracks: list[dict[str, Any]] = []
        for track in self.tracks:
            kind = "Video" if track.track_type in (TrackType.VIDEO, TrackType.SUBTITLE) else "Audio"
            children: list[dict[str, Any]] = []
            cursor = 0.0
            for clip in sorted(track.clips, key=lambda c: c.start_sec):
                gap_dur = clip.start_sec - cursor
                if gap_dur > 1e-3:
                    children.append(
                        {
                            "OTIO_SCHEMA": "Gap.1",
                            "name": "",
                            "source_range": {
                                "OTIO_SCHEMA": "TimeRange.1",
                                "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0.0, "rate": self.fps},
                                "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": round(gap_dur * self.fps, 4), "rate": self.fps},
                            },
                        }
                    )
                asset = self.assets.get(clip.asset_id)
                media_ref = {
                    "OTIO_SCHEMA": "ExternalReference.1",
                    "target_url": asset.path if asset else "",
                    "metadata": {"asset_id": clip.asset_id},
                }
                children.append(
                    {
                        "OTIO_SCHEMA": "Clip.2",
                        "name": clip.name or clip.id,
                        "media_reference": media_ref,
                        "source_range": {
                            "OTIO_SCHEMA": "TimeRange.1",
                            "start_time": {
                                "OTIO_SCHEMA": "RationalTime.1",
                                "value": round(clip.source_in_sec * self.fps, 4),
                                "rate": self.fps,
                            },
                            "duration": {
                                "OTIO_SCHEMA": "RationalTime.1",
                                "value": round(clip.duration_sec * self.fps, 4),
                                "rate": self.fps,
                            },
                        },
                        "metadata": {
                            "vietdub": {
                                "clip_id": clip.id,
                                "asset_id": clip.asset_id,
                                "start_sec": clip.start_sec,
                                "duration_sec": clip.duration_sec,
                                "source_in_sec": clip.source_in_sec,
                                "source_out_sec": clip.source_out_sec,
                                "volume": clip.volume,
                                "speed": clip.speed,
                                "clip_metadata": clip.metadata,
                            }
                        },
                    }
                )
                cursor = max(cursor, clip.end_sec)

            otio_tracks.append(
                {
                    "OTIO_SCHEMA": "Track.1",
                    "name": track.name,
                    "kind": kind,
                    "children": children,
                    "metadata": {
                        "vietdub": {
                            "track_id": track.id,
                            "track_type": track.track_type.value,
                            "muted": track.muted,
                            "locked": track.locked,
                        }
                    },
                }
            )

        return {
            "OTIO_SCHEMA": "Timeline.1",
            "name": self.name,
            "tracks": {
                "OTIO_SCHEMA": "Stack.1",
                "name": "tracks",
                "children": otio_tracks,
            },
            "metadata": {
                "vietdub": {
                    "project_id": self.project_id,
                    "fps": self.fps,
                    "width": self.width,
                    "height": self.height,
                    "assets": {k: v.model_dump() for k, v in self.assets.items()},
                    "subtitles": [s.model_dump() for s in self.subtitles],
                    "blur_boxes": [b.model_dump() for b in self.blur_boxes],
                    "audio_mix": self.audio_mix.model_dump(),
                    "tts_engine": self.tts_engine,
                    "tts_voice": self.tts_voice,
                    "tts_male_voice": self.tts_male_voice,
                    "tts_female_voice": self.tts_female_voice,
                    "auto_speaker_dubbing": self.auto_speaker_dubbing,
                    "dub_style": self.dub_style,
                    "custom_dub_style": self.custom_dub_style,
                    "speaker_voices": self.speaker_voices,
                }
            },
        }

    @classmethod
    def from_otio_dict(cls, otio_data: dict[str, Any]) -> "ProjectState":
        """Reconstruct ProjectState from an OpenTimelineIO-compatible dict."""
        meta = otio_data.get("metadata", {}).get("vietdub", {})
        fps = float(meta.get("fps", 30.0))
        assets = {k: MediaAsset.model_validate(v) for k, v in meta.get("assets", {}).items()}
        tracks: list[Track] = []
        for raw_track in otio_data.get("tracks", {}).get("children", []):
            tmeta = raw_track.get("metadata", {}).get("vietdub", {})
            tid = tmeta.get("track_id") or raw_track.get("name", "V1_Video")
            ttype_str = tmeta.get("track_type") or (
                TrackType.VIDEO.value if raw_track.get("kind") == "Video" else TrackType.AUDIO_BGM.value
            )
            clips: list[Clip] = []
            cursor_sec = 0.0
            for child in raw_track.get("children", []):
                schema = child.get("OTIO_SCHEMA", "")
                sr = child.get("source_range", {})
                dur_rt = sr.get("duration", {})
                dur_rate = float(dur_rt.get("rate", fps) or fps)
                dur_sec = float(dur_rt.get("value", 0.0)) / dur_rate
                if schema.startswith("Gap"):
                    cursor_sec += dur_sec
                    continue
                if schema.startswith("Clip"):
                    cmeta = child.get("metadata", {}).get("vietdub", {})
                    start_rt = sr.get("start_time", {})
                    start_rate = float(start_rt.get("rate", fps) or fps)
                    src_in = float(start_rt.get("value", 0.0)) / start_rate
                    start_sec = float(cmeta.get("start_sec", cursor_sec))
                    duration_sec = float(cmeta.get("duration_sec", max(0.05, dur_sec)))
                    source_in = float(cmeta.get("source_in_sec", src_in))
                    source_out = float(cmeta.get("source_out_sec", source_in + duration_sec))
                    asset_id = cmeta.get("asset_id") or child.get("media_reference", {}).get("metadata", {}).get("asset_id", "")
                    clips.append(
                        Clip(
                            id=cmeta.get("clip_id", f"clip_{uuid.uuid4().hex[:8]}"),
                            asset_id=asset_id,
                            name=child.get("name", ""),
                            start_sec=start_sec,
                            duration_sec=duration_sec,
                            source_in_sec=source_in,
                            source_out_sec=source_out,
                            volume=float(cmeta.get("volume", 1.0)),
                            speed=float(cmeta.get("speed", 1.0)),
                            metadata=dict(cmeta.get("clip_metadata", {})),
                        )
                    )
                    cursor_sec = max(cursor_sec, start_sec + duration_sec)
            tracks.append(
                Track(
                    id=tid,
                    name=raw_track.get("name", tid),
                    track_type=TrackType(ttype_str),
                    muted=bool(tmeta.get("muted", False)),
                    locked=bool(tmeta.get("locked", False)),
                    clips=clips,
                )
            )
        return cls(
            project_id=meta.get("project_id", f"proj_{uuid.uuid4().hex[:8]}"),
            name=otio_data.get("name", "Untitled VietDub"),
            fps=fps,
            width=int(meta.get("width", 1080)),
            height=int(meta.get("height", 1920)),
            assets=assets,
            tracks=tracks or default_tracks(),
            subtitles=[SubtitleSegment.model_validate(s) for s in meta.get("subtitles", [])],
            blur_boxes=[BlurBox.model_validate(b) for b in meta.get("blur_boxes", [])],
            audio_mix=AudioMixConfig.model_validate(meta.get("audio_mix", {})),
            tts_engine=meta.get("tts_engine", "edge_tts"),
            tts_voice=meta.get("tts_voice", "vi-VN-NamMinhNeural"),
            tts_male_voice=meta.get("tts_male_voice", "vi-VN-NamMinhNeural"),
            tts_female_voice=meta.get("tts_female_voice", "vi-VN-HoaiMyNeural"),
            auto_speaker_dubbing=bool(meta.get("auto_speaker_dubbing", True)),
            dub_style=meta.get("dub_style", "natural_review"),
            custom_dub_style=meta.get("custom_dub_style", ""),
            speaker_voices=dict(meta.get("speaker_voices", {})),
        )
