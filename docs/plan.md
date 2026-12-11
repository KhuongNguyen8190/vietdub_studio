# VietDub Studio — Implementation Plan (5 Phases & File Scope Isolation)

## 1. File Scope Isolation Rules

To prevent cross-module overwrites and keep dependencies strictly layered (`ui` -> `ai`/`core`, `ai` -> `core`, `core` has zero dependency on `ui` or `ai`), each subsystem owns an isolated directory:

| Subsystem | Owned Directory / Files | Allowed Imports | Forbidden Imports |
|---|---|---|---|
| **Governance & Docs** | `.antigravity/skills/*`, `docs/*`, `logs/*` | N/A | N/A |
| **Core Engine** | `core/*.py` | Stdlib, `pydantic`, `PySide6.QtCore` (only in `controller.py`), `faster_whisper`, `edge_tts`, `third_party/*` | `ui.*`, `ai.*` |
| **AI Agent & Tools** | `ai/*.py` | Stdlib, `pydantic`, `google.genai`, `PySide6.QtCore`, `core.*` | `ui.*` |
| **Desktop UI** | `ui/*.py`, `main.py` | `PySide6`, `qfluentwidgets`, `mpv`, `core.*`, `ai.*` | Direct `subprocess` FFmpeg calls (must delegate to `core.ffmpeg_engine` / `ProjectController`) |
| **Verification** | `tests/*.py` | `pytest`, `core.*`, `ai.*`, `ui.*` | Network calls in unit tests (mock Gemini/Edge-TTS where needed; use real FFmpeg on synthetic media) |

---

## 2. Phase Breakdown

### Phase 0 — Setup & Open-Source Integration
- **Deliverables:**
  - Workspace directories: `core/`, `ai/`, `ui/`, `tests/`, `third_party/`, `assets/fonts/`, `bin/`, `workspace/cache/`, `logs/`.
  - `.gitignore`, `.env.example`, `pyproject.toml`, `requirements.txt`, `requirements-optional.txt`.
  - Isolated Python 3.12 virtual environment `.venv` created via `uv venv --python 3.12 .venv`.
  - Core dependencies installed and import-verified (`PySide6-Fluent-Widgets`, `PySide6`, `pydantic`, `google-genai`, `python-dotenv`, `edge-tts`, `faster-whisper`, `python-mpv`, `pytest`, `Pillow`).
  - Open-source repositories cloned into `third_party/` with `GIT_LFS_SKIP_SMUDGE=1`:
    - `third_party/VideoLingo` (`https://github.com/Huanshere/VideoLingo.git`)
    - `third_party/VieNeu-TTS` (`https://github.com/pnnbao97/VieNeu-TTS.git`)
    - Optional `third_party/video-subtitle-remover` (logged gracefully if skipped/deferred).
  - Vietnamese-compatible fonts copied/stored into `assets/fonts/`.
- **Verification:** Import smoke check in `.venv`, FFmpeg/ffprobe availability check, `logs/run_log.md` entry.

### Phase 1 — Core State & Media/Dubbing Engine
- **Deliverables:**
  - `core/state.py` (Pydantic v2 + OTIO-compatible `to_otio_dict`/`from_otio_dict` + JSON load/save).
  - `core/controller.py` (`ProjectController` + Undo/Redo + atomic `snapshot`/`restore_snapshot` + Qt Signals).
  - `core/ffmpeg_engine.py` (Windows-safe `CREATE_NO_WINDOW`, `probe_media`, `extract_audio`, `extract_keyframes`, `time_stretch_audio` with `atempo`/`apad`, UTF-8 BOM `.ass` generator, `build_export_command` with `BlurBox`, `sidechaincompress` ducking, `loudnorm`, `ass=` relative/escaped burn-in).
  - `core/asr_engine.py` (`faster-whisper` CUDA/CPU `int8` + VideoLingo-inspired smart clause splitting).
  - `core/separator_engine.py` (`audio-separator` -> `demucs` -> FFmpeg fallback chain).
  - `core/tts_engine.py` (`edge-tts` default + `third_party/VieNeu-TTS` adapter).
  - `core/vsr_hook.py` (optional GPU hook for `video-subtitle-remover`).
  - `core/dubbing_pipeline.py` (end-to-end orchestrator + CLI `--mock-dub` entry point).
- **Verification:** `pytest tests/test_state_and_controller.py tests/test_ffmpeg_engine.py tests/test_dubbing_pipeline.py -v` + real FFmpeg render of synthetic `.mp4` with Vietnamese diacritics `.ass` + `BlurBox` + audio ducking verified via `ffprobe`.

### Phase 2 — CapCut Desktop UI & Multi-Track Timeline
- **Deliverables:**
  - `ui/theme.py` (CapCut Dark mode palette + Fluent theme setup).
  - `ui/video_player.py` (`libmpv-2.dll` auto-detect + `QMediaPlayer` fallback + Transport bar + 9:16/16:9 toggle).
  - `ui/timeline_widget.py` (60fps `QGraphicsView` + sticky `V1/A1/A2/T1` headers + Mute/Lock + snap-to-grid/playhead/clip + trim handles + Razor split `Ctrl+B` + zoom slider).
  - `ui/media_panel.py` (Drag-and-drop Media Bin + contextual Inspector for clips, subtitles, blur boxes, audio mix, TTS voice/engine).
  - `ui/main_window.py` (4-pane splitter layout, top action bar, global shortcuts, `QThreadPool` async workers).
- **Verification:** Offscreen Qt tests verifying `MainWindow`, `TimelineWidget`, `VideoPlayerWidget`, `MediaPanel`, import, split, trim, undo/redo synchronization.

### Phase 3 — Gemini Hydrogen Agent & Chatbox
- **Deliverables:**
  - `ai/prompts.py` (Agent system prompt, Douyin Vietnamese localization prompt, hardsub box detection prompt).
  - `ai/editor_tools.py` (All 8 Function Calling tools with Pydantic validation + `types.Tool` declarations).
  - `ai/gemini_agent.py` (`google.genai.Client`, `GEMINI_MODEL=hydrogen` default, File API + keyframe fallback, max-12-turn tool loop, snapshot rollback, Qt signals).
  - `ui/chat_panel.py` (Model badge, `.env` Settings dialog, Quick Actions, collapsible Tool Execution Cards, threaded execution).
  - `main.py` (Application entry point loading `.env`, applying theme, launching `MainWindow`).
- **Verification:** `pytest tests/test_gemini_agent.py -v` testing all 8 tools, mocked multi-turn Gemini tool loop, rollback on failure, and `ChatPanel` tool-card rendering.

### Phase 4 — Hardening, E2E Test & Windows Launch Script
- **Deliverables:**
  - `run_windows.bat` (UTF-8 console, `.venv` check, `.env` bootstrap, app launch).
  - `README.md` (Vietnamese setup & usage guide).
  - `tests/test_ui_and_e2e.py` (Full E2E test: synthetic `.mp4` -> import -> mock dubbing -> timeline split & trim -> subtitle edit -> blur box -> audio mix -> FFmpeg export -> `ffprobe` & OTIO verification).
- **Verification:** Full test suite `$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\pytest.exe tests/ -v` passes 100%, final summary logged in `logs/run_log.md`.

---

## 3. `logs/run_log.md` Protocol
After completing each phase, append a structured section to `logs/run_log.md`:
- Timestamp & Phase name
- Files created / modified
- Commands & tests executed with exact pass/fail counts
- Environment notes, fallback activations, or resolved issues
