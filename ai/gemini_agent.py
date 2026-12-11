"""Google GenAI (Gemini 4 Hydrogen / Carbon / Neon) multi-turn video agent with Qt signals & rollback."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from ai.editor_tools import EditorTools, build_gemini_tools
from ai.prompts import AGENT_SYSTEM_PROMPT, HARDSUB_DETECTION_PROMPT, build_translation_prompt
from core.asr_engine import TranscriptSegment
from core.controller import ProjectController
from core.ffmpeg_engine import PROJECT_ROOT, extract_keyframes
from core.free_translator import translate_segments_free

MODEL_ALIASES: dict[str, str] = {
    "hydrogen": "gemini-4-hydrogen",
    "gemini-4-hydrogen": "gemini-4-hydrogen",
    "4-hydrogen": "gemini-4-hydrogen",
    "carbon": "gemini-4-carbon",
    "gemini-4-carbon": "gemini-4-carbon",
    "4-carbon": "gemini-4-carbon",
    "neon": "gemini-4-neon",
    "gemini-4-neon": "gemini-4-neon",
    "4-neon": "gemini-4-neon",
}

DEFAULT_FALLBACK_CHAIN = "gemini-4-carbon,gemini-4-neon,gemini-3.5-flash-lite,gemma-4-31b-it"


def normalize_model_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return "gemini-4-hydrogen"
    return MODEL_ALIASES.get(cleaned.lower(), cleaned)


def _extract_json_payload(text: str) -> Any:
    """Parse JSON even if wrapped in markdown code fences."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    return json.loads(cleaned)


