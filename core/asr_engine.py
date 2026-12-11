"""ASR engine using faster-whisper with VideoLingo-inspired smart clause splitting."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any, Callable, Optional

from core.ffmpeg_engine import extract_audio


def _fmt_time(sec: float) -> str:
    total = max(0, int(round(sec)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


@dataclass
class TranscriptSegment:
    """Single recognized source-language speech segment."""

    id: str
    start_sec: float
    end_sec: float
    text: str
    language: str = "auto"


def _detect_compute_device(preferred: str = "auto") -> tuple[str, str]:
    if preferred == "cpu":
        return "cpu", "int8"
    if preferred == "cuda":
        return "cuda", "float16"
    try:
        import ctranslate2  # type: ignore

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


def split_words_smartly(
    words: list[dict[str, Any]],
    language: str = "zh",
    max_chars: int = 38,
    max_duration: float = 5.0,
    pause_threshold: float = 0.35,
) -> list[TranscriptSegment]:
    """
    Group word-level timestamps into natural clauses without mid-word breaks.
    Inspired by VideoLingo's punctuation & pause boundary segmentation.
    """
    if not words:
        return []

    hard_punct = re.compile(r"[。！？.!?；;]+$")
    soft_punct = re.compile(r"[，,、：:]+$")

    segments: list[TranscriptSegment] = []
    bucket: list[dict[str, Any]] = []

    def flush() -> None:
        if not bucket:
            return
        joined = "".join(w["word"] for w in bucket).strip() if language.startswith("zh") else " ".join(w["word"].strip() for w in bucket).strip()
        joined = re.sub(r"\s+", " ", joined)
        if joined:
            idx = len(segments) + 1
            segments.append(
                TranscriptSegment(
                    id=f"seg_{idx:03d}",
                    start_sec=max(0.0, float(bucket[0]["start"])),
                    end_sec=max(float(bucket[0]["start"]) + 0.2, float(bucket[-1]["end"])),
                    text=joined,
                    language=language,
                )
            )
        bucket.clear()

    for i, w in enumerate(words):
        token = str(w.get("word", ""))
        if not token.strip():
            continue
        if bucket:
            gap = float(w["start"]) - float(bucket[-1]["end"])
            cur_dur = float(w["end"]) - float(bucket[0]["start"])
            cur_len = sum(len(x["word"]) for x in bucket) + len(token)
            if gap >= pause_threshold or cur_dur > max_duration or cur_len > max_chars:
                flush()

        bucket.append({"word": token, "start": float(w["start"]), "end": float(w["end"])})
        stripped = token.strip()
        cur_dur = float(bucket[-1]["end"]) - float(bucket[0]["start"])
        cur_len = sum(len(x["word"]) for x in bucket)
        if hard_punct.search(stripped):
            flush()
        elif soft_punct.search(stripped) and (cur_dur >= 2.0 or cur_len >= max_chars * 0.65):
            flush()
        elif i == len(words) - 1:
            flush()

    flush()
    return segments


def load_wav_float32(wav_path: str | Path):
    """Read a 16-bit PCM mono WAV into a float32 numpy array in [-1, 1] (no PyAV needed)."""
    import wave

    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sample width {sampwidth}")
    data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        data = data.reshape(-1, n_channels).mean(axis=1)
    return data


class ASREngine:
    """Lazy-loading faster-whisper speech recognizer."""

    def __init__(
        self,
        model_size: Optional[str] = None,
        device: Optional[str] = None,
    ) -> None:
        self.model_size = model_size or os.getenv("WHISPER_MODEL", "small")
        self.preferred_device = device or os.getenv("WHISPER_DEVICE", "auto")
        self._model = None
        self._loaded_device: str = ""

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        from faster_whisper import WhisperModel

        device, compute_type = _detect_compute_device(self.preferred_device)
        try:
            self._model = WhisperModel(self.model_size, device=device, compute_type=compute_type)
            self._loaded_device = device
        except Exception:
            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            self._loaded_device = "cpu"
        return self._model

    def transcribe(
        self,
        media_path: str | Path,
        work_dir: str | Path,
        source_lang: str = "auto",
        progress_cb: Optional[Callable[[str, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> tuple[str, list[TranscriptSegment]]:
        """Extract 16kHz mono WAV and transcribe with live timestamp progress."""
        wav_path = Path(work_dir) / "asr_16k.wav"
        if progress_cb:
            progress_cb("Bước 2/5 · Đang trích xuất âm thanh 16kHz cho nhận diện giọng nói (ASR)...", 11)
        extract_audio(media_path, wav_path, sample_rate=16000, channels=1)

        # NOTE: Pass a decoded float32 numpy array instead of a file path.
        # faster-whisper's file decoder calls av.open(..., metadata_errors=...), which
        # newer PyAV releases (>=15) removed -> "unexpected keyword argument 'metadata_errors'".
        audio = load_wav_float32(wav_path)
        total_dur_sec = max(0.1, float(len(audio)) / 16000.0)
        lang_arg = None if source_lang in ("", "auto") else source_lang

        def _run(model):
            segs_gen, inf = model.transcribe(
                audio,
                language=lang_arg,
                word_timestamps=True,
                vad_filter=True,
            )
            collected = []
            last_report_idx = 0
            for s in segs_gen:
                if cancel_check and cancel_check():
                    raise RuntimeError("Đã hủy tác vụ theo yêu cầu.")
                collected.append(s)
                if progress_cb and (len(collected) == 1 or len(collected) - last_report_idx >= 2):
                    last_report_idx = len(collected)
                    cur_end = min(total_dur_sec, float(getattr(s, "end", 0.0) or 0.0))
                    ratio = min(1.0, cur_end / total_dur_sec)
                    pct = 12 + int(round(18 * ratio))
                    progress_cb(
                        f"Bước 2/5 · Nhận diện giọng gốc (ASR): {_fmt_time(cur_end)} / {_fmt_time(total_dur_sec)} "
                        f"({int(ratio * 100)}% · {len(collected)} đoạn)...",
                        pct,
                    )
            return collected, inf

        if progress_cb:
            progress_cb(f"Bước 2/5 · Đang nạp model Whisper ({self.model_size})...", 12)
        model = self._ensure_model()
        try:
            raw_segments, info = _run(model)
        except Exception as exc:
            if self._loaded_device != "cuda" or "Đã hủy" in str(exc):
                raise
            # Missing cuBLAS/cuDNN DLLs on Windows -> retry on CPU int8
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            self._loaded_device = "cpu"
            raw_segments, info = _run(self._model)
        detected_lang = getattr(info, "language", None) or (lang_arg or "zh")

        words: list[dict[str, Any]] = []
        fallback_segs: list[TranscriptSegment] = []
        for idx, seg in enumerate(raw_segments, 1):
            seg_words = getattr(seg, "words", None) or []
            if seg_words:
                for w in seg_words:
                    words.append({"word": w.word, "start": w.start, "end": w.end})
            else:
                text = (seg.text or "").strip()
                if text:
                    fallback_segs.append(
                        TranscriptSegment(
                            id=f"seg_{idx:03d}",
                            start_sec=float(seg.start),
                            end_sec=max(float(seg.start) + 0.2, float(seg.end)),
                            text=text,
                            language=detected_lang,
                        )
                    )

        if words:
            return detected_lang, split_words_smartly(words, language=detected_lang)
        return detected_lang, fallback_segs
