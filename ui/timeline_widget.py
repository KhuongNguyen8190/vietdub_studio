"""60fps CapCut-style multi-track timeline widget built on QGraphicsView/QGraphicsScene."""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QRectF, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.controller import ProjectController
from core.state import Clip, ProjectState, Track
from ui.theme import (
    ACCENT_CYAN,
    BG_CANVAS,
    BG_CARD,
    BG_PANEL,
    BORDER_SUBTLE,
    TEXT_MUTED,
    TRACK_COLORS,
    TRACK_ICONS,
    style_panel,
)

RULER_HEIGHT = 26
TRACK_HEIGHT = 46
TRACK_GAP = 5
HANDLE_WIDTH = 7
SNAP_THRESHOLD_PX = 8.0


class _ClipItem(QGraphicsRectItem):
    """Draggable & trimmable timeline clip item rendered at 60fps."""

    def __init__(
        self,
        clip: Clip,
        track: Track,
        lane_index: int,
        timeline: "TimelineWidget",
    ) -> None:
        self.clip = clip
        self.track = track
        self.lane_index = lane_index
        self.timeline = timeline
        self._drag_mode: Optional[str] = None  # "move" | "trim_left" | "trim_right"
        self._press_scene_x: float = 0.0
        self._orig_start: float = clip.start_sec
        self._orig_dur: float = clip.duration_sec

        y = RULER_HEIGHT + lane_index * (TRACK_HEIGHT + TRACK_GAP) + 4
        h = TRACK_HEIGHT - 8
        x = clip.start_sec * timeline.pps
        w = max(8.0, clip.duration_sec * timeline.pps)
        super().__init__(0.0, 0.0, w, h)
        self.setPos(x, y)
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(2.0)

        base_hex = TRACK_COLORS.get(track.track_type.value, "#3B82F6")
        self._fill_color = QColor(base_hex)
        if track.muted:
            self._fill_color.setAlpha(110)

    def _hit_mode(self, local_x: float) -> str:
        w = self.rect().width()
        if w >= 18 and local_x <= HANDLE_WIDTH:
            return "trim_left"
        if w >= 18 and local_x >= w - HANDLE_WIDTH:
            return "trim_right"
        return "move"

    def hoverMoveEvent(self, event) -> None:
        if self.track.locked:
            self.setCursor(Qt.CursorShape.ForbiddenCursor)
            return
        mode = self._hit_mode(event.pos().x())
        if mode in ("trim_left", "trim_right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.timeline.controller.select_clip(self.track.id, self.clip.id)
        if self.track.locked:
            self.timeline.status_message.emit(f"Track '{self.track.name}' đang bị khóa.")
            event.accept()
            return
        self._drag_mode = self._hit_mode(event.pos().x())
        self._press_scene_x = event.scenePos().x()
        self._orig_start = self.clip.start_sec
        self._orig_dur = self.clip.duration_sec
        if self._drag_mode == "move":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._drag_mode or self.track.locked:
            return
        pps = self.timeline.pps
        dx_sec = (event.scenePos().x() - self._press_scene_x) / pps

        if self._drag_mode == "move":
            raw_start = max(0.0, self._orig_start + dx_sec)
            snapped_start, snap_x = self.timeline.compute_snap_move(
                raw_start, self._orig_dur, exclude_clip_id=self.clip.id
            )
            self.setPos(snapped_start * pps, self.pos().y())
            self.timeline.show_snap_line(snap_x)
        elif self._drag_mode == "trim_left":
            max_start = self._orig_start + self._orig_dur - 0.15
            new_start = max(0.0, min(max_start, self._orig_start + dx_sec))
            new_dur = (self._orig_start + self._orig_dur) - new_start
            self.setPos(new_start * pps, self.pos().y())
            self.setRect(0.0, 0.0, max(8.0, new_dur * pps), self.rect().height())
        elif self._drag_mode == "trim_right":
            new_dur = max(0.15, self._orig_dur + dx_sec)
            self.setRect(0.0, 0.0, max(8.0, new_dur * pps), self.rect().height())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.timeline.show_snap_line(None)
        if not self._drag_mode:
            super().mouseReleaseEvent(event)
            return
        mode = self._drag_mode
        self._drag_mode = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        pps = self.timeline.pps
        cur_start = max(0.0, self.pos().x() / pps)
        cur_dur = max(0.15, self.rect().width() / pps)

        try:
            if mode == "move" and abs(cur_start - self._orig_start) > 1e-3:
                self.timeline.controller.move_clip(self.track.id, self.clip.id, cur_start)
            elif mode in ("trim_left", "trim_right") and (
                abs(cur_start - self._orig_start) > 1e-3 or abs(cur_dur - self._orig_dur) > 1e-3
            ):
                self.timeline.controller.trim_clip(
                    self.track.id, self.clip.id, cur_start, cur_start + cur_dur
                )
        except Exception as exc:
            self.timeline.status_message.emit(str(exc))
            self.timeline.rebuild_from_state(self.timeline.controller.state)
        event.accept()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        r = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        is_sel = self.isSelected() or (
            self.timeline.controller.state.selected_clip_id == self.clip.id
        )
        painter.setBrush(QBrush(self._fill_color))
        border_color = QColor(ACCENT_CYAN) if is_sel else QColor("#4A4A5A")
        painter.setPen(QPen(border_color, 2.0 if is_sel else 1.0))
        painter.drawRoundedRect(r, 5.0, 5.0)

        # Trim handle indicators
        if r.width() >= 20 and not self.track.locked:
            painter.setPen(QPen(QColor("#E5E7EB"), 1.5))
            painter.drawLine(4, int(r.height() * 0.28), 4, int(r.height() * 0.72))
            painter.drawLine(int(r.width() - 4), int(r.height() * 0.28), int(r.width() - 4), int(r.height() * 0.72))

        # Clip label
        painter.setPen(QColor("#FFFFFF"))
        font = QFont("Segoe UI", 9)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        label = self.clip.name or self.clip.id
        if self.track.locked:
            label = f"🔒 {label}"
        text_rect = r.adjusted(10, 2, -10, -2)
        elided = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)


