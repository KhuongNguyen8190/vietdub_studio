"""Tests for Windows-safe FFmpeg command building, ASS generation, and real media render."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.controller import ProjectController
from core.ffmpeg_engine import (
    build_export_command,
    escape_ffmpeg_filter_path,
    export_project,
    generate_ass_subtitles,
    probe_media,
    run_ffmpeg,
    time_stretch_audio,
    wrap_vietnamese_subtitle,
)
from core.state import BlurBox, Clip, MediaAsset, SubtitleSegment


def _make_synthetic_video(out_path: Path, duration: float = 3.0) -> Path:
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=540x960:rate=30:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=520:sample_rate=44100:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(out_path),
        ]
    )
    return out_path


def test_escape_ffmpeg_filter_path_windows():
    sample = r"C:\Users\Nguyễn Văn A\subtitles.ass"
    escaped = escape_ffmpeg_filter_path(sample)
    assert "\\" not in escaped.replace(r"\:", "")
    assert r"\:" in escaped or ":" not in escaped


def test_generate_ass_utf8_vietnamese_and_wrapping(tmp_path):
    ass_file = tmp_path / "vi_test.ass"
    text = "Xin chào Việt Nam! Thử dấu tiếng Việt: ă â đ ê ô ơ ư ắ ằ ẳ ẵ ặ."
    wrapped = wrap_vietnamese_subtitle(text, max_chars_per_line=32)
    assert r"\N" in wrapped

    segs = [
        SubtitleSegment(id="seg_1", start_sec=0.2, end_sec=2.5, vi_text=text),
    ]
    generate_ass_subtitles(segs, ass_file, video_width=1080, video_height=1920)
    raw_bytes = ass_file.read_bytes()
    # Must start with UTF-8 BOM for Windows libass
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    content = ass_file.read_text(encoding="utf-8-sig")
    assert "ă â đ ê ô ơ ư" in content
    assert "PlayResX: 1080" in content
    assert "WrapStyle: 0" in content

    # Verify 720x1280 portrait scales font & margins proportionally so text never overflows frame
    ass_720 = tmp_path / "vi_720.ass"
    generate_ass_subtitles(segs, ass_720, video_width=720, video_height=1280)
    c720 = ass_720.read_text(encoding="utf-8-sig")
    assert "PlayResX: 720" in c720
    assert "WrapStyle: 0" in c720
    assert "\\fs37" in c720  # 56 * (720/1080) = 37, well bounded inside 720px width

    # Verify typewriter progressive chunks + white_translucent box style + custom font
    from core.state import SubtitleStyle

    styled_ass = tmp_path / "styled.ass"
    styled_seg = SubtitleSegment(
        id="seg_tw",
        start_sec=0.0,
        end_sec=2.0,
        vi_text="Chữ chạy ra từ từ nè",
        style=SubtitleStyle(
            font_name="Tahoma",
            primary_color="#00FFAA",
            bg_style="white_translucent",
            animation="typewriter",
        ),
    )
    generate_ass_subtitles([styled_seg], styled_ass, video_width=720, video_height=1280)
    sc = styled_ass.read_text(encoding="utf-8-sig")
    assert "CapCut_white_translucent" in sc
    assert "Style: CapCut_white_translucent,Tahoma" in sc
    assert sc.count("Dialogue: 0,") == 6  # 6 words -> 6 progressive typewriter chunks


def test_time_stretch_audio_and_real_ffmpeg_export(tmp_path):
    # Create synthetic video inside a directory with spaces & Vietnamese chars!
    vn_dir = tmp_path / "Thư mục Tiếng Việt"
    vn_dir.mkdir(parents=True, exist_ok=True)
    src_mp4 = _make_synthetic_video(vn_dir / "douyin sample.mp4", duration=3.0)

    # Create synthetic TTS WAV (1.8s) and time-stretch to 1.2s
    raw_tts = tmp_path / "raw_tts.wav"
    stretched_tts = tmp_path / "stretched_tts.wav"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:sample_rate=44100:duration=1.8",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(raw_tts),
        ]
    )
    new_dur = time_stretch_audio(raw_tts, stretched_tts, target_duration_sec=1.2)
    assert pytest.approx(new_dur, abs=0.2) == 1.2

    info = probe_media(src_mp4)
    ctrl = ProjectController()
    ctrl.import_video(
        str(src_mp4),
        duration_sec=info["duration_sec"],
        width=info["width"],
        height=info["height"],
        fps=info["fps"],
        has_audio=info["has_audio"],
    )
    dub_asset = MediaAsset(path=str(stretched_tts), duration_sec=new_dur, has_audio=True)
    ctrl.register_asset(dub_asset)
    ctrl.add_clip(
        "A2_Dub_VI",
        Clip(
            asset_id=dub_asset.id,
            name="Lồng tiếng",
            start_sec=0.3,
            duration_sec=new_dur,
            source_in_sec=0.0,
            source_out_sec=new_dur,
        ),
    )
    ctrl.replace_subtitles(
        [
            SubtitleSegment(
                id="seg_001",
                start_sec=0.2,
                end_sec=2.6,
                vi_text="Xin chào Việt Nam! Thử dấu tiếng Việt: ă â đ ê ô ơ ư",
            )
        ]
    )
    ctrl.add_blur_box(BlurBox(x=0.05, y=0.78, width=0.90, height=0.14, mode="blur"))

    out_mp4 = vn_dir / "kết quả xuất.mp4"
    cmd, wdir = build_export_command(ctrl.state, out_mp4, resolution="540x960", fps=30, work_dir=tmp_path / "work")
    assert "ass=subtitles.ass" in " ".join(cmd)
    assert wdir.exists()

    export_info = export_project(ctrl.state, out_mp4, resolution="540x960", fps=30, work_dir=tmp_path / "work")
    assert out_mp4.exists()
    assert export_info["file_size_bytes"] > 10_000
    assert export_info["has_video"] is True
    assert export_info["has_audio"] is True
    assert export_info["width"] == 540
    assert export_info["height"] == 960
    assert export_info["duration_sec"] >= 2.5

    # Verify fast stream-copy dubbed preview muxer (-c:v copy)
    from core.ffmpeg_engine import build_preview_video

    preview_mp4 = tmp_path / "preview_dub.mp4"
    build_preview_video(ctrl.state, preview_mp4)
    assert preview_mp4.exists()
    prev_info = probe_media(preview_mp4)
    assert prev_info["has_video"] is True
    assert prev_info["has_audio"] is True
    assert prev_info["duration_sec"] >= 2.5
