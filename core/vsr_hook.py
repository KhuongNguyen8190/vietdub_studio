"""Optional GPU plugin hook for YaoFANGUK/video-subtitle-remover."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from core.ffmpeg_engine import PROJECT_ROOT, run_subprocess

VSR_DIR = PROJECT_ROOT / "third_party" / "video-subtitle-remover"


def is_vsr_available() -> bool:
    """Return True if video-subtitle-remover is cloned and CUDA torch is available."""
    main_py = VSR_DIR / "backend" / "main.py"
    if not main_py.exists():
        return False
    try:
        import torch  # type: ignore

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def remove_hardsub_with_vsr(video_path: str | Path, output_path: str | Path) -> Path:
    """
    Invoke third_party/video-subtitle-remover if available; otherwise raise a clear error
    so callers can fall back cleanly to FFmpeg boxblur/delogo.
    """
    if not is_vsr_available():
        raise RuntimeError(
            "Plugin AI Video-Subtitle-Remover (VSR) chưa được cài đặt hoặc thiếu GPU CUDA. "
            "Hệ thống sẽ sử dụng chế độ FFmpeg boxblur/delogo."
        )

    main_py = VSR_DIR / "backend" / "main.py"
    res: subprocess.CompletedProcess[str] = run_subprocess(
        [sys.executable, str(main_py), "--input", str(video_path), "--output", str(output_path)],
        cwd=VSR_DIR,
        timeout=900,
    )
    out = Path(output_path)
    if res.returncode != 0 or not out.exists():
        raise RuntimeError(f"VSR execution failed: {res.stderr[-500:]}")
    return out
