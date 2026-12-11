# VietDub Studio — Execution Run Log

## Phase 0 — Setup & Open-Source Integration
- **Status:** COMPLETED
- **Environment Verified:**
  - OS: Windows 11 x64
  - GPU: NVIDIA GeForce RTX 3060 Laptop GPU (6144 MiB)
  - FFmpeg / FFprobe: `9.0.1-essentials_build-www.gyan.dev` (filters verified: `ass`, `subtitles`, `boxblur`, `delogo`, `atempo`, `sidechaincompress`, `amix`, `loudnorm`)
  - Python Virtual Environment: `.venv` (CPython `3.12.15` via `uv`)
  - `libmpv-2.dll`: Not installed globally on PATH; `ui/video_player.py` will auto-detect `bin/libmpv-2.dll` or fallback cleanly to `PySide6.QtMultimedia.QMediaPlayer`.
- **Governance & Docs Created:**
  - `.antigravity/skills/capcut-pyside6-timeline/SKILL.md`
  - `.antigravity/skills/vn-douyin-dubbing-pipeline/SKILL.md`
  - `.antigravity/skills/gemini-hydrogen-video-agent/SKILL.md`
  - `.antigravity/skills/windows-ffmpeg-packaging/SKILL.md`
  - `docs/spec.md`
  - `docs/plan.md`
- **Project Config & Scaffold Created:**
  - `.gitignore`, `.env.example`, `pyproject.toml`, `requirements.txt`, `requirements-optional.txt`
  - Directories: `core/`, `ai/`, `ui/`, `tests/`, `third_party/`, `assets/fonts/`, `bin/`, `workspace/cache/`, `workspace/exports/`, `logs/`
- **Core Packages Installed in `.venv`:**
  - `PySide6==6.12.1`, `PySide6-Fluent-Widgets==1.11.3`, `pydantic==2.14.4`, `google-genai==3.7.0`, `python-dotenv==1.2.4`, `edge-tts==7.4.2`, `faster-whisper==1.2.1`, `python-mpv==1.0.8`, `Pillow==13.0.0`, `pytest==9.2.0`
  - Smoke import verification: `Imports OK: 6.12.1 2.14.4`
- **Open-Source Clones (`third_party/` with `GIT_LFS_SKIP_SMUDGE=1`):**
  - `third_party/VideoLingo` (`https://github.com/Huanshere/VideoLingo.git`) — Cloned & inspected (`_5_split_sub.py`, `_6_gen_sub.py`, `_10_gen_audio.py`, `_11_merge_audio.py`).
  - `third_party/VieNeu-TTS` (`https://github.com/pnnbao97/VieNeu-TTS.git`) — Cloned & inspected (`Vieneu` v3 Turbo 48kHz SDK & preset voices).
  - `video-subtitle-remover` — Deferred to optional GPU plugin hook (`core/vsr_hook.py`) per plan so CPU/default environment stays lightweight.
- **Fonts Copied to `assets/fonts/`:**
  - `arialbd.ttf`, `segoeui.ttf`, `segoeuib.ttf` (full Vietnamese Unicode diacritics support).

---

## Phase 1 — Core State & Media/Dubbing Engine
- **Status:** COMPLETED
- **Files Created:**
  - `core/__init__.py`
  - `core/state.py` (Pydantic v2 `ProjectState`, OTIO `to_otio_dict`/`from_otio_dict`, 4-track layout)
  - `core/controller.py` (`ProjectController` with `QRecursiveMutex`, Undo/Redo up to 50 steps, atomic `snapshot`/`restore_snapshot`, Qt signals)
  - `core/ffmpeg_engine.py` (`CREATE_NO_WINDOW`, UTF-8, `probe_media`, `extract_audio`, `extract_keyframes`, `time_stretch_audio`, UTF-8 BOM `.ass` generator, `build_export_command` & `export_project`)
  - `core/asr_engine.py` (`faster-whisper` CUDA/CPU `int8` + VideoLingo-inspired `split_words_smartly`)
  - `core/separator_engine.py` (3-tier separation: `audio-separator` -> `demucs` -> FFmpeg center-cancel fallback)
  - `core/tts_engine.py` (`edge-tts` default + `third_party/VieNeu-TTS` adapter)
  - `core/vsr_hook.py` (optional GPU hook for `video-subtitle-remover`)
  - `core/dubbing_pipeline.py` (end-to-end orchestrator + CLI `--mock-dub` entry point)
  - `tests/test_state_and_controller.py`, `tests/test_ffmpeg_engine.py`, `tests/test_dubbing_pipeline.py`
