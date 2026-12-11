---
name: gemini-hydrogen-video-agent
description: Architecture and strict contracts for integrating Google GenAI SDK (Gemini Hydrogen) with multimodal video inspection, multi-turn function calling, Qt UI signal streaming, and atomic ProjectState rollback.
---

# Gemini Hydrogen Video Agent Skill

## 1. SDK Initialization & Model Configuration
- Always use the official **`google-genai`** SDK (`from google import genai; from google.genai import types`). Never use the deprecated `google-generativeai` package.
- Read configuration strictly from environment variables (loaded via `python-dotenv` from `.env`):
  - `GEMINI_API_KEY`: API key for Google AI Studio.
  - `GEMINI_MODEL`: Defaults to `"gemini-4-hydrogen"` (official model ID for Gemini 4 Hydrogen), and can be overridden cleanly in `.env` or UI Settings to any supported Gemini model ID (e.g., `gemini-4-hydrogen`, `gemini-2.5-flash`, `gemini-2.5-pro`). If `"hydrogen"` is entered, normalize it to `"gemini-4-hydrogen"`.
- **Pre-flight Validation:** Before starting a network call, check if `GEMINI_API_KEY` is non-empty. If missing, emit `agent_error` with a clear Vietnamese setup instruction and DO NOT crash or hang the UI.

## 2. Multimodal Video Ingestion Strategy
1. **Primary Mode (Gemini File API):**
   - Upload the active `V1_Video` source `.mp4` via `client.files.upload(file=video_path)`.
   - Poll `client.files.get(name=uploaded.name)` until `state.name == "ACTIVE"` (with 120s timeout and exponential/2s backoff, checking cancellation flag).
   - Always delete remote file in a `finally:` block (`client.files.delete(name=uploaded.name)`) after the turn completes if transient, or cache file URI per project session.
2. **Fast / Offline-Safe Fallback (Keyframes + Transcript):**
   - If the video is very large or File API upload fails/times out, extract up to 8–12 keyframes (`fps=0.5`, width `512px`) via `core/ffmpeg_engine.py` + `faster-whisper` transcript and attach them as `types.Part.from_bytes(data=..., mime_type="image/jpeg")`.

## 3. Multi-Turn Function Calling Agentic Loop
- **Strict Loop Bound:** `MAX_TOOL_TURNS = 12` to prevent infinite tool-calling loops.
- **Declaration & Validation:**
  - Declare all 8 `EditorTools` with explicit JSON schemas (types, descriptions, enums, defaults).
  - Validate every incoming `function_call.args` dict with Pydantic models inside `ai/editor_tools.py` BEFORE mutating `ProjectController`.
- **Atomic Batch Rollback:**
  - Before executing a model turn's batch of tool calls, capture `snap = controller.snapshot()`.
  - If a fatal/unrecoverable tool error occurs mid-batch (or user cancels), offer clean rollback via `controller.restore_snapshot(snap)` and report the exact failing tool + error back to the model/user.
- **Tool Execution Signals (UI Responsiveness):**
  - Run the entire `GeminiVideoAgent.run_prompt(...)` inside a background worker (`QRunnable` / `QThread`).
  - Emit Qt Signals on every lifecycle event so `ui/chat_panel.py` renders live collapsible tool cards:
    - `thinking_started(str status)`
    - `tool_call_started(str tool_name, dict args)`
    - `tool_call_finished(str tool_name, dict result, float elapsed_sec)`
    - `assistant_message(str text)`
    - `agent_error(str error_msg)`
    - `run_finished()`

## 4. Hardsub Normalized Coordinate Contract
- When asking Gemini Hydrogen to locate burned-in Chinese/English hardsubs (`detect_and_mask_hardsub`):
  - Prompt the model to return JSON bounding boxes in **normalized `[0.0 .. 1.0]` coordinates**:
    `{"x": 0.05, "y": 0.78, "width": 0.90, "height": 0.14, "start_sec": 0.0, "end_sec": null}`
  - Clamp all values to `[0.0, 1.0]` and ensure `width >= 0.02`, `height >= 0.02`.
  - Convert to pixels only inside `core/ffmpeg_engine.py` using actual frame `video_width` and `video_height` (`px_x = int(x * w)`, `px_w = max(8, int(width * w))`, ensuring box stays within `[0, w]` and `[0, h]`).
  - If Gemini is unavailable or no box is detected, fallback to a safe configurable bottom-band heuristic (`x=0.05, y=0.80, width=0.90, height=0.14`) only when explicitly requested via `custom_box` or fallback mode.

## 5. Anti-Patterns to Avoid
1. Letting Gemini invent file paths outside `workspace/` or read arbitrary OS paths -> restrict `export_final_video` and media operations safely.
2. Mutating `ProjectState` from a background thread without thread-safe Qt Signal/Slot marshaling or lock -> wrap `ProjectController` mutations with a `QRecursiveMutex` or marshal via `QMetaObject.invokeMethod(..., Qt.BlockingQueuedConnection)` when updating Qt-bound state.
3. Passing raw Python exceptions back to the chat UI -> always return structured `{"ok": False, "error": "..."}` dicts to Gemini and human-readable Vietnamese messages to the user.
