# VietDub Studio — Technical Specification & API Contracts

**Target Platform:** Windows 11 (x64, CPU `int8` & NVIDIA CUDA supported)  
**Runtime Stack:** Python 3.12 (`uv` `.venv`), PySide6 + PySide6-Fluent-Widgets, FFmpeg, faster-whisper, edge-tts / VieNeu-TTS, Google GenAI SDK (`gemini-4-hydrogen` / configurable `GEMINI_MODEL`).

---

## 1. High-Level State-Driven Architecture

All manual timeline edits, inspector updates, and Gemini Hydrogen tool calls pass through a single thread-safe **`ProjectController`** that owns the authoritative **`ProjectState`** (Pydantic v2, OpenTimelineIO-compatible) and maintains an Undo/Redo stack (`Ctrl+Z` / `Ctrl+Y`).

```mermaid
flowchart LR
    subgraph UI["PySide6 CapCut Desktop UI"]
        MB["Media Bin & Inspector"]
        VP["Video Player (mpv / QMediaPlayer)"]
        TL["Multi-Track Timeline (QGraphicsView)"]
        CP["Gemini Hydrogen Chatbox"]
    end

    CTRL["ProjectController (Single Source of Truth + Undo/Redo + Qt Signals)"]
    STATE[("ProjectState (Pydantic v2 / OTIO-Compatible)")]

    subgraph CORE["Core Media & Dubbing Engine (QThreadPool Workers)"]
        FF["FFmpegEngine (probe, cut, atempo, ducking, blur, burn .ass)"]
        ASR["ASREngine (faster-whisper + VideoLingo smart split)"]
        SEP["SeparatorEngine (audio-separator / demucs / FFmpeg fallback)"]
        TTS["TTSEngine (Edge-TTS / VieNeu-TTS)"]
        PIPE["DubbingPipeline"]
    end

    subgraph AI["AI Orchestrator"]
        AGENT["GeminiVideoAgent (google-genai SDK)"]
        TOOLS["EditorTools (8 Function Calling Contracts)"]
    end

    MB <-->|signals / mutations| CTRL
    TL <-->|signals / mutations| CTRL
    VP <-->|playhead sync| CTRL
    CP -->|user prompt| AGENT
    AGENT -->|tool calls| TOOLS
    TOOLS -->|validated mutations| CTRL
    CTRL <--> STATE
    TOOLS -->|async media jobs| PIPE
    TOOLS -->|export / probe| FF
    PIPE --> ASR
    PIPE --> SEP
    PIPE --> TTS
    PIPE --> FF
```

---

## 2. Data Model Schema (`core/state.py`, OTIO-Compatible)

Every entity is validated with **Pydantic v2** and maps cleanly to **OpenTimelineIO (`Timeline.1 -> Stack.1 -> Track.1 -> Clip.2 / Gap.1`)** via `ProjectState.to_otio_dict()` and `ProjectState.from_otio_dict()`.

### 2.1 Enumerations & Sub-Models

