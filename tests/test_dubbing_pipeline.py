"""Tests for DubbingPipeline (BGM separation fallback, smart splitting, mock dubbing, CLI)."""

from __future__ import annotations

from pathlib import Path

from core.asr_engine import TranscriptSegment, split_words_smartly
from core.controller import ProjectController
from core.dubbing_pipeline import DubbingPipeline, main as pipeline_cli_main
from core.ffmpeg_engine import probe_media, run_ffmpeg


def test_smart_word_splitting_videolingo_style():
    words = [
        {"word": "今天", "start": 0.0, "end": 0.4},
        {"word": "天气", "start": 0.42, "end": 0.8},
        {"word": "真好。", "start": 0.82, "end": 1.2},
        {"word": "我们", "start": 1.8, "end": 2.1},
        {"word": "去", "start": 2.12, "end": 2.3},
        {"word": "买", "start": 2.32, "end": 2.5},
        {"word": "东西！", "start": 2.52, "end": 2.9},
    ]
    segs = split_words_smartly(words, language="zh")
    assert len(segs) == 2
    assert segs[0].text == "今天天气真好。"
    assert segs[1].text == "我们去买东西！"


def test_dubbing_pipeline_and_cli_mock_end_to_end(tmp_path):
    src = tmp_path / "input.mp4"
    out = tmp_path / "output_dubbed.mp4"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=540x960:rate=30:duration=3.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:sample_rate=44100:duration=3.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ]
    )

    info = probe_media(src)
    ctrl = ProjectController()
    ctrl.import_video(
        str(src),
        duration_sec=info["duration_sec"],
        width=info["width"],
        height=info["height"],
        fps=info["fps"],
        has_audio=info["has_audio"],
    )

    pipe = DubbingPipeline(ctrl)
    res = pipe.run(
        style="funny_douyin",
        mock_segments=[
            TranscriptSegment(id="seg_001", start_sec=0.1, end_sec=1.4, text="大家好！", language="zh"),
            TranscriptSegment(id="seg_002", start_sec=1.6, end_sec=2.8, text="这个太厉害了！", language="zh"),
        ],
        mock_audio=True,
        translator_fn=lambda segs, _st: [
            {"id": segs[0].id, "vi_text": "Chào cả nhà nha!"},
            {"id": segs[1].id, "vi_text": "Món này ảo thật đấy!"},
        ],
    )

    assert res["ok"] is True
    assert res["segments_count"] == 2
    assert len(ctrl.state.get_track("A1_BGM").clips) == 1
    assert len(ctrl.state.get_track("A2_Dub_VI").clips) == 2
    assert len(ctrl.state.get_track("T1_Subtitle").clips) == 2
    assert ctrl.state.subtitles[1].vi_text == "Món này ảo thật đấy!"

    # Verify CLI invocation with --mock-dub
    rc = pipeline_cli_main(["--input", str(src), "--output", str(out), "--mock-dub"])
    assert rc == 0
    assert out.exists()
    out_info = probe_media(out)
    assert out_info["has_video"] is True
    assert out_info["has_audio"] is True


def test_tts_sanitize_text():
    from core.tts_engine import sanitize_tts_text

    raw = "**Chào anh em!** 😊 <break> Hôm nay & ngày mai: thử dấu ă â đ ê ô ơ ư!"
    cleaned = sanitize_tts_text(raw)
    assert "*" not in cleaned
    assert "<" not in cleaned
    assert ">" not in cleaned
    assert "&" not in cleaned
    assert "😊" not in cleaned
    assert "Chào anh em!" in cleaned
    assert "ă â đ ê ô ơ ư" in cleaned


def test_edge_tts_retry_recovers_from_1006(tmp_path, monkeypatch):
    import edge_tts

    from core.ffmpeg_engine import run_ffmpeg
    from core.tts_engine import TTSEngine

    monkeypatch.setattr("core.tts_engine.time.sleep", lambda _s: None)
    attempts = {"count": 0}

    class FakeCommunicate:
        def __init__(self, text: str, voice: str, rate: str = "+0%") -> None:
            self.text = text
            self.voice = voice

        async def save(self, out_path: str) -> None:
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise RuntimeError(
                    "The service closed the connection before sending any audio "
                    "(close code 1006, received: turn.start, response)."
                )
            run_ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=44100:duration=0.6",
                    "-c:a",
                    "libmp3lame",
                    out_path,
                ]
            )

    monkeypatch.setattr(edge_tts, "Communicate", FakeCommunicate)
    engine = TTSEngine()
    out_wav = tmp_path / "recovered.wav"
    res = engine.synthesize(
        "**Xin chào** 😊 <test> & mọi người!",
        out_wav,
        voice="vi-VN-HoaiMyNeural",
        engine="edge_tts",
    )
    assert res.exists()
    assert attempts["count"] == 3
    assert probe_media(res)["has_audio"] is True

