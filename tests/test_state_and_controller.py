"""Unit tests for OTIO-compatible ProjectState and ProjectController Undo/Redo."""

from __future__ import annotations

import pytest

from core.controller import ProjectController
from core.state import BlurBox, ProjectState, SubtitleSegment


def test_project_state_otio_roundtrip(tmp_path):
    ctrl = ProjectController()
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"fake")

    ctrl.import_video(str(video_file), duration_sec=10.0, width=1080, height=1920, fps=30.0)
    ctrl.replace_subtitles(
        [
            SubtitleSegment(id="seg_001", start_sec=0.5, end_sec=3.0, source_text="你好", vi_text="Xin chào các bạn!"),
        ]
    )
    ctrl.add_blur_box(BlurBox(x=0.1, y=0.8, width=0.8, height=0.12))

    otio_dict = ctrl.state.to_otio_dict()
    assert otio_dict["OTIO_SCHEMA"] == "Timeline.1"
    assert len(otio_dict["tracks"]["children"]) == 4

    restored = ProjectState.from_otio_dict(otio_dict)
    assert restored.project_id == ctrl.state.project_id
    assert len(restored.get_track("V1_Video").clips) == 1
    assert restored.subtitles[0].vi_text == "Xin chào các bạn!"
    assert len(restored.blur_boxes) == 1


def test_controller_split_trim_undo_redo(tmp_path):
    ctrl = ProjectController()
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"fake")
    ctrl.import_video(str(video_file), duration_sec=8.0, width=1080, height=1920)

    v_track = ctrl.state.get_track("V1_Video")
    assert len(v_track.clips) == 1
    orig_id = v_track.clips[0].id

    left, right = ctrl.split_clip("V1_Video", 3.0)
    assert len(ctrl.state.get_track("V1_Video").clips) == 2
    assert pytest.approx(left.duration_sec, abs=1e-3) == 3.0
    assert pytest.approx(right.duration_sec, abs=1e-3) == 5.0

    ctrl.trim_clip("V1_Video", right.id, 3.0, 6.5)
    trimmed = next(c for c in ctrl.state.get_track("V1_Video").clips if c.id == right.id)
    assert pytest.approx(trimmed.duration_sec, abs=1e-3) == 3.5

    # Undo trim -> back to 5.0s
    assert ctrl.undo() is True
    reverted = next(c for c in ctrl.state.get_track("V1_Video").clips if c.id == right.id)
    assert pytest.approx(reverted.duration_sec, abs=1e-3) == 5.0

    # Undo split -> back to 1 clip
    assert ctrl.undo() is True
    assert len(ctrl.state.get_track("V1_Video").clips) == 1
    assert ctrl.state.get_track("V1_Video").clips[0].id == orig_id

    # Redo split -> 2 clips again
    assert ctrl.redo() is True
    assert len(ctrl.state.get_track("V1_Video").clips) == 2


def test_snapshot_rollback_and_track_lock(tmp_path):
    ctrl = ProjectController()
    video_file = tmp_path / "locked.mp4"
    video_file.write_bytes(b"fake")
    ctrl.import_video(str(video_file), duration_sec=5.0, width=1080, height=1920)

    snap = ctrl.snapshot()
    ctrl.set_track_locked("V1_Video", True)
    with pytest.raises(ValueError, match="locked"):
        ctrl.split_clip("V1_Video", 2.0)

    ctrl.restore_snapshot(snap)
    assert ctrl.state.get_track("V1_Video").locked is False
