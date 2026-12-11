"""Windows-safe FFmpeg / FFprobe wrapper, audio time-stretching, ASS generator, and exporter."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Optional
import uuid

from core.state import BlurBox, ProjectState, SubtitleSegment, TrackType

CREATE_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FONTS_DIR = PROJECT_ROOT / "assets" / "fonts"
BIN_DIR = PROJECT_ROOT / "bin"
if BIN_DIR.exists():
    os.environ["PATH"] = f"{BIN_DIR}{os.pathsep}{os.environ.get('PATH', '')}"


class FFmpegError(RuntimeError):
    """Raised when FFmpeg or FFprobe fails."""


def escape_ffmpeg_filter_path(path: str | Path) -> str:
    """Escape a Windows or POSIX path for FFmpeg libavfilter arguments (e.g. ass=...)."""
    normalized = str(Path(path).resolve()).replace("\\", "/")
    escaped = normalized.replace(":", r"\:").replace("'", r"\'")
    return escaped


def run_subprocess(
    cmd: list[str],
    cwd: Optional[str | Path] = None,
    timeout: Optional[int] = 300,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess without flashing a Windows console window, forcing UTF-8."""
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        timeout=timeout,
        check=False,
    )


def _resolve_ffmpeg_tool(name: str) -> str:
    """Prefer bundled bin/<tool>.exe in production builds, falling back to system PATH."""
    bundled = PROJECT_ROOT / "bin" / f"{name}.exe"
    if bundled.exists():
        return str(bundled)
    return name


def run_ffmpeg(
    args: list[str],
    cwd: Optional[str | Path] = None,
    timeout: Optional[int] = 600,
) -> subprocess.CompletedProcess[str]:
    """Execute ffmpeg with standard non-interactive flags."""
    cmd = [_resolve_ffmpeg_tool("ffmpeg"), "-hide_banner", "-y", *args]
    res = run_subprocess(cmd, cwd=cwd, timeout=timeout)
    if res.returncode != 0:
        tail = (res.stderr or res.stdout or "").strip()[-1200:]
        raise FFmpegError(f"FFmpeg failed (code {res.returncode}):\n{tail}")
    return res


def probe_media(path: str | Path) -> dict[str, Any]:
    """Return duration_sec, width, height, fps, has_audio, has_video via ffprobe."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"Media file not found: {target}")

    cmd = [
        _resolve_ffmpeg_tool("ffprobe"),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(target),
    ]
    res = run_subprocess(cmd, timeout=30)
    if res.returncode != 0:
        raise FFmpegError(f"ffprobe failed for {target}: {res.stderr}")

    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_sec = float(fmt.get("duration") or 0.0)
    if duration_sec <= 0.0 and v_stream:
        duration_sec = float(v_stream.get("duration") or 0.0)
    if duration_sec <= 0.0 and a_stream:
        duration_sec = float(a_stream.get("duration") or 0.0)

    width = int(v_stream.get("width") or 0) if v_stream else 0
    height = int(v_stream.get("height") or 0) if v_stream else 0

    fps = 30.0
    if v_stream:
        rate_str = v_stream.get("r_frame_rate") or v_stream.get("avg_frame_rate") or "30/1"
        if "/" in str(rate_str):
            num_s, den_s = str(rate_str).split("/", 1)
            num, den = float(num_s), float(den_s)
            if den > 0 and num > 0:
                fps = round(num / den, 3)
        else:
            fps = float(rate_str or 30.0)

    return {
        "path": str(target.resolve()),
        "duration_sec": max(0.0, duration_sec),
        "width": width,
        "height": height,
        "fps": fps,
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
    }


def extract_audio(
    media_path: str | Path,
    output_wav: str | Path,
    sample_rate: int = 16000,
    channels: int = 1,
) -> Path:
    """Extract PCM WAV audio from a video/audio file."""
    out = Path(output_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-i",
            str(media_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(out),
        ]
    )
    return out


def extract_keyframes(
    video_path: str | Path,
    output_dir: str | Path,
    fps: float = 0.5,
    max_frames: int = 10,
) -> list[Path]:
    """Extract scaled JPEG keyframes for multimodal inspection."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("frame_*.jpg"):
        old.unlink(missing_ok=True)

    pattern = out_dir / "frame_%03d.jpg"
    run_ffmpeg(
        [
            "-i",
            str(video_path),
            "-vf",
            f"fps={fps},scale=540:-2",
            "-frames:v",
            str(max_frames),
            "-q:v",
            "3",
            str(pattern),
        ]
    )
    return sorted(out_dir.glob("frame_*.jpg"))


def _build_atempo_chain(factor: float) -> str:
    """Build a valid FFmpeg atempo filter chain for any positive speed factor."""
    factors: list[float] = []
    remaining = factor
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    return ",".join(f"atempo={f:.4f}" for f in factors)


