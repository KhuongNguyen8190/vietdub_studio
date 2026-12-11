"""Unit tests for all 8 EditorTools contracts and GeminiVideoAgent multi-turn tool loop."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ai.editor_tools import EditorTools, build_gemini_tools
from ai.gemini_agent import GeminiVideoAgent
from core.asr_engine import TranscriptSegment
from core.controller import ProjectController
from core.ffmpeg_engine import probe_media, run_ffmpeg


def _make_sample_mp4(path: Path, duration: float = 3.0) -> Path:
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=540x960:rate=30:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    return path


def test_gemini_model_alias_and_tool_declarations(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl)
    assert agent.model_name == "gemini-4-hydrogen"

    monkeypatch.setenv("GEMINI_MODEL", "hydrogen")
    assert agent.model_name == "gemini-4-hydrogen"

    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    assert agent.model_name == "gemini-2.5-flash"

    tools = build_gemini_tools()
    assert len(tools) == 1
    assert len(tools[0].function_declarations) == 8


def test_all_8_editor_tools_contracts(tmp_path):
    mp4 = _make_sample_mp4(tmp_path / "demo.mp4", duration=3.0)
    info = probe_media(mp4)
    ctrl = ProjectController()
    ctrl.import_video(
        str(mp4),
        duration_sec=info["duration_sec"],
        width=info["width"],
        height=info["height"],
        fps=info["fps"],
        has_audio=info["has_audio"],
    )

    tools = EditorTools(
        controller=ctrl,
        translator_fn=lambda segs, _st: [{"id": s.id, "vi_text": "Xin chào anh em nha!"} for s in segs],
        hardsub_detector_fn=lambda _p: [{"x": 0.05, "y": 0.80, "width": 0.90, "height": 0.12}],
        mock_dub_mode=True,
        mock_segments=[
            TranscriptSegment(id="seg_001", start_sec=0.1, end_sec=2.4, text="大家好！", language="zh")
        ],
    )

    # 1. inspect_video_and_extract_script
    r1 = tools.execute_tool("inspect_video_and_extract_script", {"source_lang": "zh"})
    assert r1["ok"] is True
    assert len(r1["segments"]) == 1

    # 2. translate_and_dub_to_vietnamese
    r2 = tools.execute_tool("translate_and_dub_to_vietnamese", {"style": "funny_douyin"})
    assert r2["ok"] is True
    assert r2["segments_count"] == 1

    # 3. split_clip_at
    r3 = tools.execute_tool("split_clip_at", {"track_id": "V1_Video", "timestamp_sec": 1.5})
    assert r3["ok"] is True
    assert len(ctrl.state.get_track("V1_Video").clips) == 2

    # 4. cut_or_trim_clip
    r4 = tools.execute_tool(
        "cut_or_trim_clip",
        {"track_id": "V1_Video", "clip_id": r3["right_clip_id"], "start_sec": 1.5, "end_sec": 2.8},
    )
    assert r4["ok"] is True
    assert pytest.approx(r4["new_duration_sec"], abs=1e-2) == 1.3

    # 5. update_subtitle_text_or_style
    r5 = tools.execute_tool(
        "update_subtitle_text_or_style",
        {"segment_id": "seg_001", "new_text": "Chào mọi người nhé!", "font_size": 64, "color": "#FFFF00", "position": "middle"},
    )
    assert r5["ok"] is True
    assert ctrl.state.subtitles[0].vi_text == "Chào mọi người nhé!"
    assert ctrl.state.subtitles[0].style.position == "middle"

    # 6. detect_and_mask_hardsub
    r6 = tools.execute_tool("detect_and_mask_hardsub", {"mode": "blur"})
    assert r6["ok"] is True
    assert len(ctrl.state.blur_boxes) == 1

    # 7. adjust_audio_mix
    r7 = tools.execute_tool("adjust_audio_mix", {"bgm_volume": 0.25, "dub_volume": 1.1, "auto_ducking": True})
    assert r7["ok"] is True
    assert pytest.approx(ctrl.state.audio_mix.bgm_volume) == 0.25

    # 8. export_final_video
    out_mp4 = tmp_path / "exported.mp4"
    r8 = tools.execute_tool("export_final_video", {"output_path": str(out_mp4), "resolution": "540x960", "fps": 30})
    assert r8["ok"] is True
    assert out_mp4.exists()
    assert r8["file_size_bytes"] > 10_000

    # Invalid parameter rejection
    bad = tools.execute_tool("cut_or_trim_clip", {"track_id": "V1_Video", "clip_id": "x", "start_sec": -1.0, "end_sec": 0.0})
    assert bad["ok"] is False


def test_gemini_agent_multiturn_loop_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")

    mp4 = _make_sample_mp4(tmp_path / "loop.mp4", duration=3.0)
    ctrl = ProjectController()
    ctrl.import_video(str(mp4), duration_sec=3.0, width=540, height=960)

    class FakeModels:
        def __init__(self, responses):
            self._responses = list(responses)
            self.calls = []

        def generate_content(self, **kwargs):
            self.calls.append(kwargs)
            return self._responses.pop(0)

    # Turn 1: two tool calls (split + adjust_audio_mix), Turn 2: final Vietnamese message
    resp1 = SimpleNamespace(
        function_calls=[
            SimpleNamespace(name="split_clip_at", args={"track_id": "V1_Video", "timestamp_sec": 1.5}),
            SimpleNamespace(name="adjust_audio_mix", args={"bgm_volume": 0.2, "dub_volume": 1.0, "auto_ducking": True}),
        ],
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
        text=None,
    )
    resp2 = SimpleNamespace(
        function_calls=[],
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
        text="Đã cắt đôi video tại 1.5s và giảm nhạc nền xuống 20%.",
    )
    fake_client = SimpleNamespace(models=FakeModels([resp1, resp2]))
    agent = GeminiVideoAgent(ctrl, client=fake_client)

    started, finished, messages = [], [], []
    agent.tool_call_started.connect(lambda n, a: started.append((n, a)))
    agent.tool_call_finished.connect(lambda n, r, _e: finished.append((n, r["ok"])))
    agent.assistant_message.connect(messages.append)

    out = agent.run_prompt("Cắt đôi ở 1.5s và giảm nhạc nền xuống 20%", attach_keyframes=False)
    assert "1.5s" in out
    assert len(started) == 2
    assert finished == [("split_clip_at", True), ("adjust_audio_mix", True)]
    assert len(ctrl.state.get_track("V1_Video").clips) == 2
    assert pytest.approx(ctrl.state.audio_mix.bgm_volume) == 0.2

    # Rollback test: multi-tool batch where second tool fails must revert first tool mutation
    ctrl2 = ProjectController()
    ctrl2.import_video(str(mp4), duration_sec=3.0, width=540, height=960)
    bad_resp1 = SimpleNamespace(
        function_calls=[
            SimpleNamespace(name="split_clip_at", args={"track_id": "V1_Video", "timestamp_sec": 1.5}),
            SimpleNamespace(name="cut_or_trim_clip", args={"track_id": "NO_TRACK", "clip_id": "missing", "start_sec": 0.0, "end_sec": 1.0}),
        ],
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
        text=None,
    )
    bad_resp2 = SimpleNamespace(
        function_calls=[],
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
        text="Không tìm thấy track nên đã hoàn tác.",
    )
    agent2 = GeminiVideoAgent(ctrl2, client=SimpleNamespace(models=FakeModels([bad_resp1, bad_resp2])))
    agent2.run_prompt("Test rollback", attach_keyframes=False)
    # Rolled back to original 1 clip!
    assert len(ctrl2.state.get_track("V1_Video").clips) == 1


def test_gemini_agent_missing_api_key_graceful(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl)
    errors, done = [], []
    agent.agent_error.connect(errors.append)
    agent.run_finished.connect(lambda: done.append(True))

    res = agent.run_prompt("Xin chào", attach_keyframes=False)
    assert res == ""
    assert len(errors) == 1
    assert "GEMINI_API_KEY" in errors[0]
    assert done == [True]


def test_gemini_503_retry_and_fallback_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "gemini-4-carbon,gemini-4-neon")
    monkeypatch.setattr("ai.gemini_agent.time.sleep", lambda _s: None)

    called_models = []

    class TransientModels:
        def generate_content(self, **kwargs):
            m = kwargs["model"]
            called_models.append(m)
            if m == "gemini-4-hydrogen":
                raise RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand.")
            return SimpleNamespace(
                function_calls=[],
                candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
                text='[{"id": "seg_001", "vi_text": "Xin chào mọi người!"}]',
            )

    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl, client=SimpleNamespace(models=TransientModels()))
    notices = []
    agent.thinking_started.connect(notices.append)

    tx = agent.translate_segments_with_gemini(
        [TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=2.0, text="大家好", language="zh")]
    )
    assert tx == [{"id": "seg_001", "vi_text": "Xin chào mọi người!"}]
    assert called_models == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
    ]
    assert any("gemini-4-carbon" in n for n in notices)


def test_gemini_404_and_429_skip_immediately(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "hydrogen")
    # Even if old gemini-2.5-flash is present in env, it is filtered out automatically
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "gemini-2.5-flash,dead-model,carbon,neon")

    called_models = []

    class MixedErrorModels:
        def generate_content(self, **kwargs):
            m = kwargs["model"]
            called_models.append(m)
            if m == "gemini-4-hydrogen":
                raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")
            if m == "dead-model":
                raise RuntimeError("404 NOT_FOUND. This model is no longer available to new users.")
            return SimpleNamespace(
                function_calls=[],
                candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))],
                text='[{"id": "seg_001", "vi_text": "Chạy mượt với Carbon!"}]',
            )

    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl, client=SimpleNamespace(models=MixedErrorModels()))
    assert "gemini-2.5-flash" not in agent.fallback_models

    tx = agent.translate_segments_with_gemini(
        [TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=2.0, text="你好", language="zh")]
    )
    assert tx == [{"id": "seg_001", "vi_text": "Chạy mượt với Carbon!"}]
    # Hydrogen 429 skipped immediately (1 try), dead-model 404 skipped immediately (1 try), Carbon succeeded!
    assert called_models == ["gemini-4-hydrogen", "dead-model", "gemini-4-carbon"]
    assert "dead-model" in agent._dead_models


def test_gemini_all_quota_exhausted_falls_back_to_free_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "gemini-4-carbon")
    monkeypatch.setattr(
        "ai.gemini_agent.translate_segments_free",
        lambda segs, style="natural_review": [{"id": s.id, "vi_text": "Bản dịch miễn phí cực mượt!"} for s in segs],
    )

    mp4 = _make_sample_mp4(tmp_path / "free_fallback.mp4", duration=3.0)
    ctrl = ProjectController()
    ctrl.import_video(str(mp4), duration_sec=3.0, width=540, height=960)

    class AlwaysQuotaModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")

    tools = EditorTools(
        controller=ctrl,
        mock_dub_mode=True,
        mock_segments=[TranscriptSegment(id="seg_001", start_sec=0.1, end_sec=2.0, text="大家好", language="zh")],
    )
    agent = GeminiVideoAgent(ctrl, tools=tools, client=SimpleNamespace(models=AlwaysQuotaModels()))
    tools.translator_fn = agent.translate_segments_with_gemini

    reply = agent.run_prompt("Dịch và lồng tiếng rồi che hardsub giúp tôi", attach_keyframes=False)
    assert "Chế độ miễn phí" in reply
    assert len(ctrl.state.subtitles) == 1
    assert ctrl.state.subtitles[0].vi_text == "Bản dịch miễn phí cực mượt!"
    assert len(ctrl.state.blur_boxes) == 1



