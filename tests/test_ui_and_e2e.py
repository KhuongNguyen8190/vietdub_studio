"""Full UI & End-to-End integration tests (CapCut 4-pane UI + Timeline + ChatPanel + Export)."""

from __future__ import annotations

import os
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication
import pytest

from ai.editor_tools import EditorTools
from core.asr_engine import TranscriptSegment
from core.ffmpeg_engine import probe_media, run_ffmpeg
from core.state import ProjectState
from main import create_app_window


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _make_9_16_mp4(path: Path, duration: float = 4.0) -> Path:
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


def test_full_ui_timeline_chat_and_e2e_export(qapp, tmp_path):
    controller, window, agent = create_app_window()
    assert window.media_panel is not None
    assert window.video_player is not None
    assert window.timeline_widget is not None
    assert window.chat_panel is not None

    # Verify Inspector has horizontal scrollbar disabled & fits inside left panel without overflow
    from PySide6.QtCore import Qt as QtCoreQt

    window.resize(1440, 880)
    window.show()
    window.media_panel.show_inspector_tab()
    qapp.processEvents()
    insp_scroll = window.media_panel.inspector_scroll
    assert insp_scroll.horizontalScrollBarPolicy() == QtCoreQt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert insp_scroll.widget().width() <= insp_scroll.viewport().width() + 2

    # 1. Generate synthetic 4s 9:16 .mp4 and import via MainWindow
    src_mp4 = _make_9_16_mp4(tmp_path / "douyin_raw.mp4", duration=4.0)
    window.import_video_file(str(src_mp4))
    assert len(controller.state.get_track("V1_Video").clips) == 1
    assert controller.state.width == 540
    assert controller.state.height == 960

    # 2. Run mock dubbing via EditorTools -> populates A1_BGM, A2_Dub_VI, T1_Subtitle
    tools = EditorTools(
        controller=controller,
        translator_fn=lambda segs, _st: [
            {"id": segs[0].id, "vi_text": "Anh em xem món này hay lắm nè!"},
            {"id": segs[1].id, "vi_text": "Dùng cực kỳ tiện lợi luôn nhé!"},
        ],
        hardsub_detector_fn=lambda _p: [{"x": 0.05, "y": 0.80, "width": 0.90, "height": 0.14}],
        mock_dub_mode=True,
        mock_segments=[
            TranscriptSegment(id="seg_001", start_sec=0.2, end_sec=1.9, text="大家看这个神器", language="zh"),
            TranscriptSegment(id="seg_002", start_sec=2.1, end_sec=3.8, text="用起来非常方便", language="zh"),
        ],
    )
    dub_res = tools.translate_and_dub_to_vietnamese(style="natural_review")
    assert dub_res["ok"] is True
    assert len(controller.state.get_track("A1_BGM").clips) == 1
    assert len(controller.state.get_track("A2_Dub_VI").clips) == 2
    assert len(controller.state.get_track("T1_Subtitle").clips) == 2

    # 3. Timeline split at 2.0s + Undo + Redo via TimelineWidget
    controller.set_playhead(2.0)
    controller.select_clip("V1_Video", controller.state.get_track("V1_Video").clips[0].id)
    window.timeline_widget.split_at_playhead()
    assert len(controller.state.get_track("V1_Video").clips) == 2
    assert controller.undo() is True
    assert len(controller.state.get_track("V1_Video").clips) == 1
    assert controller.redo() is True
    assert len(controller.state.get_track("V1_Video").clips) == 2

    # 4. Update subtitle, add blur box, adjust audio mix & verify live subtitle overlay on preview
    tools.update_subtitle_text_or_style(
        "seg_001",
        new_text="Thử dấu tiếng Việt: ă â đ ê ô ơ ư!",
        font_size=60,
        font_name="Segoe UI",
        bg_style="white_translucent",
        animation="typewriter",
    )
    tools.detect_and_mask_hardsub(mode="blur")
    tools.adjust_audio_mix(bgm_volume=0.30, dub_volume=1.0, auto_ducking=True)
    qapp.processEvents()
    # Typewriter progressive reveal: early time shows partial words, near end shows full sentence
    window.video_player.seek(0.25)
    qapp.processEvents()
    early_txt = window.video_player.active_subtitle_text
    assert early_txt and len(early_txt) < len("Thử dấu tiếng Việt: ă â đ ê ô ơ ư!")
    window.video_player.seek(1.85)
    qapp.processEvents()
    assert window.video_player.active_subtitle_text == "Thử dấu tiếng Việt: ă â đ ê ô ơ ư!"

    # Test importing external music/audio file into A1_BGM
    ext_bgm = tmp_path / "custom_bgm.wav"
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100:duration=2.0", str(ext_bgm)])
    window.import_audio_file(str(ext_bgm), track_id="A1_BGM")
    qapp.processEvents()
    assert controller.state.get_track("A1_BGM").clips[0].name == "custom_bgm.wav"

    # 5. Verify ChatPanel collapsible ToolCardWidget signal rendering
    agent.tool_call_started.emit("translate_and_dub_to_vietnamese", {"style": "natural_review"})
    agent.tool_call_finished.emit("translate_and_dub_to_vietnamese", {"ok": True}, 0.15)
    qapp.processEvents()
    assert len(window.chat_panel.tool_cards) == 1

    # 6. Export final 1080x1920 MP4 and verify with ffprobe
    final_mp4 = tmp_path / "final_vietdub_1080x1920.mp4"
    exp_res = tools.export_final_video(str(final_mp4), resolution="1080x1920", fps=30)
    assert exp_res["ok"] is True
    assert final_mp4.exists()
    assert exp_res["file_size_bytes"] > 10_000

    out_info = probe_media(final_mp4)
    assert out_info["has_video"] is True
    assert out_info["has_audio"] is True
    assert out_info["width"] == 1080
    assert out_info["height"] == 1920
    assert out_info["duration_sec"] >= 3.5

    # 7. OTIO round-trip check
    otio_dict = controller.state.to_otio_dict()
    reloaded = ProjectState.from_otio_dict(otio_dict)
    assert len(reloaded.get_track("V1_Video").clips) == 2
    assert reloaded.subtitles[0].vi_text == "Thử dấu tiếng Việt: ă â đ ê ô ơ ư!"


