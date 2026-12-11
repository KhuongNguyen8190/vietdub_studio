"""Main 4-pane CapCut Desktop window orchestrating UI, ProjectController, and background workers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QMetaObject, QObject, QRunnable, Qt, QThread, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from core.controller import ProjectController
from core.ffmpeg_engine import PROJECT_ROOT, build_preview_video, export_project, probe_media
from ui.media_panel import MediaPanel
from core.ffmpeg_engine import PROJECT_ROOT
from PySide6.QtGui import QIcon
from ui.theme import BG_CANVAS, style_panel
from ui.timeline_widget import TimelineWidget
from ui.video_player import VideoPlayerWidget


class _WorkerSignals(QObject):
    finished = Signal(object)
    error = Signal(str)
    progress = Signal(str, int)


class WorkerRunnable(QRunnable):
    """Generic QRunnable running blocking media/AI work off the GUI thread."""

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = _WorkerSignals()

    def run(self) -> None:
        try:
            res = self.fn(*self.args, **self.kwargs)
            try:
                self.signals.finished.emit(res)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                self.signals.error.emit(str(exc))
            except RuntimeError:
                pass


class MainWindow(QMainWindow):
    """4-pane CapCut Desktop Workspace for VietDub Studio."""

    def __init__(
        self,
        controller: Optional[ProjectController] = None,
        right_panel: Optional[QWidget] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller or ProjectController()
        self._thread_pool = QThreadPool.globalInstance()
        self._syncing_from_player = False
        self._loaded_video_path: str = ""
        self._last_audio_sig: str = ""
        self._preview_gen: int = 0
        self._preview_busy: bool = False
        self._preview_queued: Optional[tuple[Any, str]] = None
        self._task_in_progress: bool = False
        self._pending_preview_state: Any = None
        self._pending_preview_sig: str = ""
        self._pending_export_path: str = ""
        self._last_export_dir: str = str(Path.home() / "Videos")
        self._picked_export_path: Optional[str] = None

        self._preview_debounce = QTimer(self)
        self._preview_debounce.setSingleShot(True)
        self._preview_debounce.setInterval(300)
        self._preview_debounce.timeout.connect(self._launch_debounced_preview)

        self.setWindowTitle("VietDub Studio — Local AI Video Editor")
        self.resize(1440, 880)

        self._init_ui(right_panel)
        self._bind_signals()
        self._bind_shortcuts()

    def _init_ui(self, right_panel: Optional[QWidget]) -> None:
        central = QWidget()
        central.setObjectName("Canvas")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        central.setStyleSheet(f"#Canvas {{ background-color: {BG_CANVAS}; }}")
        self.setCentralWidget(central)
        main_lay = QVBoxLayout(central)
        main_lay.setContentsMargins(10, 10, 10, 4)
        main_lay.setSpacing(8)

        # Top Action Bar
        top_bar = QFrame()
        style_panel(top_bar, "TopBar")
        top_bar.setFixedHeight(52)
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(14, 6, 10, 6)
        top_lay.setSpacing(8)

        logo = QLabel()
        icon_path = PROJECT_ROOT / "assets" / "vietdub.ico"
        if icon_path.exists():
            logo.setPixmap(QIcon(str(icon_path)).pixmap(24, 24))
        self._brand_lbl = QLabel("VietDub Studio")
        self._brand_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")

        divider = QFrame()
        divider.setObjectName("Divider")
        divider.setFixedHeight(20)
        divider.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._project_lbl = QLabel(self.controller.state.name)
        self._project_lbl.setObjectName("BadgeNeutral")

        self._import_top_btn = QPushButton("＋  Import video")
        self._import_top_btn.setToolTip("Import video (Ctrl+I)")
        self._import_top_btn.clicked.connect(self._open_import_dialog)

        self._undo_top_btn = QPushButton("↶")
        self._undo_top_btn.setObjectName("IconBtn")
        self._undo_top_btn.setFixedSize(34, 34)
        self._undo_top_btn.setToolTip("Hoàn tác (Ctrl+Z)")
        self._undo_top_btn.clicked.connect(self.controller.undo)

        self._redo_top_btn = QPushButton("↷")
        self._redo_top_btn.setObjectName("IconBtn")
        self._redo_top_btn.setFixedSize(34, 34)
        self._redo_top_btn.setToolTip("Làm lại (Ctrl+Y)")
        self._redo_top_btn.clicked.connect(self.controller.redo)

        self._progress_bar = QProgressBar()
        self._progress_bar.setFixedWidth(160)
        self._progress_bar.setVisible(False)

        self._export_top_btn = QPushButton("⬇  Xuất video")
        self._export_top_btn.setObjectName("PrimaryBtn")
        self._export_top_btn.setToolTip("Xuất MP4 (Ctrl+E)")
        self._export_top_btn.setMinimumWidth(120)
        self._export_top_btn.clicked.connect(self._open_export_dialog)

        top_lay.addWidget(logo)
        top_lay.addWidget(self._brand_lbl)
        top_lay.addSpacing(6)
        top_lay.addWidget(divider)
        top_lay.addSpacing(6)
        top_lay.addWidget(self._project_lbl)
        top_lay.addStretch(1)
        top_lay.addWidget(self._progress_bar)
        top_lay.addWidget(self._undo_top_btn)
        top_lay.addWidget(self._redo_top_btn)
        top_lay.addSpacing(4)
        top_lay.addWidget(self._import_top_btn)
        top_lay.addWidget(self._export_top_btn)
        main_lay.addWidget(top_bar)

        # 4-Pane Splitter Layout
        self._v_splitter = QSplitter(Qt.Orientation.Vertical)
        self._top_splitter = QSplitter(Qt.Orientation.Horizontal)

        self.media_panel = MediaPanel(self.controller)
        self.video_player = VideoPlayerWidget()

        if right_panel is not None:
            self.chat_panel: QWidget = right_panel
        else:
            placeholder = QFrame()
            style_panel(placeholder)
            ph_lay = QVBoxLayout(placeholder)
            ph_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ph_lay.addWidget(QLabel("Gemini Hydrogen AI Chatbox\n(Kết nối ở Phase 3)"))
            self.chat_panel = placeholder

        self.timeline_widget = TimelineWidget(self.controller)

        self.media_panel.setMinimumWidth(270)
        self.video_player.setMinimumWidth(340)
        self.chat_panel.setMinimumWidth(320)

        self._top_splitter.addWidget(self.media_panel)
        self._top_splitter.addWidget(self.video_player)
        self._top_splitter.addWidget(self.chat_panel)
        self._top_splitter.setStretchFactor(0, 0)
        self._top_splitter.setStretchFactor(1, 1)
        self._top_splitter.setStretchFactor(2, 0)
        self._top_splitter.setSizes([320, 640, 440])
        self._top_splitter.setChildrenCollapsible(False)

        self._v_splitter.addWidget(self._top_splitter)
        self._v_splitter.addWidget(self.timeline_widget)
        self._v_splitter.setSizes([560, 280])
        self._v_splitter.setChildrenCollapsible(False)

        main_lay.addWidget(self._v_splitter, stretch=1)

        self._status = QStatusBar()
        self.setStatusBar(self._status)
        self._status.showMessage(f"Sẵn sàng | Preview backend: {self.video_player.backend_name}")

    def set_chat_panel(self, chat_panel: QWidget) -> None:
        """Replace right-pane widget with the wired Gemini ChatPanel."""
        old = self._top_splitter.widget(2)
        if old is not None:
            old.setParent(None)
            old.deleteLater()
        self.chat_panel = chat_panel
        self._top_splitter.addWidget(chat_panel)
        self._top_splitter.setSizes([330, 650, 440])

    def _bind_signals(self) -> None:
        q = Qt.ConnectionType.QueuedConnection
        self.media_panel.import_requested.connect(self.import_video_file)
        self.media_panel.import_audio_requested.connect(self.import_audio_file)
        self.video_player.position_changed.connect(self._on_player_position)
        self.timeline_widget.playhead_scrubbed.connect(self._on_timeline_scrubbed)
        self.timeline_widget.status_message.connect(self._status.showMessage)
        self.controller.state_changed.connect(self._on_state_changed, q)
        self.controller.task_progress.connect(self._on_task_progress, q)
        self.controller.error_occurred.connect(self._on_controller_error, q)

    @Slot(str)
    def _on_controller_error(self, msg: str) -> None:
        self._status.showMessage(f"Lỗi: {msg}")

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Z"), self, self.controller.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.controller.redo)
        QShortcut(QKeySequence("Ctrl+B"), self, self.timeline_widget.split_at_playhead)
        QShortcut(QKeySequence("Delete"), self, self.timeline_widget.delete_selected_clip)
        QShortcut(QKeySequence("Ctrl+I"), self, self._open_import_dialog)
        QShortcut(QKeySequence("Ctrl+E"), self, self._open_export_dialog)

        space_sc = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space_sc.activated.connect(self._on_space_pressed)

    def _on_space_pressed(self) -> None:
        from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QTextEdit

        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        self.video_player.toggle_play()

    def _on_player_position(self, sec: float) -> None:
        self._syncing_from_player = True
        try:
            self.controller.set_playhead(sec)
        finally:
            self._syncing_from_player = False

    def _on_timeline_scrubbed(self, sec: float) -> None:
        if self._syncing_from_player:
            return
        self.video_player.seek(sec)

    @staticmethod
    def _audio_preview_signature(state) -> str:
        """Compute a lightweight hash of audio/dubbing tracks to know when to refresh preview."""
        import hashlib
        import json

        primary = state.primary_video_asset()
        if not primary:
            return ""
        bgm = state.get_track("A1_BGM")
        dub = state.get_track("A2_Dub_VI")
        has_custom_audio = bool((bgm and bgm.clips) or (dub and dub.clips))
        if not has_custom_audio:
            return ""
        payload = {
            "src": primary.path,
            "bgm_muted": bgm.muted if bgm else False,
            "dub_muted": dub.muted if dub else False,
            "bgm_clips": [(c.asset_id, round(c.start_sec, 3), round(c.duration_sec, 3), c.volume) for c in (bgm.clips if bgm else [])],
            "dub_clips": [(c.asset_id, round(c.start_sec, 3), round(c.duration_sec, 3), c.volume) for c in (dub.clips if dub else [])],
            "mix": state.audio_mix.model_dump(),
        }
        return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:12]

    @Slot(object)
    def _on_state_changed(self, state) -> None:
        self._project_lbl.setText(state.name)
        self._undo_top_btn.setEnabled(self.controller.can_undo())
        self._redo_top_btn.setEnabled(self.controller.can_redo())

        # Always keep live preview subtitle overlay synchronized with T1_Subtitle
        sub_track = state.get_track("T1_Subtitle")
        live_subs = [] if (sub_track and sub_track.muted) else state.subtitles
        self.video_player.set_subtitles(live_subs)

        asset = state.primary_video_asset()
        if not asset:
            return

        audio_sig = self._audio_preview_signature(state)
        if audio_sig:
            if audio_sig != self._last_audio_sig:
                self._last_audio_sig = audio_sig
                self._pending_preview_state = state.model_copy(deep=True)
                self._pending_preview_sig = audio_sig
                # For long videos (>3 min) actively dubbing in batches, keep Timeline & Subtitles
                # updating live on every batch without spawning heavy 30-min MP4 remuxes mid-run.
                if not (self._task_in_progress and asset.duration_sec > 180.0):
                    self._preview_debounce.start()
        else:
            self._last_audio_sig = ""
            if asset.path != self._loaded_video_path:
                self._loaded_video_path = asset.path
                self.video_player.set_audio_mode(is_dubbed=False)
                self.video_player.load_video(asset.path, duration_sec=asset.duration_sec, fps=asset.fps)

    @Slot()
    def _launch_debounced_preview(self) -> None:
        if self._pending_preview_state is None or not self._pending_preview_sig:
            return
        if self._preview_busy:
            self._preview_queued = (self._pending_preview_state, self._pending_preview_sig)
            return
        self._refresh_dubbed_preview(self._pending_preview_state, self._pending_preview_sig)

    def _refresh_dubbed_preview(self, state_snapshot, audio_sig: str) -> None:
        """Mux dubbed audio + BGM into a cached preview MP4 (-c:v copy) so Play speaks Vietnamese."""
        self._preview_busy = True
        self._preview_gen += 1
        gen = self._preview_gen
        primary = state_snapshot.primary_video_asset()
        if not primary:
            self._preview_busy = False
            return
        preview_path = (
            PROJECT_ROOT
            / "workspace"
            / "cache"
            / state_snapshot.project_id
            / f"preview_{audio_sig}.mp4"
        )
        self._status.showMessage("Đang đồng bộ âm thanh lồng tiếng vào khung xem trước...")

        def _build() -> dict[str, Any]:
            if not preview_path.exists():
                build_preview_video(state_snapshot, preview_path)
            return {
                "path": str(preview_path),
                "gen": gen,
                "dur": primary.duration_sec,
                "fps": state_snapshot.fps,
            }

        worker = WorkerRunnable(_build)
        worker.signals.finished.connect(self._on_preview_worker_done, Qt.ConnectionType.QueuedConnection)
        worker.signals.error.connect(self._on_preview_worker_error, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    def _drain_queued_preview(self) -> None:
        self._preview_busy = False
        if self._preview_queued is not None:
            q_state, q_sig = self._preview_queued
            self._preview_queued = None
            self._refresh_dubbed_preview(q_state, q_sig)

    @Slot(object)
    def _on_preview_worker_done(self, payload: dict[str, Any]) -> None:
        if payload.get("gen") != self._preview_gen:
            self._drain_queued_preview()
            return
        preview_path = str(payload["path"])
        cur_pos = self.controller.state.playhead_sec
        self._loaded_video_path = preview_path
        self.video_player.set_audio_mode(is_dubbed=True)
        self.video_player.load_video(preview_path, duration_sec=float(payload["dur"]), fps=float(payload["fps"]))
        if cur_pos > 0.05:
            self.video_player.seek(cur_pos)
        self._status.showMessage("Đã đồng bộ giọng lồng tiếng Tiếng Việt vào Preview — bấm ▶ để nghe!")
        self._drain_queued_preview()

    @Slot(str)
    def _on_preview_worker_error(self, err: str) -> None:
        self._status.showMessage(f"Không thể tạo preview lồng tiếng: {err}")
        self._drain_queued_preview()

    @Slot(str, int)
    def _on_task_progress(self, msg: str, pct: int) -> None:
        self._status.showMessage(msg)
        if 0 < pct < 100:
            self._task_in_progress = True
            self._progress_bar.setVisible(True)
            self._progress_bar.setValue(pct)
        else:
            was_busy = self._task_in_progress
            self._task_in_progress = False
            self._progress_bar.setVisible(False)
            if was_busy and self._pending_preview_state is not None and self._pending_preview_sig:
                self._preview_debounce.start()

    def _open_import_dialog(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Import Video (.mp4)",
            "",
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm);;All Files (*.*)",
        )
        if fpath:
            self.import_video_file(fpath)

    def import_video_file(self, path: str) -> None:
        """Probe video via ffprobe and import into ProjectController."""
        try:
            info = probe_media(path)
            self.controller.import_video(
                path=path,
                duration_sec=info["duration_sec"] or 1.0,
                width=info["width"] or 1080,
                height=info["height"] or 1920,
                fps=info["fps"] or 30.0,
                has_audio=info["has_audio"],
            )
            self._status.showMessage(
                f"Đã import: {Path(path).name} ({info['width']}x{info['height']}, {info['duration_sec']:.2f}s)"
            )
        except Exception as exc:
            self._status.showMessage(f"Import thất bại: {exc}")
            QMessageBox.warning(self, "Lỗi Import Video", str(exc))

    @Slot(str)
    def _prompt_export_path_on_gui(self, suggested_name: str) -> None:
        base_dir = Path(self._last_export_dir)
        if not base_dir.exists():
            base_dir = Path.home()
        initial = str(base_dir / (suggested_name or f"{self.controller.state.name}_vietdub.mp4"))
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Chọn nơi lưu Video MP4",
            initial,
            "MP4 Video (*.mp4)",
        )
        if out_path:
            self._last_export_dir = str(Path(out_path).parent)
            self._picked_export_path = out_path
        else:
            self._picked_export_path = None

    def pick_export_path_blocking(self, suggested_name: str) -> Optional[str]:
        """Thread-safe Save File dialog callable from either GUI thread or AI worker thread."""
        self._picked_export_path = None
        if QThread.currentThread() == self.thread():
            self._prompt_export_path_on_gui(suggested_name)
        else:
            from PySide6.QtCore import Q_ARG

            QMetaObject.invokeMethod(
                self,
                "_prompt_export_path_on_gui",
                Qt.ConnectionType.BlockingQueuedConnection,
                Q_ARG(str, suggested_name),
            )
        return self._picked_export_path

    def import_audio_file(self, path: str, track_id: str = "A1_BGM") -> None:
        """Probe external music/audio file and insert onto A1_BGM (or A2_Dub_VI)."""
        try:
            info = probe_media(path)
            if not info.get("has_audio"):
                raise ValueError("File âm thanh không hợp lệ hoặc không có luồng audio.")
            self.controller.import_audio(
                path=path,
                duration_sec=info["duration_sec"] or 1.0,
                track_id=track_id,
                start_sec=0.0,
                replace_existing=True,
            )
            self._status.showMessage(
                f"Đã chèn âm thanh: {Path(path).name} ({info['duration_sec']:.2f}s) vào {track_id}"
            )
        except Exception as exc:
            self._status.showMessage(f"Chèn âm thanh thất bại: {exc}")
            QMessageBox.warning(self, "Lỗi Chèn Âm Thanh", str(exc))

    def _open_export_dialog(self) -> None:
        if not self.controller.state.primary_video_asset():
            QMessageBox.information(self, "Chưa có video", "Vui lòng import video trước khi xuất.")
            return
        default_name = f"{self.controller.state.name}_vietdub.mp4"
        out_path = self.pick_export_path_blocking(default_name)
        if not out_path:
            return
        self.start_export(out_path)

    def start_export(self, output_path: str) -> None:
        st_snapshot = self.controller.state.model_copy(deep=True)
        res_str = f"{st_snapshot.width}x{st_snapshot.height}"
        fps_int = int(round(st_snapshot.fps or 30))

        self._export_top_btn.setEnabled(False)
        self._progress_bar.setVisible(True)
        self._progress_bar.setValue(10)
        self._status.showMessage("Đang xuất video...")

        def _do_export() -> dict[str, Any]:
            return export_project(
                st_snapshot,
                output_path,
                resolution=res_str,
                fps=fps_int,
            )

        self._pending_export_path = output_path
        worker = WorkerRunnable(_do_export)
        worker.signals.finished.connect(self._on_export_worker_done, Qt.ConnectionType.QueuedConnection)
        worker.signals.error.connect(self._on_export_error, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot(object)
    def _on_export_worker_done(self, info: dict[str, Any]) -> None:
        self._export_top_btn.setEnabled(True)
        self._progress_bar.setVisible(False)
        msg = f"Xuất thành công: {self._pending_export_path} ({info.get('duration_sec', 0):.2f}s)"
        self._status.showMessage(msg)

    @Slot(str)
    def _on_export_error(self, err: str) -> None:
        self._export_top_btn.setEnabled(True)
        self._progress_bar.setVisible(False)
        self._status.showMessage(f"Xuất video thất bại: {err}")
        QMessageBox.critical(self, "Lỗi Export MP4", err)

    def closeEvent(self, event) -> None:
        agent_ref = getattr(self, "_agent_ref", None)
        if agent_ref is not None:
            try:
                agent_ref.cancel()
            except Exception:
                pass
        super().closeEvent(event)