| Model | Fields & Types | Notes / Constraints |
|---|---|---|
| `TrackType` | `"VIDEO"`, `"AUDIO_BGM"`, `"AUDIO_DUB"`, `"SUBTITLE"` | Maps to OTIO `"Video"` or `"Audio"` / custom metadata |
| `MediaAsset` | `id: str`, `path: str`, `filename: str`, `duration_sec: float`, `width: int`, `height: int`, `fps: float = 30.0`, `has_audio: bool = True` | Imported source `.mp4` or generated `.wav`/`.mp3` |
| `Clip` | `id: str`, `asset_id: str`, `name: str`, `start_sec: float >= 0`, `duration_sec: float > 0`, `source_in_sec: float >= 0`, `source_out_sec: float > source_in_sec`, `volume: float = 1.0`, `speed: float = 1.0`, `metadata: dict[str, Any]` | Computed property `end_sec = start_sec + duration_sec` |
| `SubtitleStyle` | `font_name: str = "Arial"`, `font_size: int = 56`, `primary_color: str = "#FFFFFF"`, `outline_color: str = "#000000"`, `outline_width: float = 4.0`, `position: Literal["bottom", "middle", "top"] = "bottom"`, `margin_v: int = 260`, `bold: bool = True` | `PlayResX=1080, PlayResY=1920` reference |
| `SubtitleSegment` | `id: str`, `start_sec: float >= 0`, `end_sec: float > start_sec`, `source_text: str = ""`, `vi_text: str`, `tts_audio_path: Optional[str] = None`, `style: SubtitleStyle` | Rendered on `T1_Subtitle` and burned into `.ass` |
| `BlurBox` | `id: str`, `x: float [0..1]`, `y: float [0..1]`, `width: float [0..1]`, `height: float [0..1]`, `start_sec: float = 0.0`, `end_sec: Optional[float] = None`, `mode: Literal["blur", "delogo"] = "blur"`, `strength: int = 18` | Normalized coordinates `[0..1]` relative to video frame |
| `AudioMixConfig` | `bgm_volume: float = 0.35`, `dub_volume: float = 1.0`, `auto_ducking: bool = True`, `duck_threshold: float = 0.03`, `duck_ratio: float = 6.0` | Controls FFmpeg mix & `sidechaincompress` |
| `Track` | `id: str`, `name: str`, `track_type: TrackType`, `muted: bool = False`, `locked: bool = False`, `clips: list[Clip]` | Fixed default IDs: `V1_Video`, `A1_BGM`, `A2_Dub_VI`, `T1_Subtitle` |
| `ProjectState` | `project_id: str`, `name: str = "Untitled VietDub"`, `fps: float = 30.0`, `width: int = 1080`, `height: int = 1920`, `playhead_sec: float = 0.0`, `selected_clip_id: Optional[str] = None`, `selected_track_id: Optional[str] = None`, `assets: dict[str, MediaAsset]`, `tracks: list[Track]`, `subtitles: list[SubtitleSegment]`, `blur_boxes: list[BlurBox]`, `audio_mix: AudioMixConfig`, `tts_engine: Literal["edge_tts", "vieneu_tts"] = "edge_tts"`, `tts_voice: str = "vi-VN-NamMinhNeural"` | Root JSON state serialized to `workspace/cache/<project_id>/project.json` |

### 2.2 Example JSON Snapshot
```json
{
  "project_id": "proj_9a8b7c6d",
  "name": "Douyin Review Demo",
  "fps": 30.0,
  "width": 1080,
  "height": 1920,
  "playhead_sec": 1.5,
  "tracks": [
    {"id": "V1_Video", "name": "V1 Video", "track_type": "VIDEO", "muted": false, "locked": false, "clips": []},
    {"id": "A1_BGM", "name": "A1 BGM", "track_type": "AUDIO_BGM", "muted": false, "locked": false, "clips": []},
    {"id": "A2_Dub_VI", "name": "A2 Dub VI", "track_type": "AUDIO_DUB", "muted": false, "locked": false, "clips": []},
    {"id": "T1_Subtitle", "name": "T1 Subtitle", "track_type": "SUBTITLE", "muted": false, "locked": false, "clips": []}
  ],
  "subtitles": [],
  "blur_boxes": [],
  "audio_mix": {"bgm_volume": 0.35, "dub_volume": 1.0, "auto_ducking": true}
}
```

---

## 3. `ProjectController` Contract (`core/controller.py`)

- **Thread Safety:** Guards mutations with `QRecursiveMutex`; emits signals after updating `ProjectState`.
- **Undo/Redo:** Stores up to `50` serialized `ProjectState` snapshots (`_undo_stack`, `_redo_stack`). `set_playhead()` does NOT push Undo entries.
- **Signals:**
  - `state_changed(object)` — emitted with latest `ProjectState` after any mutation or undo/redo.
  - `playhead_changed(float)` — emitted when playhead moves.
  - `selection_changed(str, str)` — `(track_id, clip_id)` when selection changes.
  - `task_progress(str, int)` — `(message, percent 0..100)`.
  - `error_occurred(str)` — non-fatal operational warning/error.
