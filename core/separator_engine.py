"""Vocal / BGM separation engine with audio-separator, demucs, and FFmpeg fallbacks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil
import sys
from typing import Optional

from core.ffmpeg_engine import extract_audio, run_ffmpeg, run_subprocess


@dataclass
class SeparationResult:
    """Paths to separated instrumental BGM and vocal stems."""

    bgm_path: Path
    vocals_path: Optional[Path]
    backend: str


class SeparatorEngine:
    """Separates background music from speech using the best available backend."""

    def separate(self, media_path: str | Path, output_dir: str | Path) -> SeparationResult:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        src_wav = out_dir / "source_44k.wav"
        extract_audio(media_path, src_wav, sample_rate=44100, channels=2)

        bgm_out = out_dir / "bgm.wav"
        vocals_out = out_dir / "vocals.wav"

        # Tier 1: python-audio-separator (if installed in optional env)
        try:
            from audio_separator.separator import Separator  # type: ignore

            sep = Separator(output_dir=str(out_dir), output_format="WAV")
            sep.load_model()
            files = sep.separate(str(src_wav))
            inst_file = next((Path(f) for f in files if "instrumental" in str(f).lower() or "no_vocals" in str(f).lower()), None)
            voc_file = next((Path(f) for f in files if "vocals" in str(f).lower() and "no_vocals" not in str(f).lower()), None)
            if inst_file and inst_file.exists():
                shutil.move(str(inst_file), str(bgm_out))
                if voc_file and voc_file.exists():
                    shutil.move(str(voc_file), str(vocals_out))
                return SeparationResult(
                    bgm_path=bgm_out,
                    vocals_path=vocals_out if vocals_out.exists() else None,
                    backend="audio-separator",
                )
        except Exception:
            pass

        # Tier 2: demucs CLI fallback (if installed)
        if shutil.which("demucs") or (Path(sys.executable).parent / "demucs.exe").exists():
            demucs_dir = out_dir / "demucs_tmp"
            res = run_subprocess(
                [sys.executable, "-m", "demucs", "--two-stems=vocals", "-o", str(demucs_dir), str(src_wav)],
                timeout=600,
            )
            if res.returncode == 0:
                no_vocals = list(demucs_dir.rglob("no_vocals.wav"))
                vocs = list(demucs_dir.rglob("vocals.wav"))
                if no_vocals:
                    shutil.copy2(no_vocals[0], bgm_out)
                    if vocs:
                        shutil.copy2(vocs[0], vocals_out)
                    return SeparationResult(
                        bgm_path=bgm_out,
                        vocals_path=vocals_out if vocals_out.exists() else None,
                        backend="demucs",
                    )

        # Tier 3: Zero-crash FFmpeg center-vocal attenuation fallback (CPU-friendly)
        # Attenuates centered voice while preserving stereo music & low/high ambience
        try:
            run_ffmpeg(
                [
                    "-i",
                    str(src_wav),
                    "-af",
                    "pan=stereo|c0=0.8*c0-0.65*c1|c1=0.8*c1-0.65*c0,lowpass=f=14000,highpass=f=60",
                    str(bgm_out),
                ]
            )
            shutil.copy2(src_wav, vocals_out)
            return SeparationResult(
                bgm_path=bgm_out,
                vocals_path=vocals_out,
                backend="ffmpeg-center-cancel-fallback",
            )
        except Exception:
            shutil.copy2(src_wav, bgm_out)
            return SeparationResult(
                bgm_path=bgm_out,
                vocals_path=None,
                backend="ffmpeg-copy-fallback",
            )
