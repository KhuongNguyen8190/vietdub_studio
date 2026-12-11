---
name: capcut-pyside6-timeline
description: Rules and patterns for building a 60fps CapCut-style multi-track timeline in PySide6 using QGraphicsView/QGraphicsScene, pixels_per_second coordinates, snap-to-grid/playhead, clip trimming, razor split, playhead-player sync, and strict worker threading on Windows.
---

# CapCut PySide6 Timeline Engineering Skill

## 1. Core Architecture & Coordinate System
- **Single Source of Truth:** The timeline widget NEVER owns authoritative clip data. Every mutation (move, trim, split, delete, track mute/lock) MUST go through `ProjectController`, which updates `ProjectState` (Pydantic v2), pushes an Undo snapshot, and emits `state_changed`.
- **Linear Time-to-Pixel Mapping:**
  - Use a shared scalar `pixels_per_second` (`pps`, clamped between `20.0` and `250.0`, default `60.0`).
  - Forward transform: `x = timestamp_sec * pps`
  - Inverse transform: `timestamp_sec = max(0.0, x / pps)`
  - Keep a fixed `RULER_HEIGHT = 28` px at the top of the scene, and fixed track lanes (`TRACK_HEIGHT = 54` px, `TRACK_GAP = 6` px).
- **4-Track Fixed Ordering (CapCut Layout):**
  1. `V1_Video` (`#2B5B84` / Steel Blue)
  2. `A1_BGM` (`#2E7D5B` / Emerald Green)
  3. `A2_Dub_VI` (`#D97706` / Amber Gold)
  4. `T1_Subtitle` (`#7C3AED` / Vivid Violet)
- **Sticky Track Headers:** Place Track Headers (`V1`, `A1`, `A2`, `T1`, Mute `M`, Lock `L`) in a synchronized left panel whose vertical scroll bar is locked 1:1 with `QGraphicsView.verticalScrollBar()` so headers never scroll off-screen horizontally.

## 2. 60fps QGraphicsView Rendering Rules
- Configure `QGraphicsView` for smooth desktop performance on Windows:
  - `setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)`
  - `setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)` (never `FullViewportUpdate` unless debugging artifacts; invalidate only dirty rects when playhead moves).
  - `setOptimizationFlags(QGraphicsView.DontAdjustForAntialiasing | QGraphicsView.DontSavePainterState)`
  - `setCacheMode(QGraphicsView.CacheBackground)`
  - `setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)`
- **Avoid Heavy Scene Rebuilds During Drag/Scrub:**
  - During playhead scrubbing, ONLY update the playhead `QGraphicsLineItem.setPos(x, 0)` (do NOT rebuild clip items).
  - During clip drag/trim, mutate item geometry visually on `mouseMoveEvent` and commit once on `mouseReleaseEvent` via `ProjectController.move_clip(...)` or `trim_clip(...)` so the Undo stack gets 1 entry per gesture, not 60 entries per second.

## 3. Snapping, Trimming & Razor Split
- **Snapping (`snap_threshold_px = 8`):**
  - Convert threshold to time dynamically: `snap_tol_sec = 8.0 / self.pps`.
  - Candidate snap targets: `playhead_sec`, `0.0`, every adjacent clip's `start_sec` and `end_sec` across tracks, and grid ticks (e.g., `0.5s` or `1.0s` depending on zoom).
  - Snap both the dragged clip's leading edge (`new_start`) and trailing edge (`new_start + duration`) and pick the closest candidate within `snap_tol_sec`.
  - Draw a crisp `#00C4CC` vertical snap guide line while a snap is active; hide it on release.
- **Left/Right Trim Handles:**
  - Hit-test within `HANDLE_WIDTH = 7` px of the clip's left/right edges and switch cursor to `Qt.SizeHorCursor`.
  - Enforce minimum clip duration (`MIN_CLIP_DURATION = 0.1` sec) and clamp source `source_in_sec >= 0.0` and `source_out_sec <= asset_duration`.
- **Razor / Split (`Ctrl+B`):**
  - Split the selected clip (or the clip under `playhead_sec` on the active/video track) only if `clip.start_sec + 0.05 < playhead_sec < clip.end_sec - 0.05`.
  - Respect `track.locked`: locked tracks ignore drag, trim, split, and delete with a subtle status-bar warning.

## 4. Playhead <-> Video Player Synchronization (Feedback-Loop Prevention)
- **Guard Flag Pattern:**
  ```python
  if self._syncing_from_player:
      return
  ```
  - When the player timer emits `position_changed(sec)`, set `self._syncing_from_player = True`, update `controller.set_playhead(sec)` (without pushing Undo!), move the playhead line, and reset the flag in a `try/finally` block.
  - When the user drags the timeline ruler or playhead, throttle `player.seek(sec)` calls to ~30ms (`QTimer` or monotonic timestamp delta `>= 0.030s`), and send one final exact `seek(sec)` on `mouseReleaseEvent`.

## 5. Threading & Windows HiDPI Rules
- **NEVER run FFmpeg, Whisper, TTS, audio separation, or Gemini HTTP calls on the Main GUI Thread.**
  - Wrap all blocking work in `QRunnable` + `QThreadPool.globalInstance().start(...)` (or dedicated `QThread` workers) communicating exclusively via Qt `Signal`s (`progress`, `finished`, `error`).
- **Windows HiDPI:**
  - Set `QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)` before creating `QApplication` when needed, and avoid hardcoded pixel assumptions inside text layouts (use `QFontMetrics`).

## 6. Anti-Patterns to Avoid
1. Calling `controller.move_clip()` inside `mouseMoveEvent` -> pollutes Undo history and causes jitter.
2. Re-creating all `QGraphicsItem` objects on every playhead tick -> drops FPS below 15fps.
3. Directly mutating `ProjectState` lists inside UI widgets -> bypasses Undo/Redo and breaks AI Agent synchronization.
4. Forgetting `item.setFlag(QGraphicsItem.ItemIsSelectable)` or letting `QGraphicsView` steal `Space` key when a text box in the Chat/Inspector has focus.