- **Atomic AI Rollback:**
  - `snapshot() -> str` returns `state.model_dump_json()`.
  - `restore_snapshot(json_str: str)` restores state without corrupting history and emits `state_changed`.

---

## 4. Gemini Function Calling Tool Contracts (`ai/editor_tools.py`)

All 8 tools return a JSON-serializable dict with `"ok": bool` and either result fields or `"error": str`.

### Tool 1: `inspect_video_and_extract_script`
- **Purpose:** Probes the active video on `V1_Video`, extracts audio/keyframes, and runs `faster-whisper` ASR to retrieve source transcript with timestamps.
- **Parameters:**
  - `source_lang: str = "auto"` (`"auto"`, `"zh"`, `"en"`, `"vi"`)
- **Returns:** `{"ok": true, "language": "zh", "duration_sec": 18.4, "width": 1080, "height": 1920, "segments": [{"id": "seg_001", "start_sec": 0.2, "end_sec": 2.4, "text": "..."}]}`

### Tool 2: `translate_and_dub_to_vietnamese`
- **Purpose:** Runs end-to-end localization (BGM separation -> ASR if needed -> Vietnamese adaptation via Gemini/translator -> Edge-TTS or VieNeu-TTS -> FFmpeg `atempo` alignment) and populates `A1_BGM`, `A2_Dub_VI`, and `T1_Subtitle`.
- **Parameters:**
  - `style: Literal["natural_review", "funny_douyin", "storytelling", "professional"] = "natural_review"`
  - `voice: str = "vi-VN-NamMinhNeural"`
  - `engine: Literal["edge_tts", "vieneu_tts"] = "edge_tts"`
  - `keep_bgm: bool = True`
- **Returns:** `{"ok": true, "segments_count": 6, "voice": "vi-VN-NamMinhNeural", "engine": "edge_tts", "separator_backend": "audio-separator|ffmpeg-fallback"}`

### Tool 3: `cut_or_trim_clip`
- **Purpose:** Trims or repositions a clip on a timeline track (`start_sec`, `end_sec`) or deletes if `start_sec == end_sec == 0` is not allowed (strict validation `end_sec > start_sec`).
- **Parameters:**
  - `track_id: str`
  - `clip_id: str`
  - `start_sec: float` (`>= 0.0`)
  - `end_sec: float` (`> start_sec + 0.05`)
- **Returns:** `{"ok": true, "track_id": "V1_Video", "clip_id": "...", "new_start_sec": 0.0, "new_duration_sec": 12.0}`

### Tool 4: `split_clip_at`
- **Purpose:** Splits the clip covering `timestamp_sec` on `track_id` into two adjacent clips (`left` and `right`).
- **Parameters:**
  - `track_id: str`
  - `timestamp_sec: float`
- **Returns:** `{"ok": true, "track_id": "...", "left_clip_id": "...", "right_clip_id": "...", "split_at_sec": 2.0}`

### Tool 5: `update_subtitle_text_or_style`
- **Purpose:** Updates a `SubtitleSegment`'s Vietnamese text and/or visual styling (`font_size`, `color`, `position`). If `segment_id == "all"`, applies style updates across all subtitles.
- **Parameters:**
  - `segment_id: str`
  - `new_text: Optional[str] = None`
  - `font_size: Optional[int] = None` (`18..140`)
  - `color: Optional[str] = None` (Hex `#RRGGBB`)
  - `position: Optional[Literal["bottom", "middle", "top"]] = None`
- **Returns:** `{"ok": true, "updated_ids": ["seg_001"]}`

### Tool 6: `detect_and_mask_hardsub`
- **Purpose:** Detects burned-in subtitle regions (via Gemini multimodal inspection of keyframes or `custom_box`) and registers `BlurBox` masks on `ProjectState`. Supports `mode="blur"`, `mode="delogo"`, or `mode="vsr"` (optional GPU Video-Subtitle-Remover hook).
- **Parameters:**
  - `mode: Literal["blur", "delogo", "vsr"] = "blur"`
  - `custom_box: Optional[dict]` (`{"x": float, "y": float, "width": float, "height": float, "start_sec": float, "end_sec": Optional[float]}` normalized `0..1`)