def test_multithreaded_worker_signals_do_not_crash_qt6(qapp, tmp_path):
    """Stress-test emitting all agent & controller signals from a real QThreadPool worker."""
    import time
    from PySide6.QtCore import QThreadPool

    from ui.main_window import WorkerRunnable

    controller, window, agent = create_app_window()
    window.resize(1440, 880)
    window.show()
    qapp.processEvents()

    src_mp4 = _make_9_16_mp4(tmp_path / "mt_test.mp4", duration=3.0)
    window.import_video_file(str(src_mp4))
    qapp.processEvents()

    tools = EditorTools(
        controller=controller,
        translator_fn=lambda segs, _st: [{"id": s.id, "vi_text": f"Câu {i+1} rất tự nhiên!"} for i, s in enumerate(segs)],
        mock_dub_mode=True,
        mock_segments=[
            TranscriptSegment(id=f"seg_{i:03d}", start_sec=i * 0.4, end_sec=i * 0.4 + 0.35, text="你好", language="zh")
            for i in range(6)
        ],
    )

    done_flag = {"ok": False}

    def _bg_job():
        agent.thinking_started.emit("Đang xử lý từ background thread...")
        agent.tool_call_started.emit("translate_and_dub_to_vietnamese", {"style": "natural_review"})
        res = tools.translate_and_dub_to_vietnamese(style="natural_review")
        agent.tool_call_finished.emit("translate_and_dub_to_vietnamese", res, 0.25)
        agent.assistant_message.emit("Hoàn tất lồng tiếng từ luồng nền mà không bị crash Qt6!")
        agent.run_finished.emit()
        done_flag["ok"] = True

    QThreadPool.globalInstance().start(WorkerRunnable(_bg_job))
    deadline = time.monotonic() + 20.0
    while not done_flag["ok"] and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    # Pump queued slots + debounced preview trigger
    for _ in range(25):
        qapp.processEvents()
        time.sleep(0.02)

    assert done_flag["ok"] is True
    assert len(controller.state.get_track("A2_Dub_VI").clips) == 6
    assert len(controller.state.subtitles) == 6
    window.close()

