"""Tests for strongest-to-weakest model priority, progressive batched dubbing, and scalable WAV bus."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import wave

import numpy as np

from ai.gemini_agent import GeminiVideoAgent
from core.asr_engine import TranscriptSegment
from core.controller import ProjectController
from core.dubbing_pipeline import DubbingPipeline
from core.ffmpeg_engine import probe_media, render_dub_bus_wav, run_ffmpeg
from core.state import Clip, MediaAsset


def test_every_request_starts_from_strongest_model_down(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "gemini-4-carbon,gemini-4-neon")

    call_log: list[str] = []
    req_phase = {"n": 1}

    class SteppingQuotaModels:
        def generate_content(self, **kwargs):
            m = kwargs["model"]
            call_log.append(m)
            phase = req_phase["n"]
            if phase == 1 and m == "gemini-4-hydrogen":
                raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")
            if phase == 2 and m in ("gemini-4-hydrogen", "gemini-4-carbon"):
                raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")
            return SimpleNamespace(
                function_calls=[],
                candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
                text=f'[{{"id": "seg_001", "vi_text": "Ok từ {m}"}}]',
            )

    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl, client=SimpleNamespace(models=SteppingQuotaModels()))
    notices: list[str] = []
    agent.thinking_started.connect(notices.append)
    segs = [TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=2.0, text="Hello", language="en")]

    # Request 1: Hydrogen 429 -> steps down to Carbon
    res1 = agent.translate_segments_with_gemini(segs)
    assert res1[0]["vi_text"] == "Ok từ gemini-4-carbon"
    assert call_log == ["gemini-4-hydrogen", "gemini-4-carbon"]
    assert any("Quota (429)" in n and "gemini-4-carbon" in n for n in notices)

    # Request 2: MUST STILL start from strongest (Hydrogen -> Carbon -> Neon)
    call_log.clear()
    req_phase["n"] = 2
    res2 = agent.translate_segments_with_gemini(segs)
    assert res2[0]["vi_text"] == "Ok từ gemini-4-neon"
    assert call_log == ["gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon"]

    # Request 3: Strongest recovered -> uses Hydrogen immediately!
    call_log.clear()
    req_phase["n"] = 3
    res3 = agent.translate_segments_with_gemini(segs)
    assert res3[0]["vi_text"] == "Ok từ gemini-4-hydrogen"
    assert call_log == ["gemini-4-hydrogen"]


def test_progressive_batched_dubbing_emits_live_state_per_batch(tmp_path: Path) -> None:
    mp4_path = tmp_path / "long_sample.mp4"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=10.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=200:sample_rate=44100:duration=10.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(mp4_path),
        ]
    )

    ctrl = ProjectController()
    ctrl.import_video(path=str(mp4_path), duration_sec=10.0, width=320, height=240, fps=30.0, has_audio=True)

    observed_sub_counts: list[int] = []
    ctrl.state_changed.connect(lambda st: observed_sub_counts.append(len(st.subtitles)))

    progress_msgs: list[tuple[str, int]] = []
    mock_segs = [
        TranscriptSegment(id=f"seg_{i:03d}", start_sec=(i - 1) * 1.8, end_sec=i * 1.8 - 0.1, text=f"Line {i}", language="en")
        for i in range(1, 6)
    ]

    pipe = DubbingPipeline(ctrl)
    res = pipe.run(
        engine="edge_tts",
        keep_bgm=False,
        batch_size=2,
        mock_segments=mock_segs,
        mock_audio=True,
        translator_fn=lambda s, _st: [{"id": x.id, "vi_text": f"Câu tiếng Việt {x.id}"} for x in s],
        progress_cb=lambda msg, pct: progress_msgs.append((msg, pct)),
    )

    assert res["ok"] is True
    assert res["batches_count"] == 3
    assert res["segments_count"] == 5
    # Verify progressive updates happened mid-run: 0 (session start) -> 2 -> 4 -> 5
    assert 0 in observed_sub_counts
    assert 2 in observed_sub_counts
    assert 4 in observed_sub_counts
    assert observed_sub_counts[-1] == 5

    # Verify detailed batch progress messages were emitted
    all_text = "\n".join(m for m, _p in progress_msgs)
    assert "Đợt 1/3" in all_text
    assert "Đợt 2/3" in all_text
    assert "Đợt 3/3" in all_text
    assert "2/5" in all_text
    assert "4/5" in all_text
    assert "5/5" in all_text


def test_render_dub_bus_wav_scales_cleanly(tmp_path: Path) -> None:
    sr = 44100
    clips_with_assets = []
    for i in range(15):
        wav_p = tmp_path / f"clip_{i:02d}.wav"
        t = np.linspace(0.0, 0.3, int(sr * 0.3), endpoint=False, dtype=np.float32)
        tone = (np.sin(2.0 * np.pi * (300 + i * 20) * t) * 0.4 * 32767.0).astype(np.int16)
        stereo = np.column_stack((tone, tone)).reshape(-1)
        with wave.open(str(wav_p), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(stereo.tobytes())
        asset = MediaAsset(path=str(wav_p), duration_sec=0.3, has_audio=True)
        clip = Clip(
            asset_id=asset.id,
            start_sec=i * 0.4,
            duration_sec=0.3,
            source_in_sec=0.0,
            source_out_sec=0.3,
        )
        clips_with_assets.append((clip, asset))

    out_bus = tmp_path / "dub_bus.wav"
    render_dub_bus_wav(clips_with_assets, total_dur_sec=6.5, out_wav=out_bus, master_dub_volume=1.0)
    assert out_bus.exists()
    info = probe_media(out_bus)
    assert info["has_audio"] is True
    assert abs(info["duration_sec"] - 6.5) < 0.1