- **Returns:** `{"ok": true, "mode": "blur", "boxes_count": 1, "boxes": [...]}`

### Tool 7: `adjust_audio_mix`
- **Purpose:** Updates BGM volume, Vietnamese dub volume, and automatic sidechain ducking settings.
- **Parameters:**
  - `bgm_volume: float = 0.35` (`0.0..2.0`)
  - `dub_volume: float = 1.0` (`0.0..2.0`)
  - `auto_ducking: bool = True`
- **Returns:** `{"ok": true, "audio_mix": {"bgm_volume": 0.35, "dub_volume": 1.0, "auto_ducking": true}}`

### Tool 8: `export_final_video`
- **Purpose:** Compiles the entire `ProjectState` (`V1_Video` edits, `BlurBox` masks, `A1_BGM` + `A2_Dub_VI` mix with ducking, and `T1_Subtitle` UTF-8 `.ass` burn-in) to a final H.264/AAC `.mp4`.
- **Parameters:**
  - `output_path: str`
  - `resolution: str = "1080x1920"` (`"WxH"`)
  - `fps: int = 30` (`15..60`)
- **Returns:** `{"ok": true, "output_path": "...", "duration_sec": 16.4, "file_size_bytes": 4521000}`

---

## 5. CapCut Desktop UI Layout (4-Pane Dark Mode)

- **Theme:** Deep CapCut Dark (`#0F0F12` window canvas, `#18181D` panels, `#23232A` interactive cards, `#00C4CC` cyan primary accent, `#E5E7EB` crisp text).
- **Top Toolbar:** Project title, Import Video (`Ctrl+I`), Undo (`Ctrl+Z`), Redo (`Ctrl+Y`), Export MP4 (`Ctrl+E`).
- **Main Splitter Layout:**
  1. **Top-Left (`MediaPanel`, ~24% width):**
     - *Media Bin tab:* Drag-and-drop `.mp4` area + file picker + asset metadata cards.
     - *Inspector tab:* Selected clip start/duration/volume, subtitle text/font/color/position editor, blur box coordinates, global Audio Mix sliders, TTS engine (`edge_tts` / `vieneu_tts`) & voice dropdown.
  2. **Top-Center (`VideoPlayerWidget`, ~46% width):**
     - Embedded `libmpv` video viewport (with seamless `QMediaPlayer` fallback when `libmpv-2.dll` is absent).
     - Transport Bar: Play/Pause (`Space`), Frame Step (`-1f` / `+1f`), Timecode (`MM:SS.ms / MM:SS.ms`), Aspect Toggle (`9:16` / `16:9`), Preview Volume.
  3. **Top-Right (`ChatPanel`, ~30% width):**
     - Model indicator badge (`GEMINI_MODEL` e.g. `hydrogen`) + API Key status + Settings dialog.
     - Quick Action chips: *"Dịch & Lồng tiếng Việt 1-Click"*, *"Che Hardsub"*, *"Cắt 2s đầu"*, *"Xuất Video"*.
     - Scrollable chat feed with collapsible **Tool Execution Cards** (tool name, args summary, spinner -> check/error, elapsed ms).
     - Prompt input box + Send / Cancel button + progress bar.
  4. **Bottom Full-Width (`TimelineWidget`, ~34% height):**
     - Toolbar: Split (`Ctrl+B`), Delete (`Del`), Snap toggle, Zoom slider (`20–250 px/s`).
     - Left sticky Track Headers (`V1 Video`, `A1 BGM`, `A2 Dub VI`, `T1 Subtitle`) with Mute (`M`) and Lock (`L`) toggles.
     - Right 60fps `QGraphicsView` canvas with clickable Time Ruler, draggable Playhead, snapping clip drag/trim, and live `ProjectController` synchronization.
