"""Acoustic speaker diarization, gender detection (Male/Female), voice casting, and prosody estimation."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Sequence

if TYPE_CHECKING:
    import numpy as np

from core.asr_engine import TranscriptSegment, load_wav_float32
from core.ffmpeg_engine import extract_audio

GenderType = Literal["male", "female", "unknown"]

# Ordered distinct voice pools per engine & gender
EDGE_MALE_CAST: list[tuple[str, int, int]] = [
    ("vi-VN-NamMinhNeural", 0, 0),
    ("vi-VN-NamMinhNeural", -14, -3),
    ("vi-VN-NamMinhNeural", 10, 4),
    ("vi-VN-NamMinhNeural", -22, -5),
]

EDGE_FEMALE_CAST: list[tuple[str, int, int]] = [
    ("vi-VN-HoaiMyNeural", 0, 0),
    ("vi-VN-HoaiMyNeural", 14, 4),
    ("vi-VN-HoaiMyNeural", -12, -3),
    ("vi-VN-HoaiMyNeural", 22, 6),
]

TIKTOK_MALE_CAST: list[str] = [
    "BV075_streaming",
    "BV560_streaming",
]

TIKTOK_FEMALE_CAST: list[str] = [
    "BV074_streaming",
    "BV421_vivn_streaming",
    "BV562_streaming",
]

VIENEU_MALE_CAST: list[str] = [
    "Hải Đăng",
    "Thiện Minh",
    "Minh Đức",
    "Adam bựa",
    "Quang Sơn",
]

VIENEU_FEMALE_CAST: list[str] = [
    "Mai Anh",
    "Ngọc Huyền",
    "Trúc Ly",
    "Thùy Dung",
    "Kim Thanh",
    "Ngọc Trân",
]


@dataclass
class SpeakerProfile:
    """Detected character/speaker profile and assigned TTS voice."""

    speaker_id: str
    gender: GenderType
    f0_median_hz: float
    voice_id: str
    pitch_offset_hz: int = 0
    rate_offset_pct: int = 0


@dataclass
class SegmentAnalysis:
    """Per-segment acoustic analysis and character voice assignment."""

    segment_id: str
    speaker_id: str
    gender: GenderType
    f0_median_hz: float
    f0_iqr_hz: float
    energy_rms: float
    voice_id: str = ""
    pitch_offset_hz: int = 0
    rate_offset_pct: int = 0


@dataclass
class ProsodyParams:
    """TTS prosody parameters (Edge-TTS rate/pitch/volume strings)."""

    rate: str = "+0%"
    pitch: str = "+0Hz"
    volume: str = "+0%"


def _hz_to_mel(hz: Any) -> Any:
    import numpy as np

    return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)


def _mel_to_hz(mel: Any) -> Any:
    import numpy as np

    return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)


@lru_cache(maxsize=8)
def _build_mel_filterbank(sample_rate: int, n_fft: int, n_mels: int = 16) -> "np.ndarray":
    import numpy as np

    low_mel = float(_hz_to_mel(80.0))
    high_mel = float(_hz_to_mel(min(7600.0, sample_rate / 2.0 - 50.0)))
    mel_points = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    bins = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)
    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = int(bins[m - 1]), int(bins[m]), int(bins[m + 1])
        center = max(center, left + 1)
        right = max(right, center + 1)
        for k in range(left, min(center, fbank.shape[1])):
            fbank[m - 1, k] = (k - left) / max(1, center - left)
        for k in range(center, min(right, fbank.shape[1])):
            fbank[m - 1, k] = (right - k) / max(1, right - center)
    return fbank


@lru_cache(maxsize=8)
def _bandpass_sos(sample_rate: int) -> "np.ndarray":
    from scipy.signal import butter

    return butter(4, [65.0, 400.0], btype="bandpass", fs=sample_rate, output="sos")


def estimate_f0_and_features(
    samples: "np.ndarray",
    sample_rate: int = 16000,
) -> dict[str, object]:
    """
    Extract robust F0 pitch stats, spectral centroid, and 13-dim MFCC timbre vector
    from a 16kHz mono float32 speech slice.
    """
    import numpy as np
    from scipy.fft import dct
    from scipy.signal import sosfiltfilt

    max_len = int(5.0 * sample_rate)
    if samples.size > max_len:
        samples = samples[:max_len]
    if samples.size < int(0.08 * sample_rate):
        return {
            "f0_median": 0.0,
            "f0_iqr": 0.0,
            "energy_rms": float(np.sqrt(np.mean(samples ** 2))) if samples.size else 0.0,
            "spectral_centroid": 0.0,
            "mfcc": np.zeros(13, dtype=np.float32),
            "voiced_ratio": 0.0,
        }

    rms_total = float(np.sqrt(np.mean(samples ** 2)))
    if rms_total < 1e-4:
        return {
            "f0_median": 0.0,
            "f0_iqr": 0.0,
            "energy_rms": rms_total,
            "spectral_centroid": 0.0,
            "mfcc": np.zeros(13, dtype=np.float32),
            "voiced_ratio": 0.0,
        }

    # Bandpass 65..400 Hz for clean autocorrelation F0 tracking
    try:
        sos = _bandpass_sos(sample_rate)
        bp = sosfiltfilt(sos, samples.astype(np.float64))
    except Exception:
        bp = samples.astype(np.float64)

    frame_len = int(0.040 * sample_rate)  # 40ms
    hop_len = int(0.015 * sample_rate)    # 15ms
    min_lag = int(sample_rate / 330.0)    # 330 Hz max F0
    max_lag = int(sample_rate / 68.0)     # 68 Hz min F0

    frame_energies = []
    f0_list: list[float] = []
    window = np.hanning(frame_len)

    # Compute energy threshold from active frames
    raw_frames: list[tuple[np.ndarray, np.ndarray]] = []
    for start in range(0, max(1, len(samples) - frame_len + 1), hop_len):
        raw_f = samples[start : start + frame_len]
        bp_f = bp[start : start + frame_len]
        if len(raw_f) < frame_len:
            break
        e = float(np.sqrt(np.mean(raw_f ** 2)))
        frame_energies.append(e)
        raw_frames.append((raw_f, bp_f))

    if not frame_energies:
        return {
            "f0_median": 0.0,
            "f0_iqr": 0.0,
            "energy_rms": rms_total,
            "spectral_centroid": 0.0,
            "mfcc": np.zeros(13, dtype=np.float32),
            "voiced_ratio": 0.0,
        }

    e_thresh = max(0.008, float(np.percentile(frame_energies, 30)) * 0.8)
    n_fft = 512
    fbank = _build_mel_filterbank(sample_rate, n_fft, n_mels=16)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)

    mfcc_frames: list[np.ndarray] = []
    centroid_vals: list[float] = []

    for e, (raw_f, bp_f) in zip(frame_energies, raw_frames):
        if e < e_thresh:
            continue

        # Spectrum & MFCC on active speech frame
        spec = np.abs(np.fft.rfft(raw_f * window, n=n_fft)) ** 2
        spec_sum = float(np.sum(spec))
        if spec_sum > 1e-9:
            centroid_vals.append(float(np.sum(freqs * np.sqrt(spec)) / (np.sum(np.sqrt(spec)) + 1e-9)))
            mel_e = np.log(np.maximum(1e-8, fbank @ spec))
            mfcc_vec = dct(mel_e, type=2, norm="ortho")[1:14]  # skip c0 (overall energy)
            mfcc_frames.append(mfcc_vec.astype(np.float32))

        # Autocorrelation F0 on bandpass frame
        centered = bp_f - np.mean(bp_f)
        norm0 = float(np.dot(centered, centered))
        if norm0 < 1e-9:
            continue
        acf = np.correlate(centered, centered, mode="full")[len(centered) - 1 :]
        if max_lag >= len(acf):
            continue
        sub_acf = acf[min_lag : max_lag + 1] / norm0
        best_idx = int(np.argmax(sub_acf))
        peak = float(sub_acf[best_idx])
        if peak >= 0.36:
            lag = min_lag + best_idx
            # Parabolic interpolation for sub-sample accuracy
            if 0 < best_idx < len(sub_acf) - 1:
                y0, y1, y2 = sub_acf[best_idx - 1], sub_acf[best_idx], sub_acf[best_idx + 1]
                denom = y0 - 2.0 * y1 + y2
                if abs(denom) > 1e-9:
                    lag = lag + 0.5 * (y0 - y2) / denom
            f0 = float(sample_rate / max(1.0, lag))
            if 68.0 <= f0 <= 330.0:
                f0_list.append(f0)

    f0_median = float(np.median(f0_list)) if f0_list else 0.0
    f0_iqr = float(np.percentile(f0_list, 75) - np.percentile(f0_list, 25)) if len(f0_list) >= 3 else 0.0
    mfcc_mean = np.mean(mfcc_frames, axis=0) if mfcc_frames else np.zeros(13, dtype=np.float32)
    centroid_mean = float(np.mean(centroid_vals)) if centroid_vals else 0.0
    voiced_ratio = len(f0_list) / max(1, len(raw_frames))

    return {
        "f0_median": f0_median,
        "f0_iqr": f0_iqr,
        "energy_rms": rms_total,
        "spectral_centroid": centroid_mean,
        "mfcc": mfcc_mean,
        "voiced_ratio": voiced_ratio,
    }


def classify_gender(f0_median_hz: float, spectral_centroid_hz: float = 0.0) -> GenderType:
    """Classify speaker gender from median fundamental frequency (F0) and spectral centroid."""
    if f0_median_hz <= 0.0:
        return "unknown"
    if f0_median_hz >= 170.0:
        return "female"
    if f0_median_hz <= 150.0:
        return "male"
    # Ambiguous overlap zone (150 - 170 Hz): use spectral centroid tie-breaker
    if spectral_centroid_hz >= 1750.0 or f0_median_hz >= 161.0:
        return "female"
    return "male"


def _cluster_group(
    feature_vectors: list["np.ndarray"],
    distance_threshold: float = 0.24,
    max_speakers: int = 4,
) -> list[int]:
    """Cluster speaker embeddings within a single gender group using cosine linkage."""
    import numpy as np
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import pdist

    n = len(feature_vectors)
    if n == 0:
        return []
    if n == 1:
        return [1]

    mat = np.vstack(feature_vectors).astype(np.float64)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms < 1e-8, 1.0, norms)
    mat = mat / norms

    # If all vectors are nearly identical, return single cluster
    dists = pdist(mat, metric="cosine")
    dists = np.nan_to_num(dists, nan=0.0, posinf=1.0, neginf=0.0)
    if np.max(dists) < distance_threshold:
        return [1] * n

    z = linkage(dists, method="average")
    labels = fcluster(z, t=distance_threshold, criterion="distance")

    # Enforce cap on distinct clusters by merging if > max_speakers
    if len(set(labels)) > max_speakers:
        labels = fcluster(z, t=max_speakers, criterion="maxclust")

    # Re-index cluster IDs sequentially in order of first appearance (1, 2, ...)
    mapping: dict[int, int] = {}
    ordered: list[int] = []
    for raw_lbl in labels:
        ilbl = int(raw_lbl)
        if ilbl not in mapping:
            mapping[ilbl] = len(mapping) + 1
        ordered.append(mapping[ilbl])
    return ordered


def assign_voices_to_speakers(
    profiles: Sequence[SpeakerProfile],
    engine: str = "edge_tts",
    default_voice: str = "vi-VN-NamMinhNeural",
    male_voice: Optional[str] = None,
    female_voice: Optional[str] = None,
) -> dict[str, SpeakerProfile]:
    """
    Assign a distinct gender-matched voice (respecting user-selected male_voice / female_voice)
    to every detected speaker profile.
    """
    male_idx = 0
    female_idx = 0
    assigned: dict[str, SpeakerProfile] = {}

    for prof in profiles:
        gender = prof.gender
        if gender == "unknown":
            low = default_voice.lower()
            gender = "female" if any(k in low for k in ("hoaimy", "mai anh", "huyền", "dung", "ly", "thanh", "trân")) else "male"

        if engine in ("vieneu_tts", "tiktok_tts", "gtts"):
            if engine == "tiktok_tts":
                base_pool = list(TIKTOK_FEMALE_CAST if gender == "female" else TIKTOK_MALE_CAST)
            elif engine == "gtts":
                base_pool = ["gtts-vi-female", "gtts-vi-funny"]
            else:
                base_pool = list(VIENEU_FEMALE_CAST if gender == "female" else VIENEU_MALE_CAST)
            preferred = (female_voice if gender == "female" else male_voice) or ""
            if preferred:
                pool = [preferred] + [v for v in base_pool if v != preferred]
            else:
                pool = base_pool
            if gender == "female":
                voice_id = pool[female_idx % len(pool)]
                female_idx += 1
            else:
                voice_id = pool[male_idx % len(pool)]
                male_idx += 1
            assigned[prof.speaker_id] = SpeakerProfile(
                speaker_id=prof.speaker_id,
                gender=gender,
                f0_median_hz=prof.f0_median_hz,
                voice_id=voice_id,
                pitch_offset_hz=0,
                rate_offset_pct=0,
            )
        else:
            pool = EDGE_FEMALE_CAST if gender == "female" else EDGE_MALE_CAST
            preferred = (female_voice if gender == "female" else male_voice) or ""
            if gender == "female":
                base_vid, p_off, r_off = pool[female_idx % len(pool)]
                female_idx += 1
            else:
                base_vid, p_off, r_off = pool[male_idx % len(pool)]
                male_idx += 1
            voice_id = preferred if preferred.startswith("vi-VN-") else base_vid
            if not preferred and "#funny" in default_voice.lower() and "#funny" not in voice_id:
                voice_id = f"{voice_id}#funny"
            assigned[prof.speaker_id] = SpeakerProfile(
                speaker_id=prof.speaker_id,
                gender=gender,
                f0_median_hz=prof.f0_median_hz,
                voice_id=voice_id,
                pitch_offset_hz=p_off,
                rate_offset_pct=r_off,
            )

    return assigned


STYLE_PROSODY_OFFSETS: dict[str, tuple[int, int]] = {
    "natural_review": (0, 0),
    "manhua_review": (5, 5),
    "funny_douyin": (5, 5),
    "movie_recap": (2, 5),
    "storytelling": (-2, -3),
    "science_analysis": (0, 1),
    "comparison_vs": (2, 3),
    "historical_epic": (-6, -6),
    "mythology_legend": (-4, -4),
    "horror_mystery": (-10, -10),
    "drama_gossip": (5, 5),
    "sales_livestream": (6, 7),
    "healing_podcast": (-5, -8),
    "sports_esports": (8, 10),
    "professional": (0, 0),
    "custom": (0, 0),
}


def compute_segment_prosody(
    vi_text: str,
    emotion: str = "neutral",
    base_pitch_offset_hz: int = 0,
    base_rate_offset_pct: int = 0,
    f0_iqr_hz: float = 0.0,
    energy_rms: float = 0.05,
    slot_duration_sec: float = 2.0,
    humorous_mode: bool = False,
    dub_style: str = "natural_review",
    role: str = "",
) -> ProsodyParams:
    """
    Compute natural, expressive Edge-TTS rate & pitch for a Vietnamese segment
    based on character voice offset, dubbing theme style, role (narrator/dialogue/thought),
    emotion/vocalizations, and time slot budget.
    """
    text = vi_text.strip()
    low = text.lower()
    st_pitch, st_rate = STYLE_PROSODY_OFFSETS.get(dub_style, (0, 0))
    pitch_hz = base_pitch_offset_hz + st_pitch
    rate_pct = base_rate_offset_pct + st_rate

    # Subtle cadence distinction for Manhua narrator vs inner thought vs character dialogue
    role_low = (role or "").lower()
    if role_low == "narrator":
        pitch_hz -= 2
        rate_pct += 1
    elif role_low == "thought":
        pitch_hz -= 3
        rate_pct += 3

    # Emotion, vocalization (laugh / sigh), & punctuation nuance
    emo = (emotion or "neutral").lower()
    has_laugh = any(k in low for k in ("ha ha", "haha", "hì hì", "khà khà", "hehe"))
    has_sigh = any(k in low for k in ("haizz", "hazz", "thở dài", "thôi xong", "cạn lời"))

    if has_sigh or emo == "sigh":
        pitch_hz -= 8
        rate_pct -= 8
    elif has_laugh or emo == "humorous":
        pitch_hz += 8
        rate_pct += 5
    elif "?" in text or emo == "question":
        pitch_hz += 5
        rate_pct += 2
    elif "!" in text or emo == "excited":
        pitch_hz += 6
        rate_pct += 4
    elif "..." in text or emo == "sad":
        pitch_hz -= 5
        rate_pct -= 5
    elif emo == "whisper":
        pitch_hz -= 4
        rate_pct -= 4

    if humorous_mode and emo == "neutral" and not has_sigh:
        pitch_hz += 3
        rate_pct += 2

    # Original speaker expressiveness boost (kept subtle to stay human)
    if f0_iqr_hz > 42.0:
        pitch_hz += 3
    if energy_rms > 0.14:
        rate_pct += 2

    # Natural syllable pacing fit so TTS speaks smoothly at native speed
    syllables = max(1, len(re.findall(r"[0-9A-Za-z\u00C0-\u1EF9]+", text)))
    expected_dur = syllables / 4.2
    ratio = expected_dur / max(0.35, slot_duration_sec)
    if ratio > 1.08:
        rate_pct += min(16, int(round((ratio - 1.0) * 32)))
    elif ratio < 0.72 and syllables >= 4:
        rate_pct -= min(8, int(round((1.0 - ratio) * 15)))

    pitch_hz = max(-24, min(24, pitch_hz))
    rate_pct = max(-14, min(20, rate_pct))

    return ProsodyParams(
        rate=f"{rate_pct:+d}%",
        pitch=f"{pitch_hz:+d}Hz",
        volume="+0%",
    )


class SpeakerAnalyzer:
    """Analyzes audio segments to detect gender (Male/Female) and distinct characters."""

    def analyze_media(
        self,
        media_path: str | Path,
        segments: Sequence[TranscriptSegment],
        work_dir: str | Path,
        engine: str = "edge_tts",
        default_voice: str = "vi-VN-NamMinhNeural",
        male_voice: Optional[str] = None,
        female_voice: Optional[str] = None,
        progress_cb: Optional[Callable[[str, int], None]] = None,
    ) -> tuple[dict[str, SegmentAnalysis], dict[str, SpeakerProfile]]:
        """Extract 16kHz mono audio if needed and run speaker/gender analysis."""
        if not segments:
            return {}, {}
        wdir = Path(work_dir)
        wdir.mkdir(parents=True, exist_ok=True)
        wav_path = wdir / "speaker_16k.wav"
        if not wav_path.exists():
            extract_audio(media_path, wav_path, sample_rate=16000, channels=1)
        samples = load_wav_float32(wav_path)
        return self.analyze_samples(
            samples=samples,
            segments=segments,
            sample_rate=16000,
            engine=engine,
            default_voice=default_voice,
            male_voice=male_voice,
            female_voice=female_voice,
            progress_cb=progress_cb,
        )

    def analyze_samples(
        self,
        samples: "np.ndarray",
        segments: Sequence[TranscriptSegment],
        sample_rate: int = 16000,
        engine: str = "edge_tts",
        default_voice: str = "vi-VN-NamMinhNeural",
        male_voice: Optional[str] = None,
        female_voice: Optional[str] = None,
        progress_cb: Optional[Callable[[str, int], None]] = None,
    ) -> tuple[dict[str, SegmentAnalysis], dict[str, SpeakerProfile]]:
        """Cluster segments into distinct gender-tagged speakers and assign voices."""
        if not segments:
            return {}, {}

        import numpy as np

        raw_feats: list[dict[str, object]] = []
        raw_genders: list[GenderType] = []
        total_segs = len(segments)

        for idx, seg in enumerate(segments, 1):
            i0 = max(0, int(round(seg.start_sec * sample_rate)))
            i1 = min(len(samples), int(round(seg.end_sec * sample_rate)))
            chunk = samples[i0:i1] if i1 > i0 else np.zeros(0, dtype=np.float32)
            feat = estimate_f0_and_features(chunk, sample_rate=sample_rate)
            raw_feats.append(feat)
            raw_genders.append(
                classify_gender(
                    float(feat["f0_median"]),
                    float(feat["spectral_centroid"]),
                )
            )
            if progress_cb and (idx == 1 or idx == total_segs or idx % 20 == 0):
                pct = 31 + int(round(7 * idx / max(1, total_segs)))
                progress_cb(
                    f"Bước 3/5 · Phân tích giọng Nam/Nữ & nhân vật: {idx}/{total_segs} đoạn...",
                    pct,
                )

        # Resolve any "unknown" gender to nearest known segment or default voice gender
        known_genders = [g for g in raw_genders if g != "unknown"]
        fallback_gender: GenderType = known_genders[0] if known_genders else (
            "female" if "hoaimy" in default_voice.lower() else "male"
        )
        for idx, g in enumerate(raw_genders):
            if g == "unknown":
                # Look left/right for nearest known gender
                resolved = fallback_gender
                for offset in range(1, len(raw_genders)):
                    if idx - offset >= 0 and raw_genders[idx - offset] != "unknown":
                        resolved = raw_genders[idx - offset]
                        break
                    if idx + offset < len(raw_genders) and raw_genders[idx + offset] != "unknown":
                        resolved = raw_genders[idx + offset]
                        break
                raw_genders[idx] = resolved

        # Cluster within each gender group using [scaled log-F0, MFCC]
        male_indices = [i for i, g in enumerate(raw_genders) if g == "male"]
        female_indices = [i for i, g in enumerate(raw_genders) if g == "female"]

        def _embed(idx: int) -> np.ndarray:
            f0 = max(65.0, float(raw_feats[idx]["f0_median"]) or 140.0)
            log_f0 = (np.log2(f0) - 7.1) * 3.0
            mfcc = np.asarray(raw_feats[idx]["mfcc"], dtype=np.float32)
            return np.concatenate(([log_f0], mfcc))

        speaker_ids = [""] * len(segments)
        speaker_genders: list[GenderType] = list(raw_genders)

        if male_indices:
            m_labels = _cluster_group([_embed(i) for i in male_indices])
            for idx, lbl in zip(male_indices, m_labels):
                speaker_ids[idx] = f"Nam {lbl}"

        if female_indices:
            f_labels = _cluster_group([_embed(i) for i in female_indices])
            for idx, lbl in zip(female_indices, f_labels):
                speaker_ids[idx] = f"Nữ {lbl}"

        # Pool F0 per speaker for profile summary
        by_spk: dict[str, list[int]] = {}
        for idx, spk_id in enumerate(speaker_ids):
            by_spk.setdefault(spk_id, []).append(idx)

        raw_profiles: list[SpeakerProfile] = []
        for spk_id, idxs in by_spk.items():
            f0s = [float(raw_feats[i]["f0_median"]) for i in idxs if float(raw_feats[i]["f0_median"]) > 0]
            med_f0 = float(np.median(f0s)) if f0s else 0.0
            raw_profiles.append(
                SpeakerProfile(
                    speaker_id=spk_id,
                    gender=speaker_genders[idxs[0]],
                    f0_median_hz=med_f0,
                    voice_id="",
                )
            )

        voice_map = assign_voices_to_speakers(
            raw_profiles,
            engine=engine,
            default_voice=default_voice,
            male_voice=male_voice,
            female_voice=female_voice,
        )

        seg_analyses: dict[str, SegmentAnalysis] = {}
        for idx, seg in enumerate(segments):
            spk_id = speaker_ids[idx]
            prof = voice_map[spk_id]
            feat = raw_feats[idx]
            seg_analyses[seg.id] = SegmentAnalysis(
                segment_id=seg.id,
                speaker_id=spk_id,
                gender=prof.gender,
                f0_median_hz=float(feat["f0_median"]),
                f0_iqr_hz=float(feat["f0_iqr"]),
                energy_rms=float(feat["energy_rms"]),
                voice_id=prof.voice_id,
                pitch_offset_hz=prof.pitch_offset_hz,
                rate_offset_pct=prof.rate_offset_pct,
            )

        return seg_analyses, voice_map
