"""End-to-end dubbing orchestrator: BGM separate -> ASR -> translate -> TTS -> atempo align -> State."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import inspect
from pathlib import Path
import shutil
from typing import Any, Callable, Optional
import uuid

from core.asr_engine import ASREngine, TranscriptSegment
from core.controller import ProjectController
from core.ffmpeg_engine import (
    PROJECT_ROOT,
    export_project,
    probe_media,
    run_ffmpeg,
    time_stretch_audio,
    trim_wav_silence,
)
from core.free_translator import infer_emotion_from_text
from core.separator_engine import SeparatorEngine
from core.speaker_analyzer import (
    SegmentAnalysis,
    SpeakerAnalyzer,
    SpeakerProfile,
    compute_segment_prosody,
)
from core.state import Clip, MediaAsset, SubtitleSegment, SubtitleStyle
from core.tts_engine import TTSEngine, is_humorous_voice

TranslatorFn = Callable[[list[TranscriptSegment], str], list[dict[str, str]]]
SynthesizerFn = Callable[[str, Path, str, str], Path]


def default_mock_translator(
    segments: list[TranscriptSegment],
    style: str = "natural_review",
) -> list[dict[str, str]]:
    """Deterministic offline fallback translator used when LLM translation is bypassed or mocked."""
    results: list[dict[str, str]] = []
    for idx, seg in enumerate(segments, 1):
        src = seg.text.strip()
        results.append(
            {
                "id": seg.id,
                "vi_text": f"Đoạn số {idx}: {src}" if src else f"Xin chào mọi người, đoạn số {idx}!",
            }
        )
    return results


def _synthesize_silent_or_tone(text: str, out_wav: Path, duration_sec: float = 1.2) -> Path:
    """Create a valid 44.1kHz stereo WAV speech placeholder for offline/mock testing."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.4, min(4.0, len(text.split()) * 0.22))
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={dur:.3f}",
            "-af",
            "volume=0.25,pan=stereo|c0=c0|c1=c0",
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