def time_stretch_audio(
    input_path: str | Path,
    output_path: str | Path,
    target_duration_sec: float,
    min_tempo: float = 0.90,
    max_tempo: float = 1.30,
) -> float:
    """
    Stretch/compress TTS audio safely into target_duration_sec using atempo
    clamped to [min_tempo, max_tempo], padding silence if shorter or trimming click-free.
    Returns resulting audio duration in seconds.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    info = probe_media(input_path)
    raw_dur = max(0.05, float(info["duration_sec"]))
    slot_dur = max(0.15, float(target_duration_sec))
    ratio = raw_dur / slot_dur

    filters: list[str] = []
    if ratio > 1.04:
        tempo = min(max_tempo, ratio)
        filters.append(_build_atempo_chain(tempo))
        expected_dur = raw_dur / tempo
    elif ratio < min_tempo:
        # Keep natural speed rather than slurring below min_tempo; pad trailing silence
        expected_dur = raw_dur
    else:
        expected_dur = raw_dur

    if expected_dur < slot_dur:
        filters.append(f"apad=whole_dur={slot_dur:.4f}")
        final_trim = slot_dur
    else:
        final_trim = max(slot_dur, expected_dur)

    filters.append(f"atrim=0:{final_trim:.4f}")
    filters.append("asetpts=PTS-STARTPTS")

    run_ffmpeg(
        [
            "-i",
            str(input_path),
            "-filter:a",
            ",".join(filters),
            "-ar",
            "44100",
            "-ac",
            "2",
            "-acodec",
            "pcm_s16le",
            str(out),
        ]
    )
    return probe_media(out)["duration_sec"]


def trim_wav_silence(
    input_wav: str | Path,
    output_wav: str | Path,
    threshold_db: float = -42.0,
    pad_sec: float = 0.025,
) -> float:
    """
    Strip dead leading/trailing silence from a 16-bit PCM WAV (e.g. Edge-TTS padding)
    in <2ms using numpy, returning the trimmed duration in seconds.
    """
    import wave

    import numpy as np

    src = Path(input_wav)
    dst = Path(output_wav)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        with wave.open(str(src), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
        if sw != 2 or nframes == 0:
            shutil.copy2(src, dst)
            return probe_media(dst)["duration_sec"]
        arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, ch)
        mono_abs = np.max(np.abs(arr.astype(np.float32) / 32768.0), axis=1)
        thresh = 10.0 ** (threshold_db / 20.0)
        # 10ms window peak detection
        win = max(1, int(0.01 * sr))
        n_win = max(1, len(mono_abs) // win)
        win_peaks = mono_abs[: n_win * win].reshape(n_win, win).max(axis=1)
        active = np.flatnonzero(win_peaks >= thresh)
        if active.size == 0:
            shutil.copy2(src, dst)
            return float(nframes) / float(sr)
        pad_f = int(round(pad_sec * sr))
        i0 = max(0, int(active[0]) * win - pad_f)
        i1 = min(nframes, int(active[-1] + 1) * win + pad_f)
        trimmed = arr[i0:i1]
        if trimmed.shape[0] < int(0.12 * sr):
            trimmed = arr
        with wave.open(str(dst), "wb") as out_wf:
            out_wf.setnchannels(ch)
            out_wf.setsampwidth(sw)
            out_wf.setframerate(sr)
            out_wf.writeframes(trimmed.tobytes())
        return float(trimmed.shape[0]) / float(sr)
    except Exception:
        shutil.copy2(src, dst)
        return probe_media(dst)["duration_sec"]


def _hex_to_ass_color(hex_color: str, alpha: int = 0) -> str:
    """Convert #RRGGBB to ASS &HAABBGGRR format."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        cleaned = "FFFFFF"
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
    except ValueError:
        r, g, b = 255, 255, 255
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _format_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - math.floor(sec)) * 100))
    if cs >= 100:
        cs = 0
        s += 1
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def wrap_vietnamese_subtitle(text: str, max_chars_per_line: int = 28, max_lines: int = 3) -> str:
    """Wrap Vietnamese text cleanly at word boundaries using ASS line breaks (\\N)."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    if not cleaned:
        return ""
    if len(cleaned) <= max_chars_per_line:
        return cleaned

    words = cleaned.split(" ")
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        if len(candidate) <= max_chars_per_line or not current:
            current.append(word)
        else:
            lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))

    if len(lines) > max_lines:
        # Re-balance into max_lines roughly equal parts without overflowing
        merged = " ".join(lines)
        target = max(12, math.ceil(len(merged) / max_lines))
        lines = []
        current = []
        for word in merged.split(" "):
            cand = " ".join([*current, word])
            if len(cand) <= target or not current or len(lines) >= max_lines - 1:
                current.append(word)
            else:
                lines.append(" ".join(current))
                current = [word]
        if current:
            lines.append(" ".join(current))

    return r"\N".join(lines)


def generate_ass_subtitles(
    segments: list[SubtitleSegment],
    output_ass_path: str | Path,
    video_width: int = 1080,
    video_height: int = 1920,
) -> Path:
    """Generate a UTF-8 BOM CapCut-style ASS subtitle file strictly bounded inside the video frame."""
    out = Path(output_ass_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Scale font & margins proportionally to target resolution (reference: 1080x1920 portrait / 1920x1080 landscape)
    if video_height >= video_width:
        res_scale = min(video_width / 1080.0, video_height / 1920.0)
    else:
        res_scale = min(video_width / 1920.0, video_height / 1080.0)
    res_scale = max(0.35, min(2.0, res_scale))

    margin_lr = max(36, int(round(video_width * 0.08)))
    usable_w = max(160, video_width - 2 * margin_lr)

    ref_style = segments[0].style if segments else None
    font_name = ref_style.font_name if ref_style else "Arial"
    base_font_size = ref_style.font_size if ref_style else 52
    scaled_ref_fs = max(20, int(round(base_font_size * res_scale)))
    primary_c = _hex_to_ass_color(ref_style.primary_color if ref_style else "#FFFFFF")
    outline_c = _hex_to_ass_color(ref_style.outline_color if ref_style else "#000000")
    outline_w = round(max(1.5, (ref_style.outline_width if ref_style else 3.5) * res_scale), 1)
    bold_flag = -1 if (ref_style.bold if ref_style else True) else 0
    base_margin_v = ref_style.margin_v if ref_style else 240
    scaled_ref_mv = max(36, min(int(video_height * 0.35), int(round(base_margin_v * (video_height / 1920.0)))))

    def _bg_style_params(bg_style: str) -> tuple[int, str, float]:
        # Returns (BorderStyle, BackColour/OutlineColour for box, box_padding_or_outline)
        if bg_style == "black_translucent":
            return 3, "&H66000000", round(max(4.0, 10.0 * res_scale), 1)
        if bg_style == "black_solid":
            return 3, "&H00000000", round(max(4.0, 10.0 * res_scale), 1)
        if bg_style == "white_translucent":
            return 3, "&H55FFFFFF", round(max(4.0, 10.0 * res_scale), 1)
        if bg_style == "white_solid":
            return 3, "&H00FFFFFF", round(max(4.0, 10.0 * res_scale), 1)
        return 1, outline_c, outline_w

    style_lines: list[str] = []
    for bs_key in ("none", "black_translucent", "black_solid", "white_translucent", "white_solid"):
        b_mode, box_col, b_out = _bg_style_params(bs_key)
        s_name = f"CapCut_{bs_key}"
        o_col = box_col if b_mode == 3 else outline_c
        back_col = box_col if b_mode == 3 else "&H80000000"
        shad = 0 if b_mode == 3 else 1.5
        style_lines.append(
            f"Style: {s_name},{font_name},{scaled_ref_fs},{primary_c},&H000000FF,{o_col},{back_col},"
            f"{bold_flag},0,0,0,100,100,0,0,{b_mode},{b_out},{shad},2,{margin_lr},{margin_lr},{scaled_ref_mv},1"
        )

    header = [
        "[Script Info]",
        "; Script generated by VietDub Studio",
        "ScriptType: v4.00+",
        f"PlayResX: {video_width}",
        f"PlayResY: {video_height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        *style_lines,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    align_map = {"bottom": 2, "middle": 5, "top": 8}

    events: list[str] = []
    for seg in sorted(segments, key=lambda s: s.start_sec):
        st = seg.style
        seg_fs = max(18, int(round(st.font_size * res_scale)))
        max_chars = max(16, int(usable_w / max(10.0, seg_fs * 0.58)))
        text = wrap_vietnamese_subtitle(seg.vi_text, max_chars_per_line=max_chars, max_lines=3)
        if not text:
            continue
        an = align_map.get(st.position, 2)
        seg_mv = max(36, min(int(video_height * 0.35), int(round(st.margin_v * (video_height / 1920.0)))))
        style_ref = f"CapCut_{st.bg_style}"

        override_tags = f"\\an{an}\\fs{seg_fs}\\c{_hex_to_ass_color(st.primary_color)}"
        if st.bg_style == "none":
            override_tags += f"\\3c{_hex_to_ass_color(st.outline_color)}"
        if st.font_name and st.font_name != font_name:
            override_tags += f"\\fn{st.font_name}"

        if st.animation == "fade":
            override_tags += r"\fad(220,180)"
        elif st.animation == "pop":
            override_tags += r"\t(0,130,\fscx112\fscy112)\t(130,260,\fscx100\fscy100)"
        elif st.animation == "typewriter":
            # Progressive word-by-word reveal using timed ASS Dialogue chunks (exact match to live preview)
            dur_ms = max(250, int(round((seg.end_sec - seg.start_sec) * 1000)))
            words = re.sub(r"\s+", " ", seg.vi_text.strip()).split(" ")
            if len(words) > 1:
                step_sec = ((dur_ms * 0.72) / 1000.0) / len(words)
                for w_idx in range(len(words)):
                    chunk_start = seg.start_sec + w_idx * step_sec
                    chunk_end = (
                        seg.start_sec + (w_idx + 1) * step_sec
                        if w_idx < len(words) - 1
                        else seg.end_sec
                    )
                    if chunk_end <= chunk_start:
                        continue
                    partial = wrap_vietnamese_subtitle(
                        " ".join(words[: w_idx + 1]),
                        max_chars_per_line=max_chars,
                        max_lines=3,
                    )
                    events.append(
                        f"Dialogue: 0,{_format_ass_time(chunk_start)},{_format_ass_time(chunk_end)},{style_ref},,0,0,{seg_mv},,{{"
                        f"{override_tags}}}{partial}"
                    )
                continue

        events.append(
            f"Dialogue: 0,{_format_ass_time(seg.start_sec)},{_format_ass_time(seg.end_sec)},{style_ref},,0,0,{seg_mv},,{{"
            f"{override_tags}}}{text}"
        )

    out.write_text("\n".join([*header, *events, ""]), encoding="utf-8-sig")
    return out


def parse_resolution(resolution: str) -> tuple[int, int]:
    match = re.match(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*$", resolution)
    if not match:
        raise ValueError(f"Invalid resolution '{resolution}'. Expected WxH like 1080x1920.")
    w, h = int(match.group(1)), int(match.group(2))
    # H.264 yuv420p requires even dimensions
    return w - (w % 2), h - (h % 2)


def _compute_pixel_box(box: BlurBox, width: int, height: int) -> tuple[int, int, int, int]:
    px_x = max(1, min(width - 10, int(round(box.x * width))))
    px_y = max(1, min(height - 10, int(round(box.y * height))))
    px_w = max(8, min(width - px_x - 1, int(round(box.width * width))))
    px_h = max(8, min(height - px_y - 1, int(round(box.height * height))))
    return px_x, px_y, px_w, px_h


def build_export_command(
    state: ProjectState,
    output_path: str | Path,
    resolution: str = "1080x1920",
    fps: int = 30,
    work_dir: Optional[str | Path] = None,
) -> tuple[list[str], Path]:
    """
    Construct the complete Windows-safe FFmpeg command and working directory
    for rendering V1_Video + BlurBoxes + Subtitles (.ass) + A1_BGM + A2_Dub_VI.
    """
    target_w, target_h = parse_resolution(resolution)
    out_file = Path(output_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    wdir = Path(work_dir).resolve() if work_dir else (PROJECT_ROOT / "workspace" / "cache" / state.project_id / f"export_{uuid.uuid4().hex[:6]}")
    wdir.mkdir(parents=True, exist_ok=True)

    v_track = state.get_track("V1_Video")
    if not v_track or not v_track.clips:
        raise ValueError("Cannot export: V1_Video track has no clips.")

    bgm_track = state.get_track("A1_BGM")
    dub_track = state.get_track("A2_Dub_VI")
    sub_track = state.get_track("T1_Subtitle")

    # Map unique source asset files to FFmpeg input indices
    input_files: list[str] = []
    asset_input_idx: dict[str, int] = {}

    def register_input(file_path: str) -> int:
        resolved = str(Path(file_path).resolve())
        if resolved not in asset_input_idx:
            asset_input_idx[resolved] = len(input_files)
            input_files.append(resolved)
        return asset_input_idx[resolved]

    # Collect video clip inputs
    v_clips = sorted(v_track.clips, key=lambda c: c.start_sec)
    for vc in v_clips:
        asset = state.assets.get(vc.asset_id)
        if not asset or not Path(asset.path).exists():
            raise FileNotFoundError(f"Video asset missing for clip '{vc.id}'")
        register_input(asset.path)

    # Collect BGM clips if track is active
    bgm_clips = []
    if bgm_track and not bgm_track.muted:
        for bc in sorted(bgm_track.clips, key=lambda c: c.start_sec):
            asset = state.assets.get(bc.asset_id)
            if asset and Path(asset.path).exists():
                register_input(asset.path)
                bgm_clips.append((bc, asset))

    # Collect Dub clips if track is active
    dub_clips = []
    if dub_track and not dub_track.muted:
        for dc in sorted(dub_track.clips, key=lambda c: c.start_sec):
            asset = state.assets.get(dc.asset_id)
            if asset and Path(asset.path).exists():
                dub_clips.append((dc, asset))

    use_premixed_dub = len(dub_clips) > 12
    if not use_premixed_dub:
        for _dc, asset in dub_clips:
            register_input(asset.path)

    filter_parts: list[str] = []

    # 1. Video timeline assembly
    v_seg_labels: list[str] = []
    total_video_dur = 0.0
    for idx, vc in enumerate(v_clips):
        asset = state.assets[vc.asset_id]
        in_idx = asset_input_idx[str(Path(asset.path).resolve())]
        lbl = f"vseg{idx}"
        trim_end = max(vc.source_in_sec + 0.05, vc.source_out_sec)
        scale_pad = (
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,fps={fps},format=yuv420p"
        )
        filter_parts.append(
            f"[{in_idx}:v]trim=start={vc.source_in_sec:.4f}:end={trim_end:.4f},"
            f"setpts=PTS-STARTPTS,{scale_pad}[{lbl}]"
        )
        v_seg_labels.append(f"[{lbl}]")
        total_video_dur += vc.duration_sec

    if len(v_seg_labels) == 1:
        current_v = v_seg_labels[0].strip("[]")
    else:
        filter_parts.append(f"{''.join(v_seg_labels)}concat=n={len(v_seg_labels)}:v=1:a=0[vconcat]")
        current_v = "vconcat"

    total_video_dur = max(0.1, total_video_dur)

    # 2. Hardsub BlurBoxes
    for b_idx, box in enumerate(state.blur_boxes):
        px_x, px_y, px_w, px_h = _compute_pixel_box(box, target_w, target_h)
        t_start = max(0.0, box.start_sec)
        t_end = box.end_sec if box.end_sec is not None else total_video_dur
        enable_expr = f"between(t\\,{t_start:.3f}\\,{t_end:.3f})"
        next_v = f"vblur{b_idx}"
        if box.mode == "delogo":
            filter_parts.append(
                f"[{current_v}]delogo=x={px_x}:y={px_y}:w={px_w}:h={px_h}:enable='{enable_expr}'[{next_v}]"
            )
        else:
            rad = max(2, min(40, int(box.strength)))
            filter_parts.append(
                f"[{current_v}]split[bmain{b_idx}][bcrop{b_idx}];"
                f"[bcrop{b_idx}]crop={px_w}:{px_h}:{px_x}:{px_y},boxblur={rad}:2[blurred{b_idx}];"
                f"[bmain{b_idx}][blurred{b_idx}]overlay={px_x}:{px_y}:enable='{enable_expr}'[{next_v}]"
            )
        current_v = next_v

    # 3. Burn ASS subtitles (relative filename in work_dir avoids Windows colon bug)
    has_subs = bool(state.subtitles) and not (sub_track and sub_track.muted)
    if has_subs:
        ass_path = generate_ass_subtitles(
            state.subtitles,
            wdir / "subtitles.ass",
            video_width=target_w,
            video_height=target_h,
        )
        fonts_opt = ""
        if DEFAULT_FONTS_DIR.exists() and any(DEFAULT_FONTS_DIR.glob("*.ttf")):
            local_fonts = wdir / "fonts"
            local_fonts.mkdir(exist_ok=True)
            for fnt in DEFAULT_FONTS_DIR.glob("*.ttf"):
                dst = local_fonts / fnt.name
                if not dst.exists():
                    shutil.copy2(fnt, dst)
            fonts_opt = ":fontsdir=fonts"
        filter_parts.append(f"[{current_v}]ass={ass_path.name}{fonts_opt}[vout]")
        current_v = "vout"
    else:
        filter_parts.append(f"[{current_v}]null[vout]")
        current_v = "vout"

    # 4. Audio mixing (A1_BGM + A2_Dub_VI with optional sidechain ducking)
    bgm_bus_label: Optional[str] = None
    if bgm_clips:
        bgm_parts: list[str] = []
        for idx, (bc, asset) in enumerate(bgm_clips):
            in_idx = asset_input_idx[str(Path(asset.path).resolve())]
            delay_ms = max(0, int(round(bc.start_sec * 1000)))
            vol = bc.volume * state.audio_mix.bgm_volume
            lbl = f"abgm{idx}"
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={bc.source_in_sec:.4f}:end={bc.source_out_sec:.4f},"
                f"asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"volume={vol:.3f},adelay={delay_ms}|{delay_ms}[{lbl}]"
            )
            bgm_parts.append(f"[{lbl}]")
        if len(bgm_parts) == 1:
            bgm_bus_label = bgm_parts[0].strip("[]")
        else:
            filter_parts.append(
                f"{''.join(bgm_parts)}amix=inputs={len(bgm_parts)}:duration=longest:normalize=0[bgm_bus]"
            )
            bgm_bus_label = "bgm_bus"
    elif not dub_clips:
        # Fallback to original V1 audio when neither BGM nor Dub exists
        v_audio_parts: list[str] = []
        for idx, vc in enumerate(v_clips):
            asset = state.assets[vc.asset_id]
            if asset.has_audio and not v_track.muted:
                in_idx = asset_input_idx[str(Path(asset.path).resolve())]
                lbl = f"vaud{idx}"
                filter_parts.append(
                    f"[{in_idx}:a]atrim=start={vc.source_in_sec:.4f}:end={vc.source_out_sec:.4f},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                    f"volume={vc.volume:.3f}[{lbl}]"
                )
                v_audio_parts.append(f"[{lbl}]")
        if len(v_audio_parts) == 1:
            bgm_bus_label = v_audio_parts[0].strip("[]")
        elif len(v_audio_parts) > 1:
            filter_parts.append(f"{''.join(v_audio_parts)}concat=n={len(v_audio_parts)}:v=0:a=1[bgm_bus]")
            bgm_bus_label = "bgm_bus"

    dub_bus_label: Optional[str] = None
    if dub_clips:
        if use_premixed_dub:
            bus_wav = render_dub_bus_wav(
                dub_clips,
                total_dur_sec=total_video_dur,
                out_wav=wdir / "dub_bus.wav",
                master_dub_volume=state.audio_mix.dub_volume,
            )
            bus_idx = register_input(str(bus_wav))
            filter_parts.append(
                f"[{bus_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[dub_bus]"
            )
            dub_bus_label = "dub_bus"
        else:
            dub_parts: list[str] = []
            for idx, (dc, asset) in enumerate(dub_clips):
                in_idx = asset_input_idx[str(Path(asset.path).resolve())]
                delay_ms = max(0, int(round(dc.start_sec * 1000)))
                vol = dc.volume * state.audio_mix.dub_volume
                lbl = f"adub{idx}"
                filter_parts.append(
                    f"[{in_idx}:a]atrim=start={dc.source_in_sec:.4f}:end={dc.source_out_sec:.4f},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                    f"volume={vol:.3f},adelay={delay_ms}|{delay_ms}[{lbl}]"
                )
                dub_parts.append(f"[{lbl}]")
            if len(dub_parts) == 1:
                dub_bus_label = dub_parts[0].strip("[]")
            else:
                filter_parts.append(
                    f"{''.join(dub_parts)}amix=inputs={len(dub_parts)}:duration=longest:normalize=0[dub_bus]"
                )
                dub_bus_label = "dub_bus"

    if bgm_bus_label and dub_bus_label:
        if state.audio_mix.auto_ducking:
            thresh = state.audio_mix.duck_threshold
            ratio = state.audio_mix.duck_ratio
            filter_parts.append(
                f"[{dub_bus_label}]asplit[dub_sc][dub_mix];"
                f"[{bgm_bus_label}]apad=whole_dur={total_video_dur:.4f}[bgm_pad];"
                f"[bgm_pad][dub_sc]sidechaincompress=threshold={thresh}:ratio={ratio}:attack=40:release=350[bgm_duck];"
                f"[bgm_duck][dub_mix]amix=inputs=2:duration=first:normalize=0,"
                f"atrim=0:{total_video_dur:.4f},loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )
        else:
            filter_parts.append(
                f"[{bgm_bus_label}][{dub_bus_label}]amix=inputs=2:duration=longest:normalize=0,"
                f"atrim=0:{total_video_dur:.4f},loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )
    elif dub_bus_label:
        filter_parts.append(
            f"[{dub_bus_label}]apad=whole_dur={total_video_dur:.4f},atrim=0:{total_video_dur:.4f},"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )
    elif bgm_bus_label:
        filter_parts.append(
            f"[{bgm_bus_label}]apad=whole_dur={total_video_dur:.4f},atrim=0:{total_video_dur:.4f}[aout]"
        )
    else:
        filter_parts.append(
            f"anullsrc=channel_layout=stereo:sample_rate=44100,atrim=0:{total_video_dur:.4f}[aout]"
        )

    cmd: list[str] = []
    for fpath in input_files:
        cmd.extend(["-i", fpath])

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            f"[{current_v}]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-t",
            f"{total_video_dur:.4f}",
            str(out_file),
        ]
    )
    return cmd, wdir


def render_dub_bus_wav(
    dub_clips: list[tuple[Any, Any]],
    total_dur_sec: float,
    out_wav: str | Path,
    master_dub_volume: float = 1.0,
    sample_rate: int = 44100,
) -> Path:
    """
    Stream-mix arbitrarily many WAV dub clips (e.g. 500+ clips for a 30–120 min video)
    into a single 44.1kHz stereo PCM WAV using ~3.5MB RAM, avoiding Windows CLI length limits
    and FFmpeg N-input amix overhead.
    """
    import wave

    import numpy as np

    out_path = Path(out_wav)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    total_frames = max(int(0.2 * sample_rate), int(round(total_dur_sec * sample_rate)))
    chunk_frames = sample_rate * 10  # 10s chunks (~3.5MB float32 stereo)

    # Pre-index clip frame intervals
    indexed_clips: list[tuple[int, int, float, int, int, Path]] = []
    for dc, asset in dub_clips:
        p = Path(asset.path)
        if not p.exists():
            continue
        start_f = max(0, int(round(dc.start_sec * sample_rate)))
        src_in_f = max(0, int(round(dc.source_in_sec * sample_rate)))
        clip_len_f = max(1, int(round(dc.duration_sec * sample_rate)))
        end_f = min(total_frames, start_f + clip_len_f)
        if end_f <= start_f:
            continue
        vol = float(dc.volume) * float(master_dub_volume)
        indexed_clips.append((start_f, end_f, vol, src_in_f, clip_len_f, p))

    def _read_pcm_stereo_44k(p: Path, src_in_f: int, need_f: int) -> np.ndarray:
        with wave.open(str(p), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nframes = wf.getnframes()
            if sw != 2 or sr != sample_rate:
                raise ValueError(f"Unsupported WAV format ({sr}Hz, {sw*8}-bit) for fast bus mixer")
            seek_f = min(nframes, src_in_f)
            wf.setpos(seek_f)
            raw = wf.readframes(min(need_f, max(0, nframes - seek_f)))
        if not raw:
            return np.zeros((0, 2), dtype=np.float32)
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if ch == 1:
            arr = np.column_stack((arr, arr))
        else:
            arr = arr.reshape(-1, ch)[:, :2]
        return arr

    with wave.open(str(out_path), "wb") as out_wf:
        out_wf.setnchannels(2)
        out_wf.setsampwidth(2)
        out_wf.setframerate(sample_rate)

        for win_start in range(0, total_frames, chunk_frames):
            win_end = min(total_frames, win_start + chunk_frames)
            win_len = win_end - win_start
            buf = np.zeros((win_len, 2), dtype=np.float32)
            for start_f, end_f, vol, src_in_f, _clip_len_f, p in indexed_clips:
                if end_f <= win_start or start_f >= win_end:
                    continue
                ov_start = max(win_start, start_f)
                ov_end = min(win_end, end_f)
                ov_len = ov_end - ov_start
                read_offset = src_in_f + (ov_start - start_f)
                samples = _read_pcm_stereo_44k(p, read_offset, ov_len)
                if samples.shape[0] > 0:
                    take = min(ov_len, samples.shape[0])
                    dst_i0 = ov_start - win_start
                    buf[dst_i0 : dst_i0 + take] += samples[:take] * vol
            pcm = (np.clip(buf, -1.0, 1.0) * 32767.0).astype(np.int16)
            out_wf.writeframes(pcm.tobytes())

    return out_path


def export_project(
    state: ProjectState,
    output_path: str | Path,
    resolution: str = "1080x1920",
    fps: int = 30,
    work_dir: Optional[str | Path] = None,
    progress_cb: Optional[Callable[[str, int], None]] = None,
) -> dict[str, Any]:
    """Build and execute the FFmpeg export command, returning probe metadata."""
    if progress_cb:
        progress_cb("Đang chuẩn bị cấu trúc render FFmpeg...", 15)
    cmd, wdir = build_export_command(
        state=state,
        output_path=output_path,
        resolution=resolution,
        fps=fps,
        work_dir=work_dir,
    )
    if progress_cb:
        progress_cb("Đang render video & lồng tiếng bằng FFmpeg...", 45)
    run_ffmpeg(cmd, cwd=wdir, timeout=900)
    if progress_cb:
        progress_cb("Đang kiểm tra file xuất...", 95)
    out_file = Path(output_path).resolve()
    info = probe_media(out_file)
    info["file_size_bytes"] = out_file.stat().st_size
    if progress_cb:
        progress_cb("Xuất video hoàn tất!", 100)
    return info


def build_preview_video(state: ProjectState, output_path: str | Path) -> Path:
    """
    Fast stream-copy preview muxer (-c:v copy) combining V1 video with mixed
    A1_BGM + A2_Dub_VI (including volume, mute, and auto-ducking) so the in-app
    VideoPlayer immediately plays the Vietnamese dub in sync.
    """
    primary = state.primary_video_asset()
    if not primary or not Path(primary.path).exists():
        raise FileNotFoundError("Primary video asset not found for preview.")

    out_file = Path(output_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    bgm_track = state.get_track("A1_BGM")
    dub_track = state.get_track("A2_Dub_VI")

    input_files: list[str] = [str(Path(primary.path).resolve())]
    asset_input_idx: dict[str, int] = {input_files[0]: 0}

    def register_input(file_path: str) -> int:
        resolved = str(Path(file_path).resolve())
        if resolved not in asset_input_idx:
            asset_input_idx[resolved] = len(input_files)
            input_files.append(resolved)
        return asset_input_idx[resolved]

    bgm_clips = []
    if bgm_track and not bgm_track.muted:
        for bc in sorted(bgm_track.clips, key=lambda c: c.start_sec):
            asset = state.assets.get(bc.asset_id)
            if asset and Path(asset.path).exists():
                register_input(asset.path)
                bgm_clips.append((bc, asset))

    dub_clips = []
    if dub_track and not dub_track.muted:
        for dc in sorted(dub_track.clips, key=lambda c: c.start_sec):
            asset = state.assets.get(dc.asset_id)
            if asset and Path(asset.path).exists():
                dub_clips.append((dc, asset))

    total_dur = max(0.2, primary.duration_sec)
    use_premixed_dub = len(dub_clips) > 12
    if not use_premixed_dub:
        for _dc, asset in dub_clips:
            register_input(asset.path)
    filter_parts: list[str] = []

    bgm_bus_label: Optional[str] = None
    if bgm_clips:
        bgm_parts: list[str] = []
        for idx, (bc, asset) in enumerate(bgm_clips):
            in_idx = asset_input_idx[str(Path(asset.path).resolve())]
            delay_ms = max(0, int(round(bc.start_sec * 1000)))
            vol = bc.volume * state.audio_mix.bgm_volume
            lbl = f"pbgm{idx}"
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={bc.source_in_sec:.4f}:end={bc.source_out_sec:.4f},"
                f"asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"volume={vol:.3f},adelay={delay_ms}|{delay_ms}[{lbl}]"
            )
            bgm_parts.append(f"[{lbl}]")
        if len(bgm_parts) == 1:
            bgm_bus_label = bgm_parts[0].strip("[]")
        else:
            filter_parts.append(
                f"{''.join(bgm_parts)}amix=inputs={len(bgm_parts)}:duration=longest:normalize=0[pbgm_bus]"
            )
            bgm_bus_label = "pbgm_bus"

    dub_bus_label: Optional[str] = None
    if dub_clips:
        if use_premixed_dub:
            bus_wav = render_dub_bus_wav(
                dub_clips,
                total_dur_sec=total_dur,
                out_wav=out_file.with_suffix(".dub_bus.wav"),
                master_dub_volume=state.audio_mix.dub_volume,
            )
            bus_idx = register_input(str(bus_wav))
            filter_parts.append(
                f"[{bus_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[pdub_bus]"
            )
            dub_bus_label = "pdub_bus"
        else:
            dub_parts: list[str] = []
            for idx, (dc, asset) in enumerate(dub_clips):
                in_idx = asset_input_idx[str(Path(asset.path).resolve())]
                delay_ms = max(0, int(round(dc.start_sec * 1000)))
                vol = dc.volume * state.audio_mix.dub_volume
                lbl = f"pdub{idx}"
                filter_parts.append(
                    f"[{in_idx}:a]atrim=start={dc.source_in_sec:.4f}:end={dc.source_out_sec:.4f},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                    f"volume={vol:.3f},adelay={delay_ms}|{delay_ms}[{lbl}]"
                )
                dub_parts.append(f"[{lbl}]")
            if len(dub_parts) == 1:
                dub_bus_label = dub_parts[0].strip("[]")
            else:
                filter_parts.append(
                    f"{''.join(dub_parts)}amix=inputs={len(dub_parts)}:duration=longest:normalize=0[pdub_bus]"
                )
                dub_bus_label = "pdub_bus"

    if bgm_bus_label and dub_bus_label:
        if state.audio_mix.auto_ducking:
            thresh = state.audio_mix.duck_threshold
            ratio = state.audio_mix.duck_ratio
            filter_parts.append(
                f"[{dub_bus_label}]asplit[pdub_sc][pdub_mix];"
                f"[{bgm_bus_label}]apad=whole_dur={total_dur:.4f}[pbgm_pad];"
                f"[pbgm_pad][pdub_sc]sidechaincompress=threshold={thresh}:ratio={ratio}:attack=40:release=350[pbgm_duck];"
                f"[pbgm_duck][pdub_mix]amix=inputs=2:duration=first:normalize=0,"
                f"atrim=0:{total_dur:.4f},loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )
        else:
            filter_parts.append(
                f"[{bgm_bus_label}][{dub_bus_label}]amix=inputs=2:duration=longest:normalize=0,"
                f"atrim=0:{total_dur:.4f},loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )
    elif dub_bus_label:
        filter_parts.append(
            f"[{dub_bus_label}]apad=whole_dur={total_dur:.4f},atrim=0:{total_dur:.4f},"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )
    elif bgm_bus_label:
        filter_parts.append(
            f"[{bgm_bus_label}]apad=whole_dur={total_dur:.4f},atrim=0:{total_dur:.4f}[aout]"
        )
    else:
        filter_parts.append(
            f"anullsrc=channel_layout=stereo:sample_rate=44100,atrim=0:{total_dur:.4f}[aout]"
        )

    cmd: list[str] = []
    for fpath in input_files:
        cmd.extend(["-i", fpath])
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            "-t",
            f"{total_dur:.4f}",
            str(out_file),
        ]
    )
    run_ffmpeg(cmd, timeout=180)
    return out_file