class GeminiVideoAgent(QObject):
    """Orchestrates multimodal inspection & multi-turn Function Calling prioritizing Gemini 4 Hydrogen."""

    thinking_started = Signal(str)
    tool_call_started = Signal(str, dict)
    tool_call_finished = Signal(str, dict, float)
    assistant_message = Signal(str)
    agent_error = Signal(str)
    run_finished = Signal()

    MAX_TOOL_TURNS = 12
    HTTP_TIMEOUT_MS = 45_000
    COOLDOWN_SECONDS = 60.0

    def __init__(
        self,
        controller: ProjectController,
        tools: Optional[EditorTools] = None,
        client: Optional[Any] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._injected_client = client
        self._cancelled = False
        self._history: list[Any] = []
        self._dead_models: set[str] = set()
        self._cooldown_until: dict[str, float] = {}
        self.last_used_model: str = ""

        if tools is not None:
            self.tools = tools
        else:
            self.tools = EditorTools(
                controller=controller,
                translator_fn=self.translate_segments_with_gemini,
                hardsub_detector_fn=self.detect_hardsub_with_gemini,
            )
        if hasattr(self.tools, "cancel_check"):
            self.tools.cancel_check = lambda: self._cancelled

    @staticmethod
    def _safe_emit(sig: Any, *args: Any) -> None:
        """Emit a Qt signal safely, ignoring RuntimeError if QObject was deleted on shutdown."""
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    @property
    def model_name(self) -> str:
        return normalize_model_id(os.getenv("GEMINI_MODEL", "gemini-4-hydrogen"))

    @property
    def fallback_models(self) -> list[str]:
        raw = os.getenv("GEMINI_FALLBACK_MODELS", DEFAULT_FALLBACK_CHAIN)
        primary = self.model_name
        out: list[str] = []
        for item in raw.split(","):
            if not item.strip():
                continue
            m = normalize_model_id(item)
            if m and m != primary and m not in out and not m.startswith("gemini-2.5-"):
                out.append(m)
        return out

    def _get_client(self):
        if self._injected_client is not None:
            return self._injected_client
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "Thiếu GEMINI_API_KEY. Vui lòng nhập API Key trong nút Cài đặt (⚙) ở góc trên hoặc trong file `.env`."
            )
        from google import genai
        from google.genai import types

        return genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=self.HTTP_TIMEOUT_MS),
        )

    def cancel(self) -> None:
        self._cancelled = True

    def clear_history(self) -> None:
        self._history.clear()

    @staticmethod
    def _classify_api_error(exc: Exception) -> str:
        """
        Classify an API exception into:
        - 'not_found': 404 / deprecated / unavailable model ID -> skip model permanently
        - 'quota': 429 / quota exhausted -> cooldown model immediately & advance to next
        - 'transient': 503 / 504 / timeout / overload -> retry once, then cooldown & advance
        - 'fatal': invalid API key / bad schema -> raise immediately
        """
        msg = str(exc).lower()
        if "404" in msg or "not_found" in msg or "no longer available" in msg:
            return "not_found"
        if "429" in msg or "resource_exhausted" in msg or "exceeded your current quota" in msg:
            return "quota"
        transient_markers = (
            "503",
            "504",
            "unavailable",
            "deadline_exceeded",
            "high demand",
            "overloaded",
            "temporarily",
            "timed out",
            "timeout",
            "connection",
        )
        if any(m in msg for m in transient_markers):
            return "transient"
        return "fatal"

    def _ordered_candidate_models(self) -> list[str]:
        """
        Always return candidate models strictly from strongest to weakest:
        primary (strongest) -> fallback_models in descending strength order.
        Only permanently non-existent (404) models are skipped; quota-limited models
        are always re-tried first on each new request before stepping down.
        """
        all_candidates = [self.model_name, *self.fallback_models]
        ordered = [m for m in all_candidates if m not in self._dead_models]
        return ordered or [self.model_name]

    def _sleep_cancellable(self, seconds: float) -> None:
        slept = 0.0
        while slept < seconds and not self._cancelled:
            chunk = min(0.25, seconds - slept)
            time.sleep(chunk)
            slept += chunk

    def _generate_with_retry(
        self,
        client: Any,
        *,
        contents: Any,
        config: Any,
        step_label: str = "",
    ) -> Any:
        """
        Call models.generate_content ALWAYS starting from the strongest model down to weaker ones.
        On 429 quota limit -> immediately step down to the next model without retrying the exhausted one.
        On 404 not found -> mark dead and step down immediately.
        On 503/504 transient -> retry once then step down.
        """
        candidates = self._ordered_candidate_models()
        last_exc: Optional[Exception] = None
        prefix = f"{step_label}: " if step_label else ""
        prev_failed_model = ""
        prev_fail_reason = ""

        for idx, model_id in enumerate(candidates):
            if idx == 0:
                self._safe_emit(
                    self.thinking_started,
                    f"{prefix}Ưu tiên model mạnh nhất ({model_id})...",
                )
            else:
                reason_txt = prev_fail_reason or "bận/hết Quota"
                self._safe_emit(
                    self.thinking_started,
                    f"{prefix}{prev_failed_model} {reason_txt} → chuyển xuống {model_id}...",
                )

            max_attempts = 2
            for attempt in range(max_attempts):
                if self._cancelled:
                    raise RuntimeError("Đã hủy tác vụ theo yêu cầu.")
                try:
                    resp = client.models.generate_content(
                        model=model_id,
                        contents=contents,
                        config=config,
                    )
                    self.last_used_model = model_id
                    return resp
                except Exception as exc:
                    last_exc = exc
                    kind = self._classify_api_error(exc)
                    if kind == "not_found":
                        self._dead_models.add(model_id)
                        prev_failed_model = model_id
                        prev_fail_reason = "không khả dụng (404)"
                        break  # Immediately move to next model
                    if kind == "quota":
                        prev_failed_model = model_id
                        prev_fail_reason = "hết/giới hạn Quota (429)"
                        break  # Do not retry exhausted quota on the same model
                    if kind == "transient":
                        if attempt < max_attempts - 1:
                            self._sleep_cancellable(1.2)
                            continue
                        prev_failed_model = model_id
                        prev_fail_reason = "quá tải/timeout (503)"
                        break
                    raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Không thể gọi Gemini API.")

    def translate_segments_with_gemini(
        self,
        segments: list[TranscriptSegment],
        style: str = "natural_review",
        speaker_map: dict[str, dict[str, str]] | None = None,
    ) -> list[dict[str, str]]:
        """Translate & localize ASR transcript segments via Gemini (with brief RPM retry before free fallback)."""
        from google.genai import types

        def _call_once() -> list[dict[str, str]]:
            client = self._get_client()
            prompt = build_translation_prompt(
                segments,
                style=style,
                speaker_map=speaker_map,
                custom_style_prompt=getattr(self.controller.state, "custom_dub_style", ""),
            )
            resp = self._generate_with_retry(
                client,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.45),
                step_label="Dịch thuật",
            )
            raw_text = getattr(resp, "text", "") or "[]"
            parsed = _extract_json_payload(raw_text)
            if not isinstance(parsed, list):
                raise ValueError("Gemini trả về định dạng JSON dịch thuật không hợp lệ.")
            out_items: list[dict[str, str]] = []
            for item in parsed:
                if isinstance(item, dict) and "id" in item and "vi_text" in item:
                    entry: dict[str, str] = {"id": str(item["id"]), "vi_text": str(item["vi_text"])}
                    if "emotion" in item:
                        entry["emotion"] = str(item["emotion"])
                    if "role" in item:
                        entry["role"] = str(item["role"])
                    out_items.append(entry)
            return out_items

        try:
            return _call_once()
        except Exception as exc:
            kind = self._classify_api_error(exc)
            # On multi-segment video batches hitting temporary RPM 429, pause briefly and retry once
            # so long videos don't drop abruptly into literal Google Translate mid-scene.
            if kind == "quota" and len(segments) >= 2 and not self._cancelled:
                self._safe_emit(
                    self.thinking_started,
                    "Dịch thuật: Tạm chạm giới hạn tốc độ RPM, đợi 3.5s rồi thử lại từ model mạnh nhất...",
                )
                self._sleep_cancellable(3.5)
                try:
                    return _call_once()
                except Exception as retry_exc:
                    exc = retry_exc
                    kind = self._classify_api_error(exc)

            if kind in ("quota", "transient", "not_found") or "GEMINI_API_KEY" in str(exc):
                self._safe_emit(
                    self.thinking_started,
                    "API Gemini hết hạn mức — đang dùng bộ dịch miễn phí không tốn API Key...",
                )
                import inspect

                if "speaker_map" in inspect.signature(translate_segments_free).parameters:
                    return translate_segments_free(segments, style=style, speaker_map=speaker_map)
                return translate_segments_free(segments, style=style)
            raise

    def detect_hardsub_with_gemini(self, video_path: str) -> list[dict[str, float]]:
        """Extract keyframes and ask Gemini for normalized hardsub bounding boxes."""
        from google.genai import types

        client = self._get_client()
        kf_dir = PROJECT_ROOT / "workspace" / "cache" / self.controller.state.project_id / "keyframes"
        frames = extract_keyframes(video_path, kf_dir, fps=0.5, max_frames=4)
        parts: list[Any] = [types.Part.from_text(text=HARDSUB_DETECTION_PROMPT)]
        for frame_path in frames:
            parts.append(types.Part.from_bytes(data=frame_path.read_bytes(), mime_type="image/jpeg"))

        resp = self._generate_with_retry(
            client,
            contents=parts,
            config=types.GenerateContentConfig(temperature=0.1),
            step_label="Nhận diện hardsub",
        )
        raw_text = getattr(resp, "text", "") or "{}"
        parsed = _extract_json_payload(raw_text)
        boxes = parsed.get("boxes", []) if isinstance(parsed, dict) else []
        return [b for b in boxes if isinstance(b, dict)]

    def _build_state_context(self) -> str:
        st = self.controller.state
        summary = {
            "project_name": st.name,
            "resolution": f"{st.width}x{st.height}",
            "playhead_sec": round(st.playhead_sec, 2),
            "tts_engine": st.tts_engine,
            "tts_voice": st.tts_voice,
            "tts_male_voice": st.tts_male_voice,
            "tts_female_voice": st.tts_female_voice,
            "auto_speaker_dubbing": st.auto_speaker_dubbing,
            "dub_style": st.dub_style,
            "custom_dub_style": st.custom_dub_style,
            "speaker_voices": st.speaker_voices,
            "audio_mix": st.audio_mix.model_dump(),
            "blur_boxes_count": len(st.blur_boxes),
            "subtitles_count": len(st.subtitles),
            "tracks": [
                {
                    "id": tr.id,
                    "muted": tr.muted,
                    "locked": tr.locked,
                    "clips": [
                        {
                            "id": c.id,
                            "name": c.name,
                            "start_sec": round(c.start_sec, 2),
                            "end_sec": round(c.end_sec, 2),
                        }
                        for c in tr.clips
                    ],
                }
                for tr in st.tracks
            ],
        }
        return f"[CURRENT_PROJECT_STATE]\n{json.dumps(summary, ensure_ascii=False)}"

    def _run_free_local_router(self, user_text: str) -> str:
        """Zero-API-key fallback intent router when all Gemini API models are out of quota."""
        low = user_text.lower()
        actions_run: list[str] = []

        def _exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
            self._safe_emit(self.tool_call_started, name, args)
            t0 = time.monotonic()
            res = self.tools.execute_tool(name, args)
            self._safe_emit(self.tool_call_finished, name, res, time.monotonic() - t0)
            return res

        # 1. Cut first N seconds if requested
        cut_match = re.search(r"cắt\s*(?:bỏ\s*)?(\d+(?:[.,]\d+)?)\s*(?:giây|s)\s*đầu", low)
        if cut_match:
            sec = float(cut_match.group(1).replace(",", "."))
            v_track = self.controller.state.get_track("V1_Video")
            if v_track and v_track.clips:
                c0 = v_track.clips[0]
                if c0.duration_sec > sec + 0.2:
                    r_trim = _exec(
                        "cut_or_trim_clip",
                        {"track_id": "V1_Video", "clip_id": c0.id, "start_sec": sec, "end_sec": c0.end_sec},
                    )
                    if r_trim.get("ok"):
                        actions_run.append(f"đã cắt bỏ {sec:g} giây đầu")

        # 2. Translate & dub if requested
        if any(k in low for k in ("dịch", "lồng tiếng", "lòng tiếng", "dub", "thuyết minh")):
            style = self.controller.state.dub_style or "natural_review"
            if any(k in low for k in ("truyện tranh", "chuối sub", "bơ review", "manhua", "hệ thống", "xuyên không")):
                style = "manhua_review"
            elif any(k in low for k in ("hài", "funny", "douyin")):
                style = "funny_douyin"
            elif any(k in low for k in ("review phim", "tóm tắt phim")):
                style = "movie_recap"
            elif any(k in low for k in ("khoa học", "phân tích")):
                style = "science_analysis"
            elif any(k in low for k in ("so sánh", "đối chiếu")):
                style = "comparison_vs"
            elif any(k in low for k in ("lịch sử", "cổ đại")):
                style = "historical_epic"
            elif any(k in low for k in ("huyền thoại", "huyền sử", "tiên hiệp")):
                style = "mythology_legend"
            elif any(k in low for k in ("kinh dị", "tâm linh", "ma ", "bí ẩn")):
                style = "horror_mystery"
            elif any(k in low for k in ("drama", "hóng biến", "showbiz")):
                style = "drama_gossip"
            elif any(k in low for k in ("bán hàng", "chốt đơn", "livestream")):
                style = "sales_livestream"
            elif any(k in low for k in ("chữa lành", "podcast", "tâm sự")):
                style = "healing_podcast"
            elif any(k in low for k in ("thể thao", "gaming", "esports")):
                style = "sports_esports"
            elif any(k in low for k in ("kể chuyện", "story", "ngôn tình")):
                style = "storytelling"
            elif any(k in low for k in ("chuyên nghiệp", "tin tức", "pro")):
                style = "professional"

            r_dub = _exec(
                "translate_and_dub_to_vietnamese",
                {"style": style, "keep_bgm": True},
            )
            if r_dub.get("ok"):
                actions_run.append(
                    f"đã dịch & lồng tiếng miễn phí ({r_dub.get('segments_count', 0)} câu, giọng {r_dub.get('voice')})"
                )

        # 3. Mask hardsub if requested
        if any(k in low for k in ("che chữ", "hardsub", "làm mờ", "xóa chữ", "blur")):
            r_blur = _exec("detect_and_mask_hardsub", {"mode": "blur"})
            if r_blur.get("ok"):
                actions_run.append("đã thêm vùng làm mờ che hardsub")

        # 4. Export video if requested
        if any(k in low for k in ("xuất", "export", "lưu video")):
            r_exp = _exec("export_final_video", {})
            if r_exp.get("ok"):
                actions_run.append(f"đã xuất video tới `{r_exp.get('output_path')}`")

        if actions_run:
            summary = (
                "⚡ **Chế độ miễn phí (Không tốn API Key Gemini):**\n"
                + "\n".join(f"- {a}" for a in actions_run)
            )
            self._safe_emit(self.assistant_message, summary)
            return summary

        msg = (
            "API Gemini hiện đang hết hạn mức miễn phí (`429 Quota`). "
            "Ở chế độ không tốn API Key, bạn có thể ra lệnh trực tiếp như: "
            "*\"Dịch và lồng tiếng\"*, *\"Che hardsub\"*, *\"Cắt 2 giây đầu\"*, hoặc *\"Xuất video\"*."
        )
        self._safe_emit(self.assistant_message, msg)
        return msg

    def run_prompt(self, user_text: str, attach_keyframes: bool = True) -> str:
        """Execute a user prompt through multi-turn Gemini Function Calling (with free local router fallback)."""
        self._cancelled = False
        try:
            client = self._get_client()
        except Exception as exc:
            self._safe_emit(self.agent_error, str(exc))
            self._safe_emit(self.run_finished)
            return ""

        self._safe_emit(self.thinking_started, f"Đang kết nối {self.model_name}...")

        from google.genai import types

        user_parts: list[Any] = [
            types.Part.from_text(text=f"{self._build_state_context()}\n\nYêu cầu người dùng: {user_text}")
        ]
        asset = self.controller.state.primary_video_asset()
        if attach_keyframes and asset and Path(asset.path).exists():
            try:
                kf_dir = PROJECT_ROOT / "workspace" / "cache" / self.controller.state.project_id / "agent_kf"
                frames = extract_keyframes(asset.path, kf_dir, fps=0.5, max_frames=3)
                for fp in frames:
                    user_parts.append(types.Part.from_bytes(data=fp.read_bytes(), mime_type="image/jpeg"))
            except Exception:
                pass

        contents: list[Any] = [*self._history, types.Content(role="user", parts=user_parts)]
        gemini_tools = build_gemini_tools()
        final_text = ""

        try:
            for _turn in range(self.MAX_TOOL_TURNS):
                if self._cancelled:
                    self._safe_emit(self.assistant_message, "Đã hủy tác vụ theo yêu cầu.")
                    break

                response = self._generate_with_retry(
                    client,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=AGENT_SYSTEM_PROMPT,
                        tools=gemini_tools,
                        temperature=0.3,
                    ),
                    step_label="Agent",
                )

                fn_calls = getattr(response, "function_calls", None) or []
                cand = response.candidates[0] if getattr(response, "candidates", None) else None
                if cand and getattr(cand, "content", None):
                    contents.append(cand.content)

                if not fn_calls:
                    final_text = (getattr(response, "text", None) or "").strip()
                    if not final_text and cand and getattr(cand, "content", None):
                        texts = [getattr(p, "text", "") for p in cand.content.parts if getattr(p, "text", None)]
                        final_text = "\n".join(texts).strip()
                    if final_text:
                        self._safe_emit(self.assistant_message, final_text)
                    break

                pre_batch_snap = self.controller.snapshot()
                tool_response_parts: list[Any] = []
                batch_failed = False

                for fc in fn_calls:
                    if self._cancelled:
                        break
                    tname = fc.name
                    targs = dict(fc.args or {})
                    if tname == "translate_and_dub_to_vietnamese":
                        # Protect user's UI-selected engine & voice unless user explicitly named one in chat
                        low_prompt = user_text.lower()
                        explicit_engine = any(
                            k in low_prompt
                            for k in ("vieneu", "edge_tts", "edge-tts", "edge tts", "tiktok_tts", "tiktok tts", "chị google", "gtts")
                        )
                        explicit_voice = any(
                            k in low_prompt
                            for k in (
                                "giọng nữ",
                                "giọng nam",
                                "hoài my",
                                "hoaimy",
                                "nam minh",
                                "namminh",
                                "hải đăng",
                                "mai anh",
                                "ngọc huyền",
                                "thiện minh",
                                "minh đức",
                                "thùy dung",
                                "trúc ly",
                                "adam",
                                "kim thanh",
                                "quang sơn",
                                "ngọc trân",
                            )
                        )
                        if not explicit_engine:
                            targs.pop("engine", None)
                        if not explicit_voice:
                            targs.pop("voice", None)
                            targs.pop("male_voice", None)
                            targs.pop("female_voice", None)
                    self._safe_emit(self.tool_call_started, tname, targs)
                    t0 = time.monotonic()
                    result = self.tools.execute_tool(tname, targs)
                    elapsed = time.monotonic() - t0
                    self._safe_emit(self.tool_call_finished, tname, result, elapsed)

                    if not result.get("ok", False):
                        batch_failed = True

                    tool_response_parts.append(
                        types.Part.from_function_response(name=tname, response=result)
                    )

                if batch_failed and len(fn_calls) > 1:
                    self.controller.restore_snapshot(pre_batch_snap)

                contents.append(types.Content(role="user", parts=tool_response_parts))
            else:
                final_text = "Đã đạt giới hạn số vòng gọi tool (12 bước). Vui lòng kiểm tra timeline."
                self._safe_emit(self.assistant_message, final_text)

            self._history.append(types.Content(role="user", parts=[types.Part.from_text(text=user_text)]))
            if final_text:
                self._history.append(types.Content(role="model", parts=[types.Part.from_text(text=final_text)]))
            if len(self._history) > 16:
                self._history = self._history[-16:]

        except Exception as exc:
            kind = self._classify_api_error(exc)
            if kind in ("quota", "transient", "not_found"):
                self._safe_emit(
                    self.thinking_started,
                    "API Gemini hết hạn mức — tự động chuyển sang chế độ miễn phí không tốn API Key...",
                )
                final_text = self._run_free_local_router(user_text)
            else:
                self._safe_emit(self.agent_error, f"Lỗi Gemini Agent ({self.model_name}): {exc}")
        finally:
            self._safe_emit(self.run_finished)

        return final_text
