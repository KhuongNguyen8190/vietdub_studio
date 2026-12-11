---
name: windows-ffmpeg-packaging
description: Windows 11 compatibility rules for FFmpeg subprocesses, UTF-8/diacritic paths, ASS subtitle filter escaping, CREATE_NO_WINDOW, libmpv-2.dll discovery with QMediaPlayer fallback, cache hygiene, and venv launching.
---

# Windows FFmpeg & Desktop Packaging Skill

## 1. Subprocess Execution Rules on Windows 11
- **Never use `shell=True`** when invoking `ffmpeg`, `ffprobe`, or `demucs`. Always pass an explicit `list[str]` of arguments.
- **Suppress Flashing Console Windows:**
  ```python
  CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
  subprocess.run(
      cmd,
      cwd=str(cwd) if cwd else None,
      capture_output=True,
      text=True,
      encoding="utf-8",
      errors="replace",
      creationflags=CREATE_NO_WINDOW,
      check=False,
  )
  ```
- **Force UTF-8 Everywhere:** Set `PYTHONUTF8=1` in `run_windows.bat` and always open JSON/ASS/SRT/log files with explicit `encoding="utf-8"` (or `"utf-8-sig"` for `.ass`).

## 2. Windows Path & FFmpeg `ass=` Filter Escaping (Critical Trap!)
- On Windows, paths look like `C:\Users\Tên Tiếng Việt\Desktop\sub.ass`.
- FFmpeg's `libavfilter` treats `:` as an option separator and `\` as an escape character inside `-vf` / `-filter_complex`. Passing `ass=C:\foo\sub.ass` WILL FAIL with `Unable to parse option value`!
- **Dual-Defense Strategy (Both Required):**
  1. **ASCII Workspace Cache:** Copy or write intermediate `.ass` and temp audio files inside `workspace/cache/<project_id>/` with safe ASCII filenames (`subtitles.ass`, `dub_001.wav`).
  2. **Working-Directory Relative Filter Path:** When running FFmpeg export, set `cwd=str(work_dir)` and pass `ass=subtitles.ass` (and `fontsdir=fonts` if local fonts are copied/linked, or escaped absolute path) so there is NO drive letter colon in the filtergraph string!
  3. **`escape_ffmpeg_filter_path(path)` Helper:** Whenever an absolute path must appear in a filter string:
     - Normalize slashes: `p = str(Path(path).resolve()).replace("\\", "/")`
     - Escape colons and single quotes: `p = p.replace(":", "\\:").replace("'", "\\'")`
     - Example: `C:\a b\sub.ass` -> `C\:/a b/sub.ass` wrapped in single quotes `'C\:/a b/sub.ass'`.

## 3. Video Player (`libmpv-2.dll`) Auto-Detection & Fallback
- `python-mpv` requires `libmpv-2.dll` (or `mpv-2.dll`) on Windows. Many Windows machines do not have it installed globally.
- **Zero-Crash Startup Sequence (`ui/video_player.py`):**
  1. Check `<project_root>/bin/` for `libmpv-2.dll` or `mpv-2.dll`; if found, prepend `<project_root>/bin` to `os.environ["PATH"]` and call `os.add_dll_directory(...)` (Python 3.8+ Windows DLL loading rule!) BEFORE `import mpv`.
  2. Try importing `mpv` and creating `mpv.MPV(wid=str(int(self.winId())), ...)`.
  3. On `OSError`, `ImportError`, or `Exception`, log a clean info message and instantiate `PySide6.QtMultimedia.QMediaPlayer` + `QAudioOutput` + `QVideoWidget` as the seamless fallback backend.

## 4. Workspace Cache Hygiene
- Store all transient artifacts (extracted WAVs, separated stems, TTS segment files, keyframe JPEGs, generated `.ass`) under `workspace/cache/<project_id>/`.
- Use deterministic or UUID-prefixed ASCII names (`asr_16k.wav`, `bgm.wav`, `dub_seg_000.wav`, `export_sub.ass`).
- Provide a helper to clean stale temp files before re-running dubbing or export, while never deleting the user's original source `.mp4` or final exported `.mp4`.

## 5. `uv` Virtual Environment & `run_windows.bat` Checklist
- Create `.venv` pinned to Python 3.12 (`uv venv --python 3.12 .venv`) because prebuilt wheels for `PySide6`, `faster-whisper`, and audio libraries are guaranteed on 3.12 (whereas experimental Python 3.15 RC often lacks binary wheels).
- In `run_windows.bat`:
  - `chcp 65001 >nul`
  - `set PYTHONUTF8=1`
  - Check `.venv\Scripts\python.exe` exists; if missing, print clear `uv` setup commands and pause.
  - Ensure `.env` exists (copy `.env.example` if missing) before launching `main.py`.