class _TimelineScene(QGraphicsScene):
    """Custom scene painting the Time Ruler and track lane backgrounds."""

    def __init__(self, timeline: "TimelineWidget") -> None:
        super().__init__(timeline)
        self.timeline = timeline

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, QColor(BG_CANVAS))
        pps = self.timeline.pps

        # Draw track lane bands
        num_tracks = max(4, len(self.timeline.controller.state.tracks))
        for i in range(num_tracks):
            y = RULER_HEIGHT + i * (TRACK_HEIGHT + TRACK_GAP)
            lane_rect = QRectF(rect.left(), y, rect.width(), TRACK_HEIGHT)
            painter.fillRect(lane_rect, QColor("#15151A" if i % 2 == 0 else "#191920"))
            painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
            painter.drawLine(int(rect.left()), int(y + TRACK_HEIGHT), int(rect.right()), int(y + TRACK_HEIGHT))

        # Draw Time Ruler
        ruler_rect = QRectF(rect.left(), 0, rect.width(), RULER_HEIGHT)
        painter.fillRect(ruler_rect, QColor(BG_PANEL))
        painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
        painter.drawLine(int(rect.left()), RULER_HEIGHT, int(rect.right()), RULER_HEIGHT)

        # Adaptive major tick step
        step_sec = 1.0
        if pps < 35:
            step_sec = 5.0
        elif pps < 65:
            step_sec = 2.0
        elif pps > 140:
            step_sec = 0.5

        start_sec = max(0.0, int(rect.left() / pps / step_sec) * step_sec)
        end_sec = max(start_sec + step_sec, rect.right() / pps + step_sec)

        painter.setFont(QFont("Consolas", 8))
        t = start_sec
        while t <= end_sec:
            x = t * pps
            painter.setPen(QPen(QColor("#6B7280"), 1))
            painter.drawLine(int(x), RULER_HEIGHT - 10, int(x), RULER_HEIGHT)
            painter.setPen(QColor(TEXT_MUTED))
            mins = int(t // 60)
            secs = t % 60
            lbl = f"{mins}:{secs:04.1f}" if step_sec < 1.0 else f"{mins:02d}:{int(secs):02d}"
            painter.drawText(int(x) + 3, RULER_HEIGHT - 12, lbl)
            t += step_sec


class _TimelineView(QGraphicsView):
    """60fps GraphicsView supporting ruler scrubbing and wheel zoom."""

    def __init__(self, scene: _TimelineScene, timeline: "TimelineWidget") -> None:
        super().__init__(scene)
        self.timeline = timeline
        self._scrubbing = False
        self._last_scrub_emit = 0.0
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setOptimizationFlags(
            QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing
            | QGraphicsView.OptimizationFlag.DontSavePainterState
        )
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def _scrub_to_x(self, scene_x: float, force: bool = False) -> None:
        sec = max(0.0, scene_x / self.timeline.pps)
        self.timeline.set_playhead_from_ui(sec, emit_scrub=force or (time.monotonic() - self._last_scrub_emit >= 0.03))
        if force or (time.monotonic() - self._last_scrub_emit >= 0.03):
            self._last_scrub_emit = time.monotonic()

    def mousePressEvent(self, event) -> None:
        scene_pos = self.mapToScene(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and scene_pos.y() <= RULER_HEIGHT + 4:
            self._scrubbing = True
            self._scrub_to_x(scene_pos.x(), force=True)
            event.accept()
            return
        item = self.itemAt(event.position().toPoint())
        if item is None and event.button() == Qt.MouseButton.LeftButton:
            self._scrubbing = True
            self._scrub_to_x(scene_pos.x(), force=True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._scrubbing:
            scene_pos = self.mapToScene(event.position().toPoint())
            self._scrub_to_x(scene_pos.x(), force=False)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._scrubbing:
            scene_pos = self.mapToScene(event.position().toPoint())
            self._scrub_to_x(scene_pos.x(), force=True)
            self._scrubbing = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


class TimelineWidget(QWidget):
    """Bottom full-width Multi-Track Timeline panel."""

    playhead_scrubbed = Signal(float)
    status_message = Signal(str)

    def __init__(self, controller: ProjectController, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        style_panel(self)
        self.controller = controller
        self.pps: float = 60.0
        self.snap_enabled: bool = True
        self._clip_items: list[_ClipItem] = []
        self._header_widgets: list[QWidget] = []

        self._init_ui()
        q = Qt.ConnectionType.QueuedConnection
        self.controller.state_changed.connect(self.rebuild_from_state, q)
        self.controller.playhead_changed.connect(self._on_controller_playhead, q)
        self.rebuild_from_state(self.controller.state)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)

        # Mini-toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self._split_btn = QPushButton("✂  Tách (Ctrl+B)")
        self._split_btn.clicked.connect(self.split_at_playhead)
        self._del_btn = QPushButton("🗑  Xóa")
        self._del_btn.clicked.connect(self.delete_selected_clip)
        self._undo_btn = QPushButton("↶  Hoàn tác")
        self._undo_btn.clicked.connect(self.controller.undo)
        self._redo_btn = QPushButton("↷  Làm lại")
        self._redo_btn.clicked.connect(self.controller.redo)

        self._snap_chk = QCheckBox("Snap")
        self._snap_chk.setChecked(True)
        self._snap_chk.toggled.connect(lambda v: setattr(self, "snap_enabled", v))

        self._zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self._zoom_slider.setRange(20, 250)
        self._zoom_slider.setValue(int(self.pps))
        self._zoom_slider.setFixedWidth(130)
        self._zoom_slider.valueChanged.connect(self.set_zoom)

        tb.addWidget(self._split_btn)
        tb.addWidget(self._del_btn)
        tb.addWidget(self._undo_btn)
        tb.addWidget(self._redo_btn)
        tb.addSpacing(10)
        tb.addWidget(self._snap_chk)
        tb.addStretch(1)
        tb.addWidget(QLabel("Zoom:"))
        tb.addWidget(self._zoom_slider)
        root.addLayout(tb)

        # Body: Sticky Track Headers (left) + QGraphicsView (right)
        body = QHBoxLayout()
        body.setSpacing(0)

        self._header_scroll = QScrollArea()
        self._header_scroll.setFixedWidth(165)
        self._header_scroll.setWidgetResizable(True)
        self._header_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._header_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._header_scroll.setStyleSheet(f"background-color: {BG_PANEL}; border: none;")

        self._header_container = QWidget()
        self._header_layout = QVBoxLayout(self._header_container)
        self._header_layout.setContentsMargins(0, RULER_HEIGHT, 4, 0)
        self._header_layout.setSpacing(TRACK_GAP)
        self._header_scroll.setWidget(self._header_container)

        self._scene = _TimelineScene(self)
        self._view = _TimelineView(self._scene, self)

        # Synchronize vertical scrolling between headers and timeline view
        self._view.verticalScrollBar().valueChanged.connect(
            self._header_scroll.verticalScrollBar().setValue
        )

        # Playhead & Snap Guide lines
        self._playhead_line = QGraphicsLineItem()
        self._playhead_line.setPen(QPen(QColor("#EF4444"), 2.0))
        self._playhead_line.setZValue(10.0)
        self._scene.addItem(self._playhead_line)

        self._snap_line = QGraphicsLineItem()
        self._snap_line.setPen(QPen(QColor(ACCENT_CYAN), 1.5, Qt.PenStyle.DashLine))
        self._snap_line.setZValue(9.0)
        self._snap_line.setVisible(False)
        self._scene.addItem(self._snap_line)

        body.addWidget(self._header_scroll)
        body.addWidget(self._view, stretch=1)
        root.addLayout(body, stretch=1)

    def set_zoom(self, pps_value: int) -> None:
        self.pps = float(max(20, min(250, pps_value)))
        self.rebuild_from_state(self.controller.state)

    def set_playhead_from_ui(self, sec: float, emit_scrub: bool = True) -> None:
        self.controller.set_playhead(sec)
        if emit_scrub:
            self.playhead_scrubbed.emit(sec)

    @Slot(float)
    def _on_controller_playhead(self, sec: float) -> None:
        x = sec * self.pps
        total_h = RULER_HEIGHT + max(4, len(self.controller.state.tracks)) * (TRACK_HEIGHT + TRACK_GAP)
        self._playhead_line.setLine(x, 0, x, total_h)

    def show_snap_line(self, snap_x: Optional[float]) -> None:
        if snap_x is None:
            self._snap_line.setVisible(False)
            return
        total_h = RULER_HEIGHT + max(4, len(self.controller.state.tracks)) * (TRACK_HEIGHT + TRACK_GAP)
        self._snap_line.setLine(snap_x, 0, snap_x, total_h)
        self._snap_line.setVisible(True)

    def compute_snap_move(
        self, raw_start: float, duration_sec: float, exclude_clip_id: str
    ) -> tuple[float, Optional[float]]:
        if not self.snap_enabled:
            return raw_start, None
        tol_sec = SNAP_THRESHOLD_PX / self.pps
        candidates: list[float] = [0.0, self.controller.state.playhead_sec]
        for track in self.controller.state.tracks:
            for c in track.clips:
                if c.id == exclude_clip_id:
                    continue
                candidates.append(c.start_sec)
                candidates.append(c.end_sec)

        best_start = raw_start
        best_dist = tol_sec
        best_snap_x: Optional[float] = None
        for cand in candidates:
            d_left = abs(raw_start - cand)
            if d_left < best_dist:
                best_dist = d_left
                best_start = cand
                best_snap_x = cand * self.pps
            d_right = abs((raw_start + duration_sec) - cand)
            if d_right < best_dist:
                best_dist = d_right
                best_start = max(0.0, cand - duration_sec)
                best_snap_x = cand * self.pps
        return best_start, best_snap_x

    @Slot(object)
    def rebuild_from_state(self, state: ProjectState) -> None:
        # Clear previous clip items (preserve playhead & snap line)
        for item in self._clip_items:
            self._scene.removeItem(item)
        self._clip_items.clear()

        # Rebuild sticky track headers
        while self._header_layout.count():
            child = self._header_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self._header_widgets.clear()

        for idx, track in enumerate(state.tracks):
            hdr = self._make_track_header(track)
            self._header_layout.addWidget(hdr)
            self._header_widgets.append(hdr)
            for clip in track.clips:
                c_item = _ClipItem(clip, track, idx, self)
                self._scene.addItem(c_item)
                self._clip_items.append(c_item)

        self._header_layout.addStretch(1)

        total_dur = max(20.0, state.total_duration_sec() + 5.0)
        total_h = RULER_HEIGHT + max(4, len(state.tracks)) * (TRACK_HEIGHT + TRACK_GAP) + 12
        self._scene.setSceneRect(0, 0, total_dur * self.pps, total_h)
        self._on_controller_playhead(state.playhead_sec)
        self._undo_btn.setEnabled(self.controller.can_undo())
        self._redo_btn.setEnabled(self.controller.can_redo())
        self._scene.update()

    def _make_track_header(self, track: Track) -> QWidget:
        row = QWidget()
        row.setFixedHeight(TRACK_HEIGHT)
        row.setStyleSheet(f"background-color: {BG_CARD}; border-radius: 8px;")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(8, 4, 6, 4)
        lay.setSpacing(5)

        color_bar = QLabel()
        color_bar.setFixedSize(4, 28)
        bar_col = TRACK_COLORS.get(track.track_type.value, "#3B82F6")
        color_bar.setStyleSheet(f"background-color: {bar_col}; border-radius: 2px;")

        ticon = TRACK_ICONS.get(track.track_type.value, "")
        lbl = QLabel(f"{ticon} {track.name}" if ticon else track.name)
        lbl.setStyleSheet("font-size: 11px; font-weight: 600;")

        mute_btn = QPushButton("M")
        mute_btn.setObjectName("TrackToggle")
        mute_btn.setCheckable(True)
        mute_btn.setChecked(track.muted)
        mute_btn.setToolTip("Tắt tiếng track")
        mute_btn.clicked.connect(
            lambda checked, tid=track.id: self.controller.set_track_muted(tid, checked)
        )

        lock_btn = QPushButton("L")
        lock_btn.setObjectName("TrackToggle")
        lock_btn.setCheckable(True)
        lock_btn.setChecked(track.locked)
        lock_btn.setToolTip("Khóa chỉnh sửa track")
        lock_btn.clicked.connect(
            lambda checked, tid=track.id: self.controller.set_track_locked(tid, checked)
        )

        lay.addWidget(color_bar)
        lay.addWidget(lbl, stretch=1)
        lay.addWidget(mute_btn)
        lay.addWidget(lock_btn)
        return row

    def split_at_playhead(self) -> None:
        st = self.controller.state
        ts = st.playhead_sec
        track_id = st.selected_track_id or "V1_Video"
        clip_id = st.selected_clip_id if st.selected_track_id == track_id else None
        try:
            self.controller.split_clip(track_id, ts, clip_id=clip_id)
            self.status_message.emit(f"Đã cắt clip trên {track_id} tại {ts:.2f}s.")
        except Exception as exc:
            self.status_message.emit(str(exc))

    def delete_selected_clip(self) -> None:
        st = self.controller.state
        if not st.selected_track_id or not st.selected_clip_id:
            self.status_message.emit("Chưa chọn clip nào để xóa.")
            return
        try:
            self.controller.delete_clip(st.selected_track_id, st.selected_clip_id)
            self.status_message.emit("Đã xóa clip đã chọn.")
        except Exception as exc:
            self.status_message.emit(str(exc))
