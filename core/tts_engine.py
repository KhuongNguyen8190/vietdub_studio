"""Dual-engine Vietnamese TTS adapter: Edge-TTS (default) & VieNeu-TTS (local/cloning)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import random
import re
import sys
import threading
import time
from typing import Optional
import uuid
import wave

from core.ffmpeg_engine import PROJECT_ROOT, run_ffmpeg

TTS_ENGINES: list[tuple[str, str]] = [
    ("tiktok_tts", "TikTok TTS (Trend VN · 5 giọng)"),
    ("edge_tts", "Edge-TTS (Online Nhanh · 4 giọng)"),
    ("gtts", "Chị Google TTS (Trend Meme · 2 giọng)"),
    ("vieneu_tts", "VieNeu-TTS v3 Turbo (Local · 11 giọng thật)"),
]

TIKTOK_VI_VOICES: list[tuple[str, str]] = [
    ("BV074_streaming", "Cô gái hoạt ngôn — Nữ · Trend TikTok VN"),
    ("BV421_vivn_streaming", "Review Phim / Manhua — Nữ · Trend TikTok VN"),
    ("BV562_streaming", "Chí Mai — Nữ · Ngọt ngào TikTok VN"),
    ("BV075_streaming", "Thanh niên tự tin — Nam · Trend TikTok VN"),
    ("BV560_streaming", "Anh Dũng — Nam · Kể chuyện TikTok VN"),
]

GTTS_VI_VOICES: list[tuple[str, str]] = [
    ("gtts-vi-female", "Chị Google — Nữ · Trend TikTok Huyền Thoại"),
    ("gtts-vi-funny", "Chị Google (Hài tua nhanh) — Nữ · Lầy lội TikTok"),
]

EDGE_VI_VOICES: list[tuple[str, str]] = [
    ("vi-VN-HoaiMyNeural", "Hoài My — Nữ · Miền Bắc (Tự nhiên)"),
    ("vi-VN-NamMinhNeural", "Nam Minh — Nam · Miền Bắc (Tự nhiên)"),
    ("vi-VN-HoaiMyNeural#funny", "Hoài My (Hài hước) — Nữ · Nhí nhảnh, cười/thở dài"),
    ("vi-VN-NamMinhNeural#funny", "Nam Minh (Hài hước) — Nam · Lầy lội, biểu cảm"),
]

VIENEU_VOICE_CATALOG: list[tuple[str, str]] = [
    ("Hải Đăng", "Hải Đăng — Nam · Miền Bắc (Tự nhiên, mặc định)"),
    ("Adam bựa", "Adam bựa — Nam · Miền Nam (Hài hước, bắt trend)"),
    ("Thiện Minh", "Thiện Minh — Nam · Miền Bắc (Trầm ấm, kể chuyện)"),
    ("Minh Đức", "Minh Đức — Nam · Miền Bắc (Rõ ràng, tin tức)"),
    ("Quang Sơn", "Quang Sơn — Nam · Miền Trung (Mộc mạc, trầm)"),
    ("Mai Anh", "Mai Anh — Nữ · Miền Bắc (Trẻ trung, review)"),
    ("Ngọc Huyền", "Ngọc Huyền — Nữ · Miền Bắc (Ngọt ngào, truyền cảm)"),
    ("Thùy Dung", "Thùy Dung — Nữ · Miền Nam (Ấm áp, kể chuyện)"),
    ("Trúc Ly", "Trúc Ly — Nữ · Miền Bắc (Tươi tắn, Douyin)"),
    ("Kim Thanh", "Kim Thanh — Nữ · Miền Nam (Duyên dáng, đọc truyện)"),
    ("Ngọc Trân", "Ngọc Trân — Nữ · Miền Trung (Dịu dàng, truyền cảm)"),
]

VIENEU_PRESET_VOICES: list[str] = [v[0] for v in VIENEU_VOICE_CATALOG]


def get_voice_catalog(engine: str) -> list[tuple[str, str]]:
    """Return list of (voice_id, human_description) pairs for the given TTS engine."""
    if engine == "tiktok_tts":
        return list(TIKTOK_VI_VOICES)
    if engine == "gtts":
        return list(GTTS_VI_VOICES)
    if engine == "vieneu_tts":
        return list(VIENEU_VOICE_CATALOG)
    return list(EDGE_VI_VOICES)


def get_voice_catalog_by_gender(engine: str, gender: str) -> list[tuple[str, str]]:
    """Return gender-filtered (voice_id, human_description) list for Male ('male') or Female ('female')."""
    catalog = get_voice_catalog(engine)
    target = "nữ" if gender == "female" else "nam"
    filtered = [(vid, lbl) for vid, lbl in catalog if f"— {target}" in lbl.lower()]
    return filtered or catalog


def default_voice_for_gender(engine: str, gender: str) -> str:
    """Return the default voice ID for the given engine and gender."""
    items = get_voice_catalog_by_gender(engine, gender)
    return items[0][0] if items else ("vi-VN-HoaiMyNeural" if gender == "female" else "vi-VN-NamMinhNeural")

_EDGE_MIN_GAP_SEC = 0.25
_MARKDOWN_CHARS_RE = re.compile(r"[*_`#~]+")
_SSML_UNSAFE_RE = re.compile(r"[<>&]+")
_EMOJI_OR_SYMBOL_RE = re.compile(
    r"[\U00010000-\U0010FFFF"
    r"\u2600-\u27BF"
    r"\uFE00-\uFE0F"
    r"\u200D]+"
)
_HAS_SPEECH_CHAR_RE = re.compile(r"[0-9A-Za-z\u00C0-\u1EF9]")


class TTSEngineError(RuntimeError):
    """Raised when TTS synthesis fails."""


def sanitize_tts_text(text: str) -> str:
    """Clean markdown, SSML-unsafe symbols, and emojis while preserving Vietnamese diacritics."""
    cleaned = _MARKDOWN_CHARS_RE.sub(" ", text)
    cleaned = _SSML_UNSAFE_RE.sub(" ", cleaned)
    cleaned = _EMOJI_OR_SYMBOL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_HUMANIZE_VOCAL_AF = (
    "highpass=f=75,"
    "equalizer=f=185:t=q:w=1.2:g=2.2,"
    "equalizer=f=6500:t=q:w=1.5:g=-2.0,"
    "acompressor=threshold=-20dB:ratio=2.2:attack=15:release=180"
)


def resolve_edge_voice_name(voice: str) -> str:
    """Strip optional style tag (e.g. '#funny') and return a valid Edge-TTS voice ID."""
    base = voice.split("#", 1)[0].strip()
    return base if base.startswith("vi-VN-") else "vi-VN-NamMinhNeural"


def is_humorous_voice(voice: str) -> bool:
    """Return True if the selected voice preset is a humorous/comedic voice."""
    low = (voice or "").lower()
    return "#funny" in low or "bựa" in low or "hài" in low


DEMO_SAMPLE_TEXTS: tuple[str, ...] = (
    "Xin chào mọi người nha, hôm nay mình thử nghe giọng lồng tiếng tự nhiên này xem có hợp với video không nhé!",
    "Nói thiệt là giọng đọc này nghe ấm áp, rõ chữ và có nhịp nghỉ thoải mái như người Việt đang trò chuyện vậy đó.",
    "Trời ơi, không ngờ câu chuyện lại có cú bẻ lái bất ngờ đến thế! Mọi người cùng xem tiếp chuyện gì xảy ra nha.",
    "Chào bạn nhé! Nghe thử đoạn mẫu này xem chất giọng và ngữ điệu đã đủ truyền cảm cho video của bạn chưa nào.",
    "Kể chuyện kiểu này vừa mượt mà vừa có cảm xúc, đảm bảo người xem nghe một lần là cuốn từ đầu tới cuối luôn.",
    "Đoạn này mình đọc chậm rãi, nhấn nhá rõ ràng từng câu để bạn dễ chọn đúng giọng ưng ý nhất cho nhân vật nhé.",
)

DEMO_FUNNY_SAMPLE_TEXTS: tuple[str, ...] = (
    "Ha ha, chào mọi người nha! Trời đất ơi, nghe giọng lầy lội này xong đảm bảo xem video cười xỉu luôn á!",
    "Haizz... tưởng gì khó chứ cái này dễ ợt! Hì hì, thử dùng giọng hài hước này lồng tiếng Douyin xem có dính không nè!",
    "Ủa alo? Giọng này nghe vừa duyên vừa bựa phết đấy, ha ha, chốt đơn luôn khỏi cần suy nghĩ nhiều nha!",
    "Haizz... nói thiệt chứ coi tới đoạn này mà không cười mới lạ đó, ha ha, nghe thử xem có hợp gu bạn không nè!",
)


def pick_random_demo_text(voice: str = "", last_text: str = "") -> str:
    """Pick a random natural Vietnamese sample sentence matching normal or humorous voice."""
    pool = list(DEMO_FUNNY_SAMPLE_TEXTS if is_humorous_voice(voice) else DEMO_SAMPLE_TEXTS)
    candidates = [t for t in pool if t != last_text] or pool
    return random.choice(candidates)


def _wav_duration_sec(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            return float(wf.getnframes()) / float(sr) if sr > 0 else 2.5
    except Exception:
        return 2.5


def get_prebuilt_demo_clip(
    voice: str,
    last_text: str = "",
    demos_dir: Optional[str | Path] = None,
) -> Optional[tuple[Path, str, float]]:
    """
    Look up an instant pre-generated demo WAV clip from assets/voice_demos/manifest.json.
    Returns (wav_path, text, duration_sec) or None if not available.
    """
    base_dir = Path(demos_dir) if demos_dir else (PROJECT_ROOT / "assets" / "voice_demos")
    manifest_path = base_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    entries = data.get(voice) or []
    valid = [
        e for e in entries
        if isinstance(e, dict) and e.get("file") and (base_dir / str(e["file"])).exists()
    ]
    if not valid:
        return None
    candidates = [e for e in valid if e.get("text") != last_text] or valid
    chosen = random.choice(candidates)
    wav_path = base_dir / str(chosen["file"])
    dur = float(chosen.get("duration_sec") or 0.0) or _wav_duration_sec(wav_path)
    return wav_path, str(chosen.get("text", "")), dur


def _map_voice_to_vieneu(voice: str) -> str:
    if voice in VIENEU_PRESET_VOICES:
        return voice
    low = voice.lower()
    if "hoaimy" in low or "female" in low or "nu" in low:
        return "Mai Anh"
    return "Hải Đăng"


def _write_silence_wav(out_wav: Path, duration_sec: float = 0.4) -> Path:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t",
            f"{max(0.2, duration_sec):.3f}",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-acodec",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    return out_wav


class TTSEngine:
    """Synthesizes Vietnamese speech via Edge-TTS or local VieNeu-TTS."""

    def __init__(self) -> None:
        self._vieneu = None
        self._last_edge_call_ts: float = 0.0
        self._edge_lock = threading.Lock()

    def list_voices(self, engine: str = "edge_tts") -> list[str]:
        return [v[0] for v in get_voice_catalog(engine)]

    def synthesize_demo(
        self,
        voice: str = "vi-VN-HoaiMyNeural",
        engine: str = "edge_tts",
        text: Optional[str] = None,
        last_text: str = "",
        cache_dir: Optional[str | Path] = None,
    ) -> tuple[Path, str, float]:
        """Synthesize a short random Vietnamese demo clip for previewing a voice model."""
        from core.free_translator import infer_emotion_from_text
        from core.speaker_analyzer import compute_segment_prosody

        sample_text = (text or "").strip() or pick_random_demo_text(voice=voice, last_text=last_text)
        out_dir = Path(cache_dir) if cache_dir else (PROJECT_ROOT / "workspace" / "cache" / "voice_demos")
        out_dir.mkdir(parents=True, exist_ok=True)

        # Keep demo cache tidy (prune oldest files beyond 12)
        try:
            existing = sorted(out_dir.glob("demo_*.wav"), key=lambda p: p.stat().st_mtime)
            for old in existing[:-12]:
                old.unlink(missing_ok=True)
        except Exception:
            pass

        out_wav = out_dir / f"demo_{uuid.uuid4().hex[:8]}.wav"
        emo = infer_emotion_from_text(sample_text)
        prosody = compute_segment_prosody(
            vi_text=sample_text,
            emotion=emo,
            slot_duration_sec=max(2.5, len(sample_text.split()) / 4.0),
            humorous_mode=is_humorous_voice(voice),
        )
        self.synthesize(
            sample_text,
            out_wav,
            voice=voice,
            engine=engine,
            rate=prosody.rate,
            pitch=prosody.pitch,
            volume=prosody.volume,
        )
        return out_wav, sample_text, _wav_duration_sec(out_wav)

    def synthesize(
        self,
        text: str,
        output_wav: str | Path,
        voice: str = "vi-VN-NamMinhNeural",
        engine: str = "edge_tts",
        rate: str = "+0%",
        pitch: str = "+0Hz",
        volume: str = "+0%",
        ref_audio: Optional[str | Path] = None,
        ref_text: Optional[str] = None,
    ) -> Path:
        raw_text = text.strip()
        if not raw_text:
            raise TTSEngineError("Cannot synthesize empty text.")
        out_wav = Path(output_wav)
        out_wav.parent.mkdir(parents=True, exist_ok=True)

        cleaned = sanitize_tts_text(raw_text)
        if not cleaned or not _HAS_SPEECH_CHAR_RE.search(cleaned):
            return _write_silence_wav(out_wav, duration_sec=0.4)

        if engine == "tiktok_tts" or voice.startswith("BV"):
            return self._synthesize_tiktok(cleaned, out_wav, voice=voice)
        if engine == "gtts" or voice.startswith("gtts-"):
            return self._synthesize_gtts(cleaned, out_wav, voice=voice)
        if engine == "vieneu_tts":
            return self._synthesize_vieneu(
                cleaned, out_wav, voice=voice, ref_audio=ref_audio, ref_text=ref_text
            )
        # Apply Edge-TTS preset style modifiers (#funny / #review / #story)
        eff_rate, eff_pitch = rate, pitch
        if "#funny" in voice and eff_pitch in ("", "+0Hz"):
            eff_pitch = "+15Hz"
            eff_rate = "+8%" if eff_rate in ("", "+0%") else eff_rate
        elif "#review" in voice and eff_rate in ("", "+0%"):
            eff_rate = "+10%"
            eff_pitch = "+8Hz" if eff_pitch in ("", "+0Hz") else eff_pitch
        elif "#story" in voice and eff_pitch in ("", "+0Hz"):
            eff_pitch = "-12Hz"
            eff_rate = "-5%" if eff_rate in ("", "+0%") else eff_rate
        return self._synthesize_edge(cleaned, out_wav, voice=voice, rate=eff_rate, pitch=eff_pitch, volume=volume)

    @staticmethod
    def _split_text_chunks(text: str, max_chars: int = 180) -> list[str]:
        words = text.split()
        chunks: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for w in words:
            if cur and cur_len + len(w) + 1 > max_chars:
                chunks.append(" ".join(cur))
                cur = [w]
                cur_len = len(w)
            else:
                cur.append(w)
                cur_len += len(w) + (1 if cur_len else 0)
        if cur:
            chunks.append(" ".join(cur))
        return chunks or [text[:max_chars]]

    def _synthesize_tiktok(self, text: str, out_wav: Path, voice: str) -> Path:
        """Synthesize authentic TikTok Vietnam voices (BV074/BV075/BV421/BV560/BV562) via free API."""
        import base64
        import requests

        valid_codes = {v[0] for v in TIKTOK_VI_VOICES}
        tk_voice = voice if voice in valid_codes else "BV074_streaming"
        chunks = self._split_text_chunks(text, max_chars=180)
        mp3_parts: list[Path] = []
        try:
            for idx, chunk in enumerate(chunks):
                resp = requests.post(
                    "https://tiktok-tts.weilnet.workers.dev/api/generation",
                    json={"text": chunk, "voice": tk_voice},
                    timeout=15,
                )
                resp.raise_for_status()
                payload = resp.json()
                if not payload.get("success") or not payload.get("data"):
                    raise TTSEngineError(f"TikTok TTS lỗi ({tk_voice}): {payload.get('error', 'empty data')}")
                part_mp3 = out_wav.with_name(f"{out_wav.stem}_tk{idx}.mp3")
                part_mp3.write_bytes(base64.b64decode(payload["data"]))
                mp3_parts.append(part_mp3)

            if len(mp3_parts) == 1:
                run_ffmpeg(
                    [
                        "-i", str(mp3_parts[0]),
                        "-af", _HUMANIZE_VOCAL_AF,
                        "-ar", "44100", "-ac", "2", "-acodec", "pcm_s16le",
                        str(out_wav),
                    ]
                )
            else:
                concat_list = out_wav.with_name(f"{out_wav.stem}_tklist.txt")
                concat_list.write_text(
                    "\n".join(f"file '{p.resolve().as_posix()}'" for p in mp3_parts),
                    encoding="utf-8",
                )
                try:
                    run_ffmpeg(
                        [
                            "-f", "concat", "-safe", "0", "-i", str(concat_list),
                            "-af", _HUMANIZE_VOCAL_AF,
                            "-ar", "44100", "-ac", "2", "-acodec", "pcm_s16le",
                            str(out_wav),
                        ]
                    )
                finally:
                    concat_list.unlink(missing_ok=True)
            return out_wav
        except Exception:
            # Graceful fallback to gender-matched Edge-TTS if TikTok endpoint is down
            fallback_v = (
                "vi-VN-HoaiMyNeural"
                if tk_voice in ("BV074_streaming", "BV421_vivn_streaming", "BV562_streaming")
                else "vi-VN-NamMinhNeural"
            )
            return self._synthesize_edge(text, out_wav, voice=fallback_v, rate="+0%")
        finally:
            for p in mp3_parts:
                p.unlink(missing_ok=True)

    def _synthesize_gtts(self, text: str, out_wav: Path, voice: str) -> Path:
        """Synthesize iconic 'Chị Google' Vietnamese TTS voice via free Google Translate TTS endpoint."""
        import requests

        chunks = self._split_text_chunks(text, max_chars=170)
        mp3_parts: list[Path] = []
        af_chain = f"atempo=1.16,{_HUMANIZE_VOCAL_AF}" if "funny" in voice else _HUMANIZE_VOCAL_AF
        try:
            for idx, chunk in enumerate(chunks):
                resp = requests.get(
                    "https://translate.google.com/translate_tts",
                    params={"ie": "UTF-8", "q": chunk, "tl": "vi", "client": "tw-ob"},
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=15,
                )
                resp.raise_for_status()
                if not resp.content:
                    raise TTSEngineError("Google TTS returned empty audio.")
                part_mp3 = out_wav.with_name(f"{out_wav.stem}_gt{idx}.mp3")
                part_mp3.write_bytes(resp.content)
                mp3_parts.append(part_mp3)

            if len(mp3_parts) == 1:
                run_ffmpeg(
                    [
                        "-i", str(mp3_parts[0]),
                        "-af", af_chain,
                        "-ar", "44100", "-ac", "2", "-acodec", "pcm_s16le",
                        str(out_wav),
                    ]
                )
            else:
                concat_list = out_wav.with_name(f"{out_wav.stem}_gtlist.txt")
                concat_list.write_text(
                    "\n".join(f"file '{p.resolve().as_posix()}'" for p in mp3_parts),
                    encoding="utf-8",
                )
                try:
                    run_ffmpeg(
                        [
                            "-f", "concat", "-safe", "0", "-i", str(concat_list),
                            "-af", af_chain,
                            "-ar", "44100", "-ac", "2", "-acodec", "pcm_s16le",
                            str(out_wav),
                        ]
                    )
                finally:
                    concat_list.unlink(missing_ok=True)
            return out_wav
        except Exception:
            return self._synthesize_edge(text, out_wav, voice="vi-VN-HoaiMyNeural", rate="+0%")
        finally:
            for p in mp3_parts:
                p.unlink(missing_ok=True)

    def _synthesize_edge(
        self,
        text: str,
        out_wav: Path,
        voice: str,
        rate: str,
        pitch: str = "+0Hz",
        volume: str = "+0%",
    ) -> Path:
        import edge_tts

        valid_voice = resolve_edge_voice_name(voice)
        temp_mp3 = out_wav.with_suffix(".mp3")

        async def _run() -> None:
            kwargs: dict[str, str] = {"text": text, "voice": valid_voice, "rate": rate or "+0%"}
            if pitch and pitch != "+0Hz":
                kwargs["pitch"] = pitch
            if volume and volume != "+0%":
                kwargs["volume"] = volume
            comm = edge_tts.Communicate(**kwargs)
            await comm.save(str(temp_mp3))

        last_exc: Optional[Exception] = None
        backoff_delays = (0.6, 1.5, 3.0)

        for attempt in range(4):
            with self._edge_lock:
                elapsed = time.monotonic() - self._last_edge_call_ts
                if elapsed < _EDGE_MIN_GAP_SEC:
                    time.sleep(_EDGE_MIN_GAP_SEC - elapsed)
                self._last_edge_call_ts = time.monotonic()

            temp_mp3.unlink(missing_ok=True)

            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(_run())
                if temp_mp3.exists() and temp_mp3.stat().st_size > 0:
                    run_ffmpeg(
                        [
                            "-i",
                            str(temp_mp3),
                            "-af",
                            _HUMANIZE_VOCAL_AF,
                            "-ar",
                            "44100",
                            "-ac",
                            "2",
                            "-acodec",
                            "pcm_s16le",
                            str(out_wav),
                        ]
                    )
                    temp_mp3.unlink(missing_ok=True)
                    return out_wav
                last_exc = TTSEngineError(f"Edge-TTS produced empty audio for '{valid_voice}'.")
            except Exception as exc:
                last_exc = exc
            finally:
                loop.close()
                temp_mp3.unlink(missing_ok=True)

            if attempt < len(backoff_delays):
                time.sleep(backoff_delays[attempt])

        # Fallback to local VieNeu-TTS if Edge-TTS WebSocket remains unavailable
        try:
            return self._synthesize_vieneu(
                text,
                out_wav,
                voice=_map_voice_to_vieneu(valid_voice),
                ref_audio=None,
                ref_text=None,
            )
        except Exception as fallback_exc:
            raise TTSEngineError(
                f"Edge-TTS lỗi sau 4 lần thử ({last_exc}); "
                f"VieNeu-TTS dự phòng cũng không khả dụng ({fallback_exc})."
            ) from last_exc

    def _synthesize_vieneu(
        self,
        text: str,
        out_wav: Path,
        voice: str,
        ref_audio: Optional[str | Path],
        ref_text: Optional[str],
    ) -> Path:
        vieneu_root = Path(os.getenv("VIENEU_TTS_DIR", PROJECT_ROOT / "third_party" / "VieNeu-TTS"))
        src_dir = vieneu_root / "src"
        if src_dir.exists() and str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))

        try:
            from vieneu import Vieneu  # type: ignore
        except Exception as exc:
            raise TTSEngineError(
                f"VieNeu-TTS thiếu thư viện phụ thuộc ({exc}). "
                "Chạy `uv pip install --python .venv\\Scripts\\python.exe -r requirements.txt` để bổ sung."
            ) from exc

        if self._vieneu is None:
            try:
                self._vieneu = Vieneu()
            except Exception:
                self._vieneu = Vieneu(backend="onnx")

        raw_out = out_wav.with_name(f"{out_wav.stem}_raw48k.wav")
        if ref_audio and Path(ref_audio).exists():
            audio = self._vieneu.infer(text, ref_audio=str(ref_audio), ref_text=ref_text or "")
        else:
            preset = _map_voice_to_vieneu(voice)
            audio = self._vieneu.infer(text, voice=preset)
        self._vieneu.save(audio, str(raw_out))

        run_ffmpeg(
            [
                "-i",
                str(raw_out),
                "-af",
                _HUMANIZE_VOCAL_AF,
                "-ar",
                "44100",
                "-ac",
                "2",
                "-acodec",
                "pcm_s16le",
                str(out_wav),
            ]
        )
        raw_out.unlink(missing_ok=True)
        return out_wav