def _fmt_mmss(sec: float) -> str:
    total = max(0, int(round(sec)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


class DubbingPipeline:
    """Coordinates BGM separation, ASR, translation, TTS, time alignment, and state updates."""

    def __init__(
        self,
        controller: ProjectController,
        asr_engine: Optional[ASREngine] = None,
        separator_engine: Optional[SeparatorEngine] = None,
        tts_engine: Optional[TTSEngine] = None,
        speaker_analyzer: Optional[SpeakerAnalyzer] = None,
    ) -> None:
        self.controller = controller
        self.asr = asr_engine or ASREngine()
        self.separator = separator_engine or SeparatorEngine()
        self.tts = tts_engine or TTSEngine()
        self.speaker_analyzer = speaker_analyzer or SpeakerAnalyzer()

    def cache_dir(self) -> Path:
        cdir = PROJECT_ROOT / "workspace" / "cache" / self.controller.state.project_id
        cdir.mkdir(parents=True, exist_ok=True)
        return cdir

    def inspect_source(
        self,
        source_lang: str = "auto",
        mock_segments: Optional[list[TranscriptSegment]] = None,
        progress_cb: Optional[Callable[[str, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> tuple[str, list[TranscriptSegment]]:
        """Probe active V1 video and run ASR (or accept provided segments)."""
        asset = self.controller.state.primary_video_asset()
        if not asset:
            raise ValueError("Chưa có video nào trên timeline V1_Video.")
        wdir = self.cache_dir() / "asr"
        wdir.mkdir(parents=True, exist_ok=True)

        if mock_segments is not None:
            return (source_lang if source_lang != "auto" else "zh"), mock_segments

        if not asset.has_audio:
            return "none", []
        return self.asr.transcribe(
            asset.path,
            wdir,
            source_lang=source_lang,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

    def run(
        self,
        style: str = "natural_review",
        voice: str = "vi-VN-NamMinhNeural",
        male_voice: Optional[str] = None,
        female_voice: Optional[str] = None,
        engine: str = "edge_tts",
        keep_bgm: bool = True,
        source_lang: str = "auto",
        auto_speaker_dubbing: Optional[bool] = None,
        batch_size: int = 12,
        translator_fn: Optional[TranslatorFn] = None,
        synthesizer_fn: Optional[SynthesizerFn] = None,
        mock_segments: Optional[list[TranscriptSegment]] = None,
        mock_audio: bool = False,
        progress_cb: Optional[Callable[[str, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict[str, object]:
        asset = self.controller.state.primary_video_asset()
        if not asset:
            raise ValueError("Chưa import video vào V1_Video.")

        def _check_cancel() -> None:
            if cancel_check and cancel_check():
                raise RuntimeError("Đã hủy tác vụ lồng tiếng theo yêu cầu.")

        use_auto_speaker = (
            self.controller.state.auto_speaker_dubbing
            if auto_speaker_dubbing is None
            else bool(auto_speaker_dubbing)
        )
        eff_male_voice = male_voice or self.controller.state.tts_male_voice
        eff_female_voice = female_voice or self.controller.state.tts_female_voice
        effective_style = "funny_douyin" if (is_humorous_voice(voice) and style == "natural_review") else style
        eff_batch = max(1, int(batch_size))

        work_dir = self.cache_dir() / f"dub_{uuid.uuid4().hex[:6]}"
        work_dir.mkdir(parents=True, exist_ok=True)

        # 1. Separate BGM if requested and video has audio
        sep_backend = "skipped"
        bgm_asset: Optional[MediaAsset] = None
        bgm_clip: Optional[Clip] = None
        vocals_path: Optional[Path] = None
        if keep_bgm and asset.has_audio:
            _check_cancel()
            if progress_cb:
                progress_cb(
                    f"Bước 1/5 · Đang tách nhạc nền (BGM) khỏi giọng gốc ({_fmt_mmss(asset.duration_sec)})...",
                    4,
                )
            sep_res = self.separator.separate(asset.path, work_dir / "sep")
            sep_backend = sep_res.backend
            vocals_path = sep_res.vocals_path
            bgm_probe = probe_media(sep_res.bgm_path)
            bgm_asset = MediaAsset(
                path=str(sep_res.bgm_path),
                filename="bgm.wav",
                duration_sec=bgm_probe["duration_sec"] or asset.duration_sec,
                has_audio=True,
            )
            bgm_clip = Clip(
                id=f"bgm_{uuid.uuid4().hex[:6]}",
                asset_id=bgm_asset.id,
                name="BGM Gốc",
                start_sec=0.0,
                duration_sec=bgm_asset.duration_sec,
                source_in_sec=0.0,
                source_out_sec=bgm_asset.duration_sec,
                volume=1.0,
            )
            if progress_cb:
                progress_cb(f"Bước 1/5 · ✓ Đã tách nhạc nền xong ({sep_backend})", 10)

        # Start progressive session immediately so BGM shows on Timeline right away
        self.controller.begin_dubbing_session(
            bgm_asset=bgm_asset,
            bgm_clip=bgm_clip,
            engine=engine,
            voice=voice,
            dub_style=effective_style,
        )

        # 2. ASR source transcript with live progress
        _check_cancel()
        if progress_cb:
            progress_cb("Bước 2/5 · Bắt đầu nhận diện giọng nói gốc (ASR)...", 11)
        detected_lang, src_segments = self.inspect_source(
            source_lang=source_lang,
            mock_segments=mock_segments,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        if not src_segments:
            src_segments = [
                TranscriptSegment(
                    id="seg_001",
                    start_sec=0.2,
                    end_sec=max(1.2, min(3.5, asset.duration_sec - 0.1)),
                    text="(No speech detected)",
                    language=detected_lang,
                )
            ]

        total_segs = len(src_segments)
        if progress_cb:
            progress_cb(
                f"Bước 2/5 · ✓ Nhận diện xong {total_segs} câu thoại (ngôn ngữ gốc: {detected_lang})",
                30,
            )

        # 3. Speaker & Gender (Nam/Nữ) analysis
        _check_cancel()
        seg_analyses: dict[str, SegmentAnalysis] = {}
        speaker_profiles: dict[str, SpeakerProfile] = {}
        speaker_map_for_tx: dict[str, dict[str, str]] = {}
        if use_auto_speaker and asset.has_audio:
            if progress_cb:
                progress_cb(f"Bước 3/5 · Đang nhận diện giọng Nam/Nữ & phân vai ({total_segs} đoạn)...", 31)
            audio_for_spk = vocals_path if (vocals_path and vocals_path.exists()) else Path(asset.path)
            try:
                seg_analyses, speaker_profiles = self.speaker_analyzer.analyze_media(
                    audio_for_spk,
                    src_segments,
                    work_dir / "speakers",
                    engine=engine,
                    default_voice=voice,
                    male_voice=eff_male_voice,
                    female_voice=eff_female_voice,
                    progress_cb=progress_cb,
                )
                speaker_map_for_tx = {
                    sid: {"speaker_id": sa.speaker_id, "gender": sa.gender}
                    for sid, sa in seg_analyses.items()
                }
            except Exception:
                seg_analyses = {}
                speaker_profiles = {}
                speaker_map_for_tx = {}

        serialized_speakers: dict[str, dict[str, Any]] = {
            spk_id: {
                "gender": prof.gender,
                "voice_id": prof.voice_id,
                "f0_median_hz": round(prof.f0_median_hz, 1),
                "pitch_offset_hz": prof.pitch_offset_hz,
                "rate_offset_pct": prof.rate_offset_pct,
            }
            for spk_id, prof in speaker_profiles.items()
        }
        if progress_cb:
            if serialized_speakers:
                cast_summary = ", ".join(
                    f"{k}→{str(v['voice_id']).replace('vi-VN-', '').replace('Neural', '')}"
                    for k, v in serialized_speakers.items()
                )
                progress_cb(
                    f"Bước 3/5 · ✓ Phát hiện {len(serialized_speakers)} nhân vật ({cast_summary})",
                    38,
                )
            else:
                progress_cb("Bước 3/5 · Dùng 1 giọng đọc mặc định cho toàn video", 38)

        # 4 & 5. Progressive Batched Translation -> TTS -> Time-Align -> Live UI Commit!
        tx_fn = translator_fn or default_mock_translator
        tx_accepts_speaker_map = False
        try:
            tx_accepts_speaker_map = "speaker_map" in inspect.signature(tx_fn).parameters
        except (TypeError, ValueError):
            tx_accepts_speaker_map = False

        batches: list[list[tuple[int, TranscriptSegment]]] = []
        indexed_all = list(enumerate(src_segments))
        for start_i in range(0, total_segs, eff_batch):
            batches.append(indexed_all[start_i : start_i + eff_batch])

        total_batches = len(batches)
        completed_segs = 0
        all_dub_clips_count = 0
        all_sub_count = 0
        prev_clip_end = 0.0  # Strict non-overlapping cursor across all batches!

        for b_idx, batch_items in enumerate(batches, 1):
            _check_cancel()
            batch_segs = [seg for _gi, seg in batch_items]
            first_num = batch_items[0][0] + 1
            last_num = batch_items[-1][0] + 1
            t_range = f"{_fmt_mmss(batch_segs[0].start_sec)}→{_fmt_mmss(batch_segs[-1].end_sec)}"
            batch_pct_base = 38 + int(60 * (b_idx - 1) / max(1, total_batches))
            batch_pct_span = max(1, int(60 / max(1, total_batches)))

            # 4a. Translate this batch (starts from strongest model down to weakest!)
            if progress_cb:
                progress_cb(
                    f"Bước 4/5 · [Đợt {b_idx}/{total_batches} · {t_range}] Đang dịch câu {first_num}–{last_num}/{total_segs}...",
                    batch_pct_base + int(batch_pct_span * 0.15),
                )

            batch_spk_map = {
                s.id: speaker_map_for_tx[s.id]
                for s in batch_segs
                if s.id in speaker_map_for_tx
            }
            if tx_accepts_speaker_map:
                try:
                    translated = tx_fn(batch_segs, effective_style, speaker_map=batch_spk_map)  # type: ignore[call-arg]
                except TypeError:
                    translated = tx_fn(batch_segs, effective_style)
            else:
                translated = tx_fn(batch_segs, effective_style)

            tx_map = {item["id"]: item["vi_text"] for item in translated if "id" in item and "vi_text" in item}
            emotion_map = {
                item["id"]: str(item.get("emotion", "")).strip()
                for item in translated
                if "id" in item
            }
            role_map = {
                item["id"]: str(item.get("role", "")).strip()
                for item in translated
                if "id" in item
            }

            # 4b. Synthesize TTS for this batch
            batch_vi_texts = [(tx_map.get(seg.id) or seg.text).strip() for seg in batch_segs]
            batch_raw_wavs = [work_dir / f"raw_{seg.id}.wav" for seg in batch_segs]

            def _synth_batch_item(local_i: int) -> None:
                _check_cancel()
                seg = batch_segs[local_i]
                vtxt = batch_vi_texts[local_i]
                rwav = batch_raw_wavs[local_i]
                sa = seg_analyses.get(seg.id)
                seg_voice = sa.voice_id if (sa and sa.voice_id) else voice
                emo = emotion_map.get(seg.id) or infer_emotion_from_text(vtxt)
                prosody = compute_segment_prosody(
                    vi_text=vtxt,
                    emotion=emo,
                    base_pitch_offset_hz=sa.pitch_offset_hz if sa else 0,
                    base_rate_offset_pct=sa.rate_offset_pct if sa else 0,
                    f0_iqr_hz=sa.f0_iqr_hz if sa else 0.0,
                    energy_rms=sa.energy_rms if sa else 0.05,
                    slot_duration_sec=max(0.3, seg.end_sec - seg.start_sec),
                    humorous_mode=(
                        effective_style in ("funny_douyin", "drama_gossip")
                        or is_humorous_voice(seg_voice)
                    ),
                    dub_style=effective_style,
                    role=role_map.get(seg.id, ""),
                )
                if mock_audio:
                    _synthesize_silent_or_tone(vtxt, rwav)
                elif synthesizer_fn is not None:
                    synthesizer_fn(vtxt, rwav, seg_voice, engine)
                else:
                    self.tts.synthesize(
                        vtxt,
                        rwav,
                        voice=seg_voice,
                        engine=engine,
                        rate=prosody.rate,
                        pitch=prosody.pitch,
                        volume=prosody.volume,
                    )

            batch_len = len(batch_segs)
            if engine == "edge_tts" and not mock_audio and synthesizer_fn is None and batch_len > 1:
                done_in_batch = 0
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futs = {pool.submit(_synth_batch_item, li): li for li in range(batch_len)}
                    for fut in as_completed(futs):
                        li = futs[fut]
                        fut.result()
                        done_in_batch += 1
                        if progress_cb:
                            g_done = completed_segs + done_in_batch
                            sa = seg_analyses.get(batch_segs[li].id)
                            spk_lbl = f" · {sa.speaker_id}" if sa else ""
                            pct = batch_pct_base + int(batch_pct_span * (0.25 + 0.50 * done_in_batch / batch_len))
                            progress_cb(
                                f"Bước 5/5 · [Đợt {b_idx}/{total_batches} · {t_range}] "
                                f"Tạo giọng câu {g_done}/{total_segs}{spk_lbl}...",
                                pct,
                            )
            else:
                for li in range(batch_len):
                    _synth_batch_item(li)
                    if progress_cb:
                        g_done = completed_segs + li + 1
                        sa = seg_analyses.get(batch_segs[li].id)
                        spk_lbl = f" · {sa.speaker_id}" if sa else ""
                        pct = batch_pct_base + int(batch_pct_span * (0.25 + 0.50 * (li + 1) / batch_len))
                        progress_cb(
                            f"Bước 5/5 · [Đợt {b_idx}/{total_batches} · {t_range}] "
                            f"Tạo giọng câu {g_done}/{total_segs}{spk_lbl}...",
                            pct,
                        )

            # 4c. Trim silence & time-align this batch with STRICT zero-overlap guarantee
            batch_dub_assets: list[MediaAsset] = []
            batch_dub_clips: list[Clip] = []
            batch_sub_segments: list[SubtitleSegment] = []

            for li, (global_idx, seg) in enumerate(batch_items):
                _check_cancel()
                vi_text = batch_vi_texts[li]
                raw_wav = batch_raw_wavs[li]
                trimmed_wav = work_dir / f"trim_{seg.id}.wav"
                aligned_wav = work_dir / f"aligned_{seg.id}.wav"

                # 1) Strip dead Edge-TTS silence padding (~0.3-0.5s recovered without speeding up!)
                trimmed_dur = trim_wav_silence(raw_wav, trimmed_wav)

                # 2) Never start before previous clip ended (+50ms breathing gap -> ZERO overlapping voices!)
                actual_start = max(seg.start_sec, prev_clip_end + 0.05) if prev_clip_end > 0.0 else seg.start_sec
                next_start = src_segments[global_idx + 1].start_sec if global_idx + 1 < total_segs else asset.duration_sec
                avail_to_next = max(0.35, next_start - actual_start - 0.06) if global_idx + 1 < total_segs else max(0.35, asset.duration_sec - actual_start)
                base_slot = max(0.35, seg.end_sec - seg.start_sec)

                # 3) Borrow trailing silence gap naturally when available; speed up cleanly if needed to fit BEFORE next line
                if trimmed_dur <= avail_to_next:
                    target_slot = min(avail_to_next, max(base_slot, trimmed_dur))
                    max_tempo_allowed = 1.25
                else:
                    target_slot = avail_to_next
                    max_tempo_allowed = 1.55

                aligned_dur = time_stretch_audio(
                    trimmed_wav,
                    aligned_wav,
                    target_duration_sec=target_slot,
                    min_tempo=0.92,
                    max_tempo=max_tempo_allowed,
                )

                sa = seg_analyses.get(seg.id)
                seg_voice = sa.voice_id if (use_auto_speaker and sa and sa.voice_id) else voice
                seg_speaker = sa.speaker_id if (use_auto_speaker and sa) else ""
                seg_gender = sa.gender if (use_auto_speaker and sa) else "unknown"
                seg_emotion = emotion_map.get(seg.id) or infer_emotion_from_text(vi_text)

                dub_asset = MediaAsset(
                    path=str(aligned_wav),
                    filename=aligned_wav.name,
                    duration_sec=aligned_dur,
                    has_audio=True,
                )
                batch_dub_assets.append(dub_asset)

                clip_end = actual_start + aligned_dur
                prev_clip_end = clip_end

                dub_clip = Clip(
                    id=f"dub_{seg.id}",
                    asset_id=dub_asset.id,
                    name=f"[{seg_speaker}] {vi_text[:20]}" if seg_speaker else vi_text[:28],
                    start_sec=actual_start,
                    duration_sec=aligned_dur,
                    source_in_sec=0.0,
                    source_out_sec=aligned_dur,
                    volume=1.0,
                    metadata={
                        "segment_id": seg.id,
                        "vi_text": vi_text,
                        "speaker_id": seg_speaker,
                        "speaker_gender": seg_gender,
                        "voice_id": seg_voice,
                    },
                )
                batch_dub_clips.append(dub_clip)

                # Keep subtitle window strictly non-overlapping with the next line as well
                sub_end = max(clip_end, min(seg.end_sec, next_start - 0.04)) if global_idx + 1 < total_segs else max(seg.end_sec, clip_end)
                if global_idx + 1 < total_segs and sub_end > next_start - 0.02 and clip_end <= next_start - 0.02:
                    sub_end = next_start - 0.02

                batch_sub_segments.append(
                    SubtitleSegment(
                        id=seg.id,
                        start_sec=actual_start,
                        end_sec=max(actual_start + 0.1, sub_end),
                        source_text=seg.text,
                        vi_text=vi_text,
                        tts_audio_path=str(aligned_wav),
                        speaker_id=seg_speaker,
                        speaker_gender=seg_gender,  # type: ignore[arg-type]
                        voice_id=seg_voice,
                        emotion=seg_emotion,
                        style=SubtitleStyle(),
                    )
                )

            # 4d. Commit THIS batch immediately -> live Timeline, Subtitle List & Video Overlay!
            self.controller.append_dubbing_batch(
                dub_assets=batch_dub_assets,
                dub_clips=batch_dub_clips,
                subtitles=batch_sub_segments,
                speaker_voices=serialized_speakers,
            )
            completed_segs += batch_len
            all_dub_clips_count += len(batch_dub_clips)
            all_sub_count += len(batch_sub_segments)

            if progress_cb:
                done_pct = min(98, 38 + int(60 * completed_segs / max(1, total_segs)))
                progress_cb(
                    f"✓ [Đợt {b_idx}/{total_batches} · {t_range}] Đã hiển thị {completed_segs}/{total_segs} câu lên Timeline & Phụ đề!",
                    done_pct,
                )

        if progress_cb:
            progress_cb(
                f"Hoàn tất lồng tiếng {all_sub_count} câu ({len(serialized_speakers)} nhân vật) — sẵn sàng xem trước!",
                100,
            )

        return {
            "ok": True,
            "detected_language": detected_lang,
            "segments_count": all_sub_count,
            "batches_count": total_batches,
            "voice": voice,
            "engine": engine,
            "auto_speaker_dubbing": use_auto_speaker,
            "speakers_detected": len(serialized_speakers),
            "speaker_voices": serialized_speakers,
            "separator_backend": sep_backend,
            "dub_clips_count": all_dub_clips_count,
        }


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entry point for standalone pipeline verification."""
    parser = argparse.ArgumentParser(description="VietDub Studio CLI Dubbing Pipeline")
    parser.add_argument("--input", required=True, help="Input .mp4 path")
    parser.add_argument("--output", required=True, help="Output .mp4 path")
    parser.add_argument("--voice", default="vi-VN-NamMinhNeural")
    parser.add_argument("--engine", default="edge_tts")
    parser.add_argument("--mock-dub", action="store_true", help="Use offline mock ASR/TTS")
    args = parser.parse_args(argv)

    info = probe_media(args.input)
    ctrl = ProjectController()
    ctrl.import_video(
        path=args.input,
        duration_sec=info["duration_sec"] or 4.0,
        width=info["width"] or 1080,
        height=info["height"] or 1920,
        fps=info["fps"] or 30.0,
        has_audio=info["has_audio"],
    )
    pipe = DubbingPipeline(ctrl)
    mock_segs = (
        [
            TranscriptSegment(
                id="seg_001",
                start_sec=0.2,
                end_sec=min(2.0, info["duration_sec"] - 0.1),
                text="大家好，今天给大家测评这款神器！",
                language="zh",
            )
        ]
        if args.mock_dub
        else None
    )
    pipe.run(
        voice=args.voice,
        engine=args.engine,
        mock_segments=mock_segs,
        mock_audio=args.mock_dub,
        translator_fn=(
            lambda segs, _st: [
                {"id": s.id, "vi_text": "Xin chào anh em, hôm nay mình review món đồ cực xịn này!"}
                for s in segs
            ]
        )
        if args.mock_dub
        else None,
    )
    res_info = export_project(ctrl.state, args.output, resolution=f"{ctrl.state.width}x{ctrl.state.height}")
    print(f"Exported {args.output} ({res_info['file_size_bytes']} bytes, {res_info['duration_sec']:.2f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
