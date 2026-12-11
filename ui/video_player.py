"""Video preview widget using libmpv or QGraphicsVideoItem with live Vietnamese subtitle overlay."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QTextOption
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.ffmpeg_engine import PROJECT_ROOT
from core.state import SubtitleSegment
from ui.theme import MONO_FAMILY, TEXT_MUTED, style_panel


def _try_load_mpv_module():
    """Auto-detect libmpv-2.dll in bin/ or system PATH before importing python-mpv."""
    bin_dir = PROJECT_ROOT / "bin"
    if bin_dir.exists():
        for dll_name in ("libmpv-2.dll", "mpv-2.dll"):
            if (bin_dir / dll_name).exists():
                os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(str(bin_dir))
                    except OSError:
                        pass
                break
    try:
        import mpv  # type: ignore

        return mpv
    except Exception:
        return None


def _format_timecode(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{m:02d}:{s:02d}.{cs:02d}"


class VideoPlayerWidget(QWidget):
    """Top-Center preview canvas with live subtitle overlay, Transport Bar & 9:16 / 16:9 toggle."""

    position_changed = Signal(float)
    duration_changed = Signal(float)
    play_state_changed = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        style_panel(self)
        self._duration_sec: float = 0.0
        self._fps: float = 30.0
        self._is_playing: bool = False
        self._aspect_mode: str = "9:16"
        self._backend: str = "qmediaplayer"
        self._mpv = None
        self._qplayer: Optional[QMediaPlayer] = None
        self._qaudio: Optional[QAudioOutput] = None
        self._video_surface: Optional[QWidget] = None
        self._gfx_scene: Optional[QGraphicsScene] = None
        self._gfx_view: Optional[QGraphicsView] = None
        self._gfx_video: Optional[QGraphicsVideoItem] = None
        self._sub_bg_item: Optional[QGraphicsRectItem] = None
        self._sub_text_item: Optional[QGraphicsTextItem] = None
        self._subtitles: list[SubtitleSegment] = []
        self._current_sec: float = 0.0
        self._internal_seek_guard: bool = False

        self._init_ui()
        self._init_backend()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)
        self._poll_timer.timeout.connect(self._poll_mpv_position)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        # Header bar
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._title_lbl = QLabel("Xem trước")
        self._title_lbl.setObjectName("PanelTitle")
        self._audio_mode_badge = QLabel("🔊 Âm thanh gốc")
        self._audio_mode_badge.setObjectName("BadgeNeutral")
        self._backend_badge = QLabel("QMediaPlayer")
        self._backend_badge.setObjectName("BadgeNeutral")
        self._aspect_btn = QPushButton("9:16")
        self._aspect_btn.setFixedWidth(56)
        self._aspect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._aspect_btn.setToolTip("Chuyển tỷ lệ khung xem trước (9:16 / 16:9)")
        self._aspect_btn.clicked.connect(self.toggle_aspect_mode)

        hdr.addWidget(self._title_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self._audio_mode_badge)
        hdr.addWidget(self._backend_badge)
        hdr.addWidget(self._aspect_btn)
        root.addLayout(hdr)

        # Aspect container (Ignored policy prevents viewport resize from fighting QSplitter)
        self._stage_holder = QFrame()
        self._stage_holder.setMinimumSize(200, 180)
        self._stage_holder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._stage_holder.setStyleSheet("background-color: #06070A; border-radius: 10px;")
        stage_layout = QHBoxLayout(self._stage_holder)
        stage_layout.setContentsMargins(6, 6, 6, 6)
        stage_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._viewport_frame = QFrame()
        self._viewport_frame.setStyleSheet("background-color: #000000; border-radius: 6px;")
        self._viewport_layout = QVBoxLayout(self._viewport_frame)
        self._viewport_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.addWidget(self._viewport_frame)

        root.addWidget(self._stage_holder, stretch=1)

        # Transport bar
        transport = QHBoxLayout()
        transport.setSpacing(8)

        self._prev_frame_btn = QPushButton("⏮")
        self._prev_frame_btn.setObjectName("IconBtn")
        self._prev_frame_btn.setFixedSize(32, 32)
        self._prev_frame_btn.setToolTip("Lùi 1 frame")
        self._prev_frame_btn.clicked.connect(lambda: self.step_frame(-1))

        self._play_btn = QPushButton("▶")
        self._play_btn.setObjectName("PlayBtn")
        self._play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play_btn.setToolTip("Phát / Tạm dừng (Space)")
        self._play_btn.clicked.connect(self.toggle_play)

        self._next_frame_btn = QPushButton("⏭")
        self._next_frame_btn.setObjectName("IconBtn")
        self._next_frame_btn.setFixedSize(32, 32)
        self._next_frame_btn.setToolTip("Tiến 1 frame")
        self._next_frame_btn.clicked.connect(lambda: self.step_frame(1))

        self._timecode_lbl = QLabel("00:00.00 / 00:00.00")
        self._timecode_lbl.setStyleSheet(f"font-family: {MONO_FAMILY}; font-size: 12px; color: {TEXT_MUTED};")

        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 100)
        self._vol_slider.setValue(80)
        self._vol_slider.setFixedWidth(84)
        self._vol_slider.setToolTip("Âm lượng xem trước")
        self._vol_slider.valueChanged.connect(self._on_volume_changed)

        vol_icon = QLabel("🔊")
        vol_icon.setStyleSheet("font-size: 13px;")

        transport.addWidget(self._timecode_lbl)
        transport.addStretch(1)
        transport.addWidget(self._prev_frame_btn)
        transport.addWidget(self._play_btn)
        transport.addWidget(self._next_frame_btn)
        transport.addStretch(1)
        transport.addWidget(vol_icon)
        transport.addWidget(self._vol_slider)
        root.addLayout(transport)

    def _init_backend(self) -> None:
        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        mpv_mod = None if is_offscreen else _try_load_mpv_module()

        if mpv_mod is not None:
            try:
                surface = QWidget(self._viewport_frame)
                surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
                surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
                self._viewport_layout.addWidget(surface)
                self._video_surface = surface
                self._mpv = mpv_mod.MPV(
                    wid=str(int(surface.winId())),
                    vo="gpu,direct3d,sdl",
                    keep_open="yes",
                    pause=True,
                )
                self._backend = "mpv"
                self._backend_badge.setText("libmpv")
                return
            except Exception:
                self._mpv = None
                if self._video_surface is not None:
                    self._viewport_layout.removeWidget(self._video_surface)
                    self._video_surface.deleteLater()
                    self._video_surface = None

        # QGraphicsView + QGraphicsVideoItem + live QGraphicsTextItem subtitle overlay
        scene = QGraphicsScene(self)
        scene.setBackgroundBrush(QBrush(QColor("#000000")))
        view = QGraphicsView(scene, self._viewport_frame)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        view.setStyleSheet("background-color: #000000; border: none;")

        video_item = QGraphicsVideoItem()
        video_item.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        video_item.setZValue(0.0)
        scene.addItem(video_item)

        sub_bg = QGraphicsRectItem()
        sub_bg.setBrush(QBrush(QColor(0, 0, 0, 175)))
        sub_bg.setPen(QPen(Qt.PenStyle.NoPen))
        sub_bg.setZValue(9.0)
        sub_bg.setVisible(False)
        scene.addItem(sub_bg)

        sub_text = QGraphicsTextItem()
        sub_text.setZValue(10.0)
        sub_text.setVisible(False)
        opt = QTextOption(Qt.AlignmentFlag.AlignCenter)
        opt.setWrapMode(QTextOption.WrapMode.WordWrap)
        sub_text.document().setDefaultTextOption(opt)
        scene.addItem(sub_text)

        self._viewport_layout.addWidget(view)
        self._video_surface = view
        self._gfx_scene = scene
        self._gfx_view = view
        self._gfx_video = video_item
        self._sub_bg_item = sub_bg
        self._sub_text_item = sub_text

        self._qplayer = QMediaPlayer(self)
        self._qaudio = QAudioOutput(self)
        self._qaudio.setVolume(0.8)
        self._qplayer.setAudioOutput(self._qaudio)
        self._qplayer.setVideoOutput(video_item)
        self._qplayer.positionChanged.connect(self._on_qplayer_pos)
        self._qplayer.durationChanged.connect(self._on_qplayer_dur)
        self._qplayer.playbackStateChanged.connect(self._on_qplayer_state)
        self._backend = "qmediaplayer"
        self._backend_badge.setText("QMediaPlayer")

    @property
    def backend_name(self) -> str:
        return self._backend

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_aspect_geometry()

    def _update_aspect_geometry(self) -> None:
        avail_w = max(120, self._stage_holder.width() - 12)
        avail_h = max(160, self._stage_holder.height() - 12)
        ratio = (9.0 / 16.0) if self._aspect_mode == "9:16" else (16.0 / 9.0)
        if avail_w / avail_h > ratio:
            h = avail_h
            w = int(h * ratio)
        else:
            w = avail_w
            h = int(w / ratio)
        vw, vh = max(100, w), max(100, h)
        self._viewport_frame.setFixedSize(vw, vh)
        if self._gfx_scene is not None and self._gfx_video is not None:
            self._gfx_scene.setSceneRect(0, 0, vw, vh)
            self._gfx_video.setSize(QSizeF(vw, vh))
            self._render_subtitle_overlay(self._current_sec)

    def set_subtitles(self, segments: list[SubtitleSegment]) -> None:
        """Update subtitle segments shown live over the video preview."""
        self._subtitles = list(segments)
        self._render_subtitle_overlay(self._current_sec)

    def _render_subtitle_overlay(self, sec: float) -> None:
        if self._sub_text_item is None or self._sub_bg_item is None or self._gfx_scene is None:
            return
        active = next(
            (s for s in self._subtitles if s.start_sec <= sec <= s.end_sec and s.vi_text.strip()),
            None,
        )
        if active is None:
            self._sub_text_item.setVisible(False)
            self._sub_bg_item.setVisible(False)
            return

        rect = self._gfx_scene.sceneRect()
        vw = max(100.0, rect.width())
        vh = max(100.0, rect.height())

        # Scale preview font in pixels proportionally to viewport width so it fits cleanly in 2-3 lines
        px_size = max(10, min(20, int(round(active.style.font_size * (vw / 1080.0) * 1.05))))
        font = QFont(active.style.font_name or "Segoe UI")
        font.setPixelSize(px_size)
        font.setWeight(QFont.Weight.Bold if active.style.bold else QFont.Weight.Normal)
        self._sub_text_item.setFont(font)
        self._sub_text_item.setDefaultTextColor(QColor(active.style.primary_color or "#FFFFFF"))

        # Progressive animation rendering in preview
        display_text = active.vi_text.strip()
        seg_dur = max(0.25, active.end_sec - active.start_sec)
        elapsed = max(0.0, sec - active.start_sec)
        anim = getattr(active.style, "animation", "none")

        opacity = 1.0
        scale = 1.0
        if anim == "typewriter":
            words = display_text.split()
            if len(words) > 1:
                progress = min(1.0, elapsed / max(0.2, seg_dur * 0.72))
                count = max(1, min(len(words), int(progress * len(words)) + 1))
                display_text = " ".join(words[:count])
        elif anim == "fade":
            fade_in = min(1.0, elapsed / 0.25)
            fade_out = min(1.0, max(0.0, active.end_sec - sec) / 0.20)
            opacity = max(0.15, min(fade_in, fade_out))
        elif anim == "pop":
            if elapsed < 0.14:
                scale = 1.0 + 0.10 * (elapsed / 0.14)
            elif elapsed < 0.26:
                scale = 1.10 - 0.10 * ((elapsed - 0.14) / 0.12)

        # Background box styling
        bg_style = getattr(active.style, "bg_style", "black_translucent")
        bg_colors = {
            "black_translucent": QColor(0, 0, 0, 175),
            "black_solid": QColor(0, 0, 0, 255),
            "white_translucent": QColor(255, 255, 255, 190),
            "white_solid": QColor(255, 255, 255, 255),
            "none": QColor(0, 0, 0, 0),
        }
        self._sub_bg_item.setBrush(QBrush(bg_colors.get(bg_style, QColor(0, 0, 0, 175))))

        max_text_w = vw * 0.84
        self._sub_text_item.setPlainText(display_text)
        self._sub_text_item.setTextWidth(max_text_w)

        tb = self._sub_text_item.boundingRect()
        pad_x, pad_y = 10.0, 5.0
        box_w = min(vw * 0.90, tb.width() + pad_x * 2)
        box_h = tb.height() + pad_y * 2
        x = (vw - box_w) / 2.0

        pos = active.style.position
        if pos == "top":
            y = vh * 0.10
        elif pos == "middle":
            y = (vh - box_h) / 2.0
        else:
            y = max(vh * 0.10, vh - box_h - vh * 0.12)

        self._sub_bg_item.setRect(QRectF(x, y, box_w, box_h))
        self._sub_bg_item.setOpacity(opacity)
        self._sub_text_item.setPos(x + (box_w - tb.width()) / 2.0, y + pad_y)
        self._sub_text_item.setOpacity(opacity)
        self._sub_text_item.setTransformOriginPoint(tb.width() / 2.0, tb.height() / 2.0)
        self._sub_text_item.setScale(scale)
        self._sub_bg_item.setVisible(bg_style != "none")
        self._sub_text_item.setVisible(True)

    @property
    def active_subtitle_text(self) -> str:
        """Return currently displayed live preview subtitle text (for UI/E2E verification)."""
        if self._sub_text_item is not None and self._sub_text_item.isVisible():
            return self._sub_text_item.toPlainText()
        return ""

    def set_audio_mode(self, is_dubbed: bool) -> None:
        if is_dubbed:
            self._audio_mode_badge.setText("🎙 Lồng tiếng Việt")
            self._audio_mode_badge.setObjectName("Badge")
        else:
            self._audio_mode_badge.setText("🔊 Âm thanh gốc")
            self._audio_mode_badge.setObjectName("BadgeNeutral")
        self._audio_mode_badge.style().unpolish(self._audio_mode_badge)
        self._audio_mode_badge.style().polish(self._audio_mode_badge)

    def toggle_aspect_mode(self) -> None:
        self._aspect_mode = "16:9" if self._aspect_mode == "9:16" else "9:16"
        self._aspect_btn.setText(self._aspect_mode)
        self._update_aspect_geometry()

    def load_video(self, path: str, duration_sec: float = 0.0, fps: float = 30.0) -> None:
        self._duration_sec = max(0.0, float(duration_sec))
        self._fps = max(1.0, float(fps))
        self._current_sec = 0.0
        self._update_timecode(0.0)
        self._render_subtitle_overlay(0.0)
        if not path or not Path(path).exists():
            return

        if self._mpv is not None:
            self._mpv.loadfile(str(Path(path).resolve()))
            self._mpv.pause = True
            self._is_playing = False
            self._play_btn.setText("▶")
            self._poll_timer.start()
        elif self._qplayer is not None:
            self._qplayer.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
            self._qplayer.pause()
            self._qplayer.setPosition(0)
            self._is_playing = False
            self._play_btn.setText("▶")

    def play(self) -> None:
        if self._mpv is not None:
            self._mpv.pause = False
            self._poll_timer.start()
        elif self._qplayer is not None:
            self._qplayer.play()
        self._is_playing = True
        self._play_btn.setText("⏸")
        self.play_state_changed.emit(True)

    def pause(self) -> None:
        if self._mpv is not None:
            self._mpv.pause = True
        elif self._qplayer is not None:
            self._qplayer.pause()
        self._is_playing = False
        self._play_btn.setText("▶")
        self.play_state_changed.emit(False)

    def toggle_play(self) -> None:
        if self._is_playing:
            self.pause()
        else:
            self.play()

    def seek(self, sec: float) -> None:
        clamped = max(0.0, float(sec))
        self._current_sec = clamped
        self._internal_seek_guard = True
        try:
            if self._mpv is not None:
                try:
                    self._mpv.seek(clamped, reference="absolute")
                except Exception:
                    pass
            elif self._qplayer is not None:
                self._qplayer.setPosition(int(clamped * 1000))
            self._update_timecode(clamped)
            self._render_subtitle_overlay(clamped)
        finally:
            self._internal_seek_guard = False

    def step_frame(self, delta: int) -> None:
        self.pause()
        cur = self.current_position()
        step = delta / max(1.0, self._fps)
        new_pos = max(0.0, min(self._duration_sec or 9999.0, cur + step))
        self.seek(new_pos)
        self.position_changed.emit(new_pos)

    def current_position(self) -> float:
        if self._mpv is not None:
            try:
                return float(self._mpv.time_pos or 0.0)
            except Exception:
                return 0.0
        if self._qplayer is not None:
            return self._qplayer.position() / 1000.0
        return self._current_sec

    def _on_volume_changed(self, value: int) -> None:
        if self._mpv is not None:
            try:
                self._mpv.volume = value
            except Exception:
                pass
        elif self._qaudio is not None:
            self._qaudio.setVolume(value / 100.0)

    def _poll_mpv_position(self) -> None:
        if self._mpv is None or not self._is_playing:
            return
        pos = self.current_position()
        self._current_sec = pos
        self._update_timecode(pos)
        self._render_subtitle_overlay(pos)
        self.position_changed.emit(pos)

    def _on_qplayer_pos(self, pos_ms: int) -> None:
        if self._internal_seek_guard:
            return
        sec = pos_ms / 1000.0
        self._current_sec = sec
        self._update_timecode(sec)
        self._render_subtitle_overlay(sec)
        self.position_changed.emit(sec)

    def _on_qplayer_dur(self, dur_ms: int) -> None:
        if dur_ms > 0:
            self._duration_sec = dur_ms / 1000.0
            self._update_timecode(self.current_position())
            self.duration_changed.emit(self._duration_sec)

    def _on_qplayer_state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._is_playing = playing
        self._play_btn.setText("⏸" if playing else "▶")

    def _update_timecode(self, cur_sec: float) -> None:
        self._timecode_lbl.setText(f"{_format_timecode(cur_sec)} / {_format_timecode(self._duration_sec)}")
