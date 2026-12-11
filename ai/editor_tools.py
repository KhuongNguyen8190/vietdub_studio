"""Pydantic-validated Function Calling tools operating strictly through ProjectController."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from ai.prompts import DUB_STYLE_IDS
from core.asr_engine import TranscriptSegment
from core.controller import ProjectController
from core.dubbing_pipeline import DubbingPipeline, TranslatorFn
from core.ffmpeg_engine import PROJECT_ROOT, export_project
from core.state import BlurBox
from core.vsr_hook import is_vsr_available, remove_hardsub_with_vsr


# --- Strict Pydantic Tool Parameter Models ---

class InspectVideoArgs(BaseModel):
    source_lang: str = "auto"


class TranslateDubArgs(BaseModel):
    style: Optional[str] = None
    voice: Optional[str] = None
    male_voice: Optional[str] = None
    female_voice: Optional[str] = None
    engine: Optional[Literal["tiktok_tts", "edge_tts", "gtts", "vieneu_tts"]] = None
    keep_bgm: bool = True
    auto_speaker_dubbing: Optional[bool] = None


class CutOrTrimArgs(BaseModel):
    track_id: str
    clip_id: str
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)


class SplitClipArgs(BaseModel):
    track_id: str
    timestamp_sec: float = Field(ge=0.0)


class UpdateSubtitleArgs(BaseModel):
    segment_id: str
    new_text: Optional[str] = None
    font_size: Optional[int] = Field(default=None, ge=16, le=160)
    color: Optional[str] = None
    position: Optional[Literal["bottom", "middle", "top"]] = None
    font_name: Optional[str] = None
    bg_style: Optional[
        Literal["black_translucent", "black_solid", "white_translucent", "white_solid", "none"]
    ] = None
    animation: Optional[Literal["none", "typewriter", "fade", "pop"]] = None


class CustomBoxInput(BaseModel):
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(ge=0.02, le=1.0)
    height: float = Field(ge=0.02, le=1.0)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: Optional[float] = Field(default=None, ge=0.0)


class MaskHardsubArgs(BaseModel):
    mode: Literal["blur", "delogo", "vsr"] = "blur"
    custom_box: Optional[CustomBoxInput] = None


class AdjustAudioMixArgs(BaseModel):
    bgm_volume: float = Field(default=0.35, ge=0.0, le=2.0)
    dub_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    auto_ducking: bool = True


class ExportVideoArgs(BaseModel):
    output_path: Optional[str] = None
    resolution: str = "1080x1920"
    fps: int = Field(default=30, ge=15, le=60)


HardsubDetectorFn = Callable[[str], list[dict[str, float]]]
ExportPathPickerFn = Callable[[str], Optional[str]]


class EditorTools:
    """Implements all 8 Gemini Function Calling contracts on top of ProjectController."""

    def __init__(
        self,
        controller: ProjectController,
        pipeline: Optional[DubbingPipeline] = None,
        translator_fn: Optional[TranslatorFn] = None,
        hardsub_detector_fn: Optional[HardsubDetectorFn] = None,
        export_path_picker: Optional[ExportPathPickerFn] = None,
        mock_dub_mode: bool = False,
        mock_segments: Optional[list[TranscriptSegment]] = None,
    ) -> None:
        self.controller = controller
        self.pipeline = pipeline or DubbingPipeline(controller)
        self.translator_fn = translator_fn
        self.hardsub_detector_fn = hardsub_detector_fn
        self.export_path_picker = export_path_picker
        self.mock_dub_mode = mock_dub_mode
        self.mock_segments = mock_segments
        self.cancel_check: Optional[Callable[[], bool]] = None
        self._cached_transcript: list[TranscriptSegment] = []
        self._cached_transcript_path: str = ""
        self._cached_lang: str = "auto"

    def _emit_progress(self, msg: str, pct: int) -> None:
        try:
            self.controller.task_progress.emit(msg, pct)
        except RuntimeError:
            pass

    def inspect_video_and_extract_script(self, source_lang: str = "auto") -> dict[str, Any]:
        args = InspectVideoArgs(source_lang=source_lang)
        asset = self.controller.state.primary_video_asset()
        if not asset:
            return {"ok": False, "error": "Chưa có video nào được import vào V1_Video."}
        if (
            self.mock_segments is None
            and self._cached_transcript
            and self._cached_transcript_path == asset.path
        ):
            lang, segs = self._cached_lang, self._cached_transcript
        else:
            self._emit_progress("Đang nhận diện giọng nói gốc (ASR)...", 20)
            lang, segs = self.pipeline.inspect_source(
                source_lang=args.source_lang,
                mock_segments=self.mock_segments,
                progress_cb=self._emit_progress,
                cancel_check=self.cancel_check,
            )
            self._cached_transcript = segs
            self._cached_transcript_path = asset.path
            self._cached_lang = lang
            self._emit_progress("Đã trích xuất lời thoại.", 100)
        return {
            "ok": True,
            "language": lang,
            "duration_sec": asset.duration_sec,
            "width": asset.width,
            "height": asset.height,
            "segments": [
                {
                    "id": s.id,
                    "start_sec": round(s.start_sec, 3),
                    "end_sec": round(s.end_sec, 3),
                    "text": s.text,
                }
                for s in segs
            ],
        }

    def translate_and_dub_to_vietnamese(
        self,
        style: Optional[str] = None,
        voice: Optional[str] = None,
        male_voice: Optional[str] = None,
        female_voice: Optional[str] = None,
        engine: Optional[str] = None,
        keep_bgm: bool = True,
        auto_speaker_dubbing: Optional[bool] = None,
    ) -> dict[str, Any]:
        args = TranslateDubArgs(
            style=style,
            voice=voice,
            male_voice=male_voice,
            female_voice=female_voice,
            engine=engine,
            keep_bgm=keep_bgm,
            auto_speaker_dubbing=auto_speaker_dubbing,
        )
        asset = self.controller.state.primary_video_asset()
        if not asset:
            return {"ok": False, "error": "Chưa có video nào được import vào V1_Video."}
        eff_style = args.style or self.controller.state.dub_style or "natural_review"
        eff_engine = args.engine or self.controller.state.tts_engine or "edge_tts"
        eff_voice = args.voice or self.controller.state.tts_voice or (
            "Hải Đăng" if eff_engine == "vieneu_tts" else "vi-VN-HoaiMyNeural"
        )
        eff_male_voice = args.male_voice or self.controller.state.tts_male_voice
        eff_female_voice = args.female_voice or self.controller.state.tts_female_voice
        eff_auto_spk = (
            self.controller.state.auto_speaker_dubbing
            if args.auto_speaker_dubbing is None
            else args.auto_speaker_dubbing
        )
        reuse_segs = (
            self.mock_segments
            if self.mock_segments is not None
            else (self._cached_transcript if self._cached_transcript_path == asset.path and self._cached_transcript else None)
        )
        res = self.pipeline.run(
            style=eff_style,
            voice=eff_voice,
            male_voice=eff_male_voice,
            female_voice=eff_female_voice,
            engine=eff_engine,
            keep_bgm=args.keep_bgm,
            auto_speaker_dubbing=eff_auto_spk,
            translator_fn=self.translator_fn,
            mock_segments=reuse_segs,
            mock_audio=self.mock_dub_mode,
            progress_cb=self._emit_progress,
            cancel_check=self.cancel_check,
        )
        if reuse_segs is None and self.controller.state.subtitles:
            self._cached_transcript = [
                TranscriptSegment(
                    id=s.id,
                    start_sec=s.start_sec,
                    end_sec=s.end_sec,
                    text=s.source_text,
                    language=str(res.get("detected_language", "auto")),
                )
                for s in self.controller.state.subtitles
            ]
            self._cached_transcript_path = asset.path
            self._cached_lang = str(res.get("detected_language", "auto"))
        return res

    def cut_or_trim_clip(
        self,
        track_id: str,
        clip_id: str,
        start_sec: float,
        end_sec: float,
    ) -> dict[str, Any]:
        args = CutOrTrimArgs(track_id=track_id, clip_id=clip_id, start_sec=start_sec, end_sec=end_sec)
        clip = self.controller.trim_clip(args.track_id, args.clip_id, args.start_sec, args.end_sec)
        return {
            "ok": True,
            "track_id": args.track_id,
            "clip_id": clip.id,
            "new_start_sec": round(clip.start_sec, 3),
            "new_duration_sec": round(clip.duration_sec, 3),
        }

    def split_clip_at(self, track_id: str, timestamp_sec: float) -> dict[str, Any]:
        args = SplitClipArgs(track_id=track_id, timestamp_sec=timestamp_sec)
        left, right = self.controller.split_clip(args.track_id, args.timestamp_sec)
        return {
            "ok": True,
            "track_id": args.track_id,
            "left_clip_id": left.id,
            "right_clip_id": right.id,
            "split_at_sec": round(args.timestamp_sec, 3),
        }

    def update_subtitle_text_or_style(
        self,
        segment_id: str,
        new_text: Optional[str] = None,
        font_size: Optional[int] = None,
        color: Optional[str] = None,
        position: Optional[str] = None,
        font_name: Optional[str] = None,
        bg_style: Optional[str] = None,
        animation: Optional[str] = None,
    ) -> dict[str, Any]:
        args = UpdateSubtitleArgs(
            segment_id=segment_id,
            new_text=new_text,
            font_size=font_size,
            color=color,
            position=position,
            font_name=font_name,
            bg_style=bg_style,
            animation=animation,
        )
        updated = self.controller.update_subtitle(
            segment_id=args.segment_id,
            new_text=args.new_text,
            font_size=args.font_size,
            color=args.color,
            position=args.position,
            font_name=args.font_name,
            bg_style=args.bg_style,
            animation=args.animation,
        )
        return {"ok": True, "updated_ids": updated}

    def detect_and_mask_hardsub(
        self,
        mode: str = "blur",
        custom_box: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        args = MaskHardsubArgs(mode=mode, custom_box=custom_box)
        asset = self.controller.state.primary_video_asset()
        if not asset:
            return {"ok": False, "error": "Chưa có video nào được import để xử lý hardsub."}

        if args.mode == "vsr" and is_vsr_available():
            clean_out = PROJECT_ROOT / "workspace" / "cache" / self.controller.state.project_id / "vsr_clean.mp4"
            remove_hardsub_with_vsr(asset.path, clean_out)
            self.controller.import_video(
                str(clean_out),
                duration_sec=asset.duration_sec,
                width=asset.width,
                height=asset.height,
                fps=asset.fps,
                has_audio=asset.has_audio,
                replace_v1=False,
            )
            return {"ok": True, "mode": "vsr", "boxes_count": 0, "boxes": [], "clean_video": str(clean_out)}

        eff_mode: Literal["blur", "delogo"] = "delogo" if args.mode == "delogo" else "blur"
        boxes: list[BlurBox] = []
        if args.custom_box is not None:
            boxes.append(
                BlurBox(
                    x=args.custom_box.x,
                    y=args.custom_box.y,
                    width=args.custom_box.width,
                    height=args.custom_box.height,
                    start_sec=args.custom_box.start_sec,
                    end_sec=args.custom_box.end_sec,
                    mode=eff_mode,
                )
            )
        elif self.hardsub_detector_fn is not None:
            raw_boxes = self.hardsub_detector_fn(asset.path)
            for rb in raw_boxes:
                boxes.append(
                    BlurBox(
                        x=max(0.0, min(0.95, float(rb.get("x", 0.05)))),
                        y=max(0.0, min(0.95, float(rb.get("y", 0.78)))),
                        width=max(0.05, min(1.0, float(rb.get("width", 0.90)))),
                        height=max(0.04, min(0.5, float(rb.get("height", 0.14)))),
                        mode=eff_mode,
                    )
                )

        if not boxes:
            # Safe bottom-band default for Douyin/TikTok hardsub region
            boxes.append(BlurBox(x=0.05, y=0.78, width=0.90, height=0.14, mode=eff_mode))

        self.controller.set_blur_boxes(boxes)
        return {
            "ok": True,
            "mode": eff_mode,
            "boxes_count": len(boxes),
            "boxes": [b.model_dump() for b in boxes],
        }

    def adjust_audio_mix(
        self,
        bgm_volume: float = 0.35,
        dub_volume: float = 1.0,
        auto_ducking: bool = True,
    ) -> dict[str, Any]:
        args = AdjustAudioMixArgs(bgm_volume=bgm_volume, dub_volume=dub_volume, auto_ducking=auto_ducking)
        mix = self.controller.update_audio_mix(
            bgm_volume=args.bgm_volume,
            dub_volume=args.dub_volume,
            auto_ducking=args.auto_ducking,
        )
        return {"ok": True, "audio_mix": mix.model_dump()}

    def export_final_video(
        self,
        output_path: Optional[str] = None,
        resolution: str = "1080x1920",
        fps: int = 30,
    ) -> dict[str, Any]:
        args = ExportVideoArgs(output_path=output_path, resolution=resolution, fps=fps)
        default_filename = f"{self.controller.state.name or 'vietdub'}_vietdub.mp4"
        raw_out = (args.output_path or "").strip()

        # In GUI mode, let the user choose where to save unless they explicitly provided an external absolute path
        needs_picker = (
            self.export_path_picker is not None
            and (
                not raw_out
                or not Path(raw_out).is_absolute()
                or "workspace" in raw_out.lower()
            )
        )
        if needs_picker:
            suggested = Path(raw_out).name if raw_out else default_filename
            chosen = self.export_path_picker(suggested)
            if not chosen:
                return {"ok": False, "error": "Người dùng đã hủy chọn đường dẫn lưu video."}
            candidate = Path(chosen)
        elif raw_out:
            candidate = Path(raw_out)
            if not candidate.is_absolute():
                candidate = PROJECT_ROOT / "workspace" / "exports" / candidate.name
        else:
            candidate = PROJECT_ROOT / "workspace" / "exports" / default_filename

        info = export_project(
            self.controller.state,
            candidate,
            resolution=args.resolution,
            fps=args.fps,
            progress_cb=self._emit_progress,
        )
        return {
            "ok": True,
            "output_path": str(candidate.resolve()),
            "duration_sec": info.get("duration_sec", 0.0),
            "file_size_bytes": info.get("file_size_bytes", 0),
        }

    def execute_tool(self, name: str, raw_args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool call by name with strict validation & structured error returns."""
        dispatch = {
            "inspect_video_and_extract_script": self.inspect_video_and_extract_script,
            "translate_and_dub_to_vietnamese": self.translate_and_dub_to_vietnamese,
            "cut_or_trim_clip": self.cut_or_trim_clip,
            "split_clip_at": self.split_clip_at,
            "update_subtitle_text_or_style": self.update_subtitle_text_or_style,
            "detect_and_mask_hardsub": self.detect_and_mask_hardsub,
            "adjust_audio_mix": self.adjust_audio_mix,
            "export_final_video": self.export_final_video,
        }
        fn = dispatch.get(name)
        if fn is None:
            return {"ok": False, "error": f"Tool '{name}' không tồn tại."}
        try:
            return fn(**(raw_args or {}))
        except ValidationError as exc:
            return {"ok": False, "error": f"Tham số tool '{name}' không hợp lệ: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


def build_gemini_tools() -> list[Any]:
    """Build Gemini google-genai FunctionDeclaration schemas for all 8 EditorTools."""
    from google.genai import types

    decls = [
        types.FunctionDeclaration(
            name="inspect_video_and_extract_script",
            description="Khảo sát video hiện tại trên timeline V1_Video và nhận diện giọng nói gốc (ASR) kèm timestamp.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "source_lang": {
                        "type": "string",
                        "description": "Ngôn ngữ gốc: 'auto', 'zh', 'en', hoặc 'vi'.",
                    }
                },
            },
        ),
        types.FunctionDeclaration(
            name="translate_and_dub_to_vietnamese",
            description=(
                "Tách nhạc nền (BGM), dịch thuật bản địa hóa sang Tiếng Việt, tổng hợp giọng đọc và đồng bộ lên A1_BGM, A2_Dub_VI, T1_Subtitle. "
                "LUÔN BỎ TRỐNG voice/engine/style/auto_speaker_dubbing để dùng ĐÚNG model giọng, giọng Nam/Nữ và phong cách người dùng đang chọn trên giao diện, "
                "TRỪ KHI người dùng ghi đích danh giọng/engine khác trong câu lệnh."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "style": {
                        "type": "string",
                        "enum": list(DUB_STYLE_IDS),
                        "description": "Chỉ truyền nếu người dùng yêu cầu phong cách khác với giao diện.",
                    },
                    "voice": {
                        "type": "string",
                        "description": "BỎ TRỐNG để giữ đúng giọng người dùng đang chọn trên giao diện. Chỉ điền khi người dùng nêu đích danh giọng mới.",
                    },
                    "engine": {
                        "type": "string",
                        "enum": ["tiktok_tts", "edge_tts", "gtts", "vieneu_tts"],
                        "description": "BỎ TRỐNG để giữ đúng TTS Engine người dùng đang chọn trên giao diện.",
                    },
                    "keep_bgm": {"type": "boolean"},
                },
            },
        ),
        types.FunctionDeclaration(
            name="cut_or_trim_clip",
            description="Cắt/chỉnh thời gian bắt đầu và kết thúc (giây) của một clip trên track.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "track_id": {"type": "string", "description": "VD: 'V1_Video', 'A1_BGM', 'A2_Dub_VI', 'T1_Subtitle'"},
                    "clip_id": {"type": "string"},
                    "start_sec": {"type": "number"},
                    "end_sec": {"type": "number"},
                },
                "required": ["track_id", "clip_id", "start_sec", "end_sec"],
            },
        ),
        types.FunctionDeclaration(
            name="split_clip_at",
            description="Tách đôi clip tại mốc thời gian timestamp_sec trên một track.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "track_id": {"type": "string"},
                    "timestamp_sec": {"type": "number"},
                },
                "required": ["track_id", "timestamp_sec"],
            },
        ),
        types.FunctionDeclaration(
            name="update_subtitle_text_or_style",
            description="Chỉnh sửa nội dung phụ đề Tiếng Việt hoặc font_size, font_name, color (#RRGGBB), bg_style ('black_translucent'|'black_solid'|'white_translucent'|'white_solid'|'none'), animation ('none'|'typewriter'|'fade'|'pop'), position ('bottom'|'middle'|'top'). Truyền segment_id='all' để chỉnh style cho toàn bộ phụ đề.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "segment_id": {"type": "string"},
                    "new_text": {"type": "string"},
                    "font_size": {"type": "integer"},
                    "font_name": {"type": "string"},
                    "color": {"type": "string"},
                    "bg_style": {
                        "type": "string",
                        "enum": ["black_translucent", "black_solid", "white_translucent", "white_solid", "none"],
                    },
                    "animation": {
                        "type": "string",
                        "enum": ["none", "typewriter", "fade", "pop"],
                    },
                    "position": {"type": "string", "enum": ["bottom", "middle", "top"]},
                },
                "required": ["segment_id"],
            },
        ),
        types.FunctionDeclaration(
            name="detect_and_mask_hardsub",
            description="Phát hiện vùng chữ hardsub dính trên video và tạo vùng làm mờ (blur/delogo) hoặc chạy VSR plugin.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["blur", "delogo", "vsr"]},
                    "custom_box": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                            "width": {"type": "number"},
                            "height": {"type": "number"},
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                        },
                    },
                },
            },
        ),
        types.FunctionDeclaration(
            name="adjust_audio_mix",
            description="Điều chỉnh âm lượng nhạc nền (bgm_volume), giọng lồng tiếng (dub_volume) và bật/tắt tự động giảm BGM khi có thoại (auto_ducking).",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "bgm_volume": {"type": "number"},
                    "dub_volume": {"type": "number"},
                    "auto_ducking": {"type": "boolean"},
                },
            },
        ),
        types.FunctionDeclaration(
            name="export_final_video",
            description="Render xuất video .mp4 hoàn chỉnh bao gồm cắt ghép, blur hardsub, mix âm thanh ducking và burn phụ đề Tiếng Việt. Nếu không truyền output_path, hộp thoại Windows sẽ mở để người dùng tự chọn nơi lưu.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "output_path": {"type": "string", "description": "Đường dẫn lưu tùy chọn; bỏ trống để người dùng chọn thư mục lưu."},
                    "resolution": {"type": "string", "description": "VD: '1080x1920' hoặc '720x1280'"},
                    "fps": {"type": "integer"},
                },
            },
        ),
    ]
    return [types.Tool(function_declarations=decls)]