- **Verification:**
  - `.venv\Scripts\pytest.exe tests/test_state_and_controller.py tests/test_ffmpeg_engine.py tests/test_dubbing_pipeline.py -v` -> **8 passed in 6.70s**
  - Verified real FFmpeg export inside Vietnamese-diacritic directory (`Thư mục Tiếng Việt\kết quả xuất.mp4`) with `BlurBox`, UTF-8 `.ass` burn-in, `atempo`, and `sidechaincompress` ducking.

---
## Phase 2 — CapCut Desktop UI & Multi-Track Timeline
- **Status:** COMPLETED
- **Files Created:**
  - `ui/__init__.py`
  - `ui/theme.py` (CapCut Dark Mode palette & PySide6-Fluent-Widgets Dark theme)
  - `ui/video_player.py` (`libmpv-2.dll` auto-detection with `QMediaPlayer` fallback, transport bar, 9:16 / 16:9 toggle)
  - `ui/timeline_widget.py` (60fps `QGraphicsView`/`QGraphicsScene`, sticky `V1/A1/A2/T1` track headers with Mute/Lock, snap-to-playhead/clips, trim handles, Razor split, zoom slider)
  - `ui/media_panel.py` (Drag-and-drop `.mp4` Media Bin + contextual Inspector for clips, subtitles, blur boxes, audio mix, Edge-TTS/VieNeu-TTS selector)
  - `ui/main_window.py` (4-pane splitter layout, shortcuts `Space`/`Ctrl+Z`/`Ctrl+Y`/`Ctrl+B`/`Del`/`Ctrl+I`/`Ctrl+E`, `QThreadPool` `WorkerRunnable`)
- **Verification:** Verified offscreen instantiation & full UI/Timeline synchronization in `tests/test_ui_and_e2e.py`.

---

## Phase 3 — Gemini 4 Hydrogen Agent & AI Chatbox
- **Status:** COMPLETED
- **Model Verification:** Probed Google GenAI Developer API (`client.models.list()`) and verified official model ID **`gemini-4-hydrogen`** (supports multi-turn Function Calling; `"hydrogen"` alias automatically normalized to `gemini-4-hydrogen`). Configured local `.env` (gitignored).
- **Files Created:**
  - `ai/__init__.py`
  - `ai/prompts.py` (Vietnamese AI Director system prompt, syllable-budget Douyin localization prompt, hardsub box detection prompt)
  - `ai/editor_tools.py` (All 8 Function Calling tools with Pydantic v2 validation + `types.Tool` declarations)
  - `ai/gemini_agent.py` (`GeminiVideoAgent` using `google.genai.Client`, `gemini-4-hydrogen` default, keyframes multimodal support, max-12-turn loop, atomic `snapshot`/`restore_snapshot` rollback, Qt signals)
  - `ui/chat_panel.py` (`ChatPanel` with `gemini-4-hydrogen` badge, `.env` API Settings dialog, 4 Quick Actions, collapsible `ToolCardWidget`)
  - `main.py` (Application entry point)
  - `tests/test_gemini_agent.py`
- **Verification:**
  - `.venv\Scripts\pytest.exe tests/test_gemini_agent.py -v` -> **4 passed in 5.53s**
  - Live API smoke test with `gemini-4-hydrogen` 2-turn function calling passed.

---

## Phase 4 — Hardening, Windows Launcher & Full E2E Verification
- **Status:** COMPLETED
- **Files Created:**
  - `run_windows.bat` (UTF-8 `chcp 65001`, `PYTHONUTF8=1`, `.venv` check, `.env` bootstrap, launches `main.py`)
  - `README.md` (Vietnamese quickstart & optional GPU plugin guide)
  - `tests/test_ui_and_e2e.py` (End-to-end 4-pane UI + mock dubbing + timeline split/undo/redo + ChatPanel tool cards + 1080x1920 FFmpeg export + `ffprobe` & OTIO verification)
- **Full Test Suite Verification:**
  - `$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\pytest.exe tests/ -v` -> **13 passed in 15.38s** (0 failures, 0 skipped).
