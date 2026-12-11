"""Top-Left Media Bin (drag-and-drop .mp4 import) and compact, zero-horizontal-scroll Inspector."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.controller import ProjectController
from core.state import BlurBox, ProjectState
from core.tts_engine import TTS_ENGINES, get_voice_catalog, get_voice_catalog_by_gender
from ui.voice_demo import VoiceDemoPlayer
from ui.theme import (
    ACCENT_CYAN,
    ACCENT_SOFT,
    BG_CARD,
    BORDER_STRONG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    style_panel,
)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

SUBTITLE_FONTS = [
    "Arial",
    "Segoe UI",
    "Tahoma",
    "Times New Roman",
    "Verdana",
    "Consolas",
]

BG_STYLE_OPTIONS: list[tuple[str, str]] = [
    ("black_translucent", "Nền đen mờ trong suốt"),
    ("black_solid", "Nền đen đặc"),
    ("white_translucent", "Nền trắng mờ trong suốt"),
    ("white_solid", "Nền trắng đặc"),
    ("none", "Không nền (chỉ viền)"),
]

ANIMATION_OPTIONS: list[tuple[str, str]] = [
    ("none", "Hiện bình thường"),
    ("typewriter", "Chữ chạy ra từ từ"),
    ("fade", "Hiện mờ dần (Fade)"),
    ("pop", "Nảy phóng to (Pop)"),
]


class _DropZoneFrame(QFrame):
    """Drag-and-drop zone accepting local video and audio files from Windows Explorer."""

    file_dropped = Signal(str)
    audio_dropped = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(86)
        self._set_hover_style(False)

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(4)

        icon = QLabel("🎞")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet("font-size: 20px;")

        lbl = QLabel("Kéo thả video (.mp4) hoặc nhạc (.mp3/.wav)\nhoặc bấm nút Import bên dưới")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")

        lay.addWidget(icon)
        lay.addWidget(lbl)

    def _set_hover_style(self, active: bool) -> None:
        border = ACCENT_CYAN if active else BORDER_STRONG
        bg = ACCENT_SOFT if active else BG_CARD
        self.setStyleSheet(
            f"#DropZone {{ background-color: {bg}; border: 1px dashed {border}; border-radius: 10px; }}"
        )

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                ext = Path(url.toLocalFile()).suffix.lower()
                if ext in VIDEO_EXTS or ext in AUDIO_EXTS:
                    self._set_hover_style(True)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_hover_style(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._set_hover_style(False)
        for url in event.mimeData().urls():
            fpath = url.toLocalFile()
            ext = Path(fpath).suffix.lower()
            if ext in VIDEO_EXTS:
                self.file_dropped.emit(fpath)
                event.acceptProposedAction()
                return
            if ext in AUDIO_EXTS:
                self.audio_dropped.emit(fpath)
                event.acceptProposedAction()
                return


class MediaPanel(QWidget):
    """Top-Left panel housing Media Bin, Subtitle List, and zero-horizontal-scroll Inspector."""

    import_requested = Signal(str)
    import_audio_requested = Signal(str)

    def __init__(self, controller: ProjectController, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        style_panel(self)
        self.controller = controller
        self._updating_ui = False
        self._voice_demo = VoiceDemoPlayer(parent=self)
        self._voice_demo.demo_loading.connect(self._on_demo_loading)
        self._voice_demo.demo_playing.connect(self._on_demo_playing)
        self._voice_demo.demo_finished.connect(self._on_demo_finished)
        self._voice_demo.demo_error.connect(self._on_demo_error)

        self._init_ui()
        q = Qt.ConnectionType.QueuedConnection
        self.controller.state_changed.connect(self._refresh_from_state, q)
        self.controller.selection_changed.connect(self._on_selection_changed, q)
        self._refresh_from_state(self.controller.state)

    @Slot(str, str)
    def _on_selection_changed(self, _track_id: str, _clip_id: str) -> None:
        self._refresh_from_state(self.controller.state)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs)

        # --- Tab 1: Media Bin ---
        bin_tab = QWidget()
        bin_lay = QVBoxLayout(bin_tab)
        bin_lay.setContentsMargins(0, 8, 0, 0)
        bin_lay.setSpacing(10)

        self._drop_zone = _DropZoneFrame()
        self._drop_zone.file_dropped.connect(self.import_requested.emit)
        self._drop_zone.audio_dropped.connect(self.import_audio_requested.emit)

        self._import_btn = QPushButton("＋  Import Video (.mp4)")
        self._import_btn.setObjectName("PrimaryBtn")
        self._import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._import_btn.clicked.connect(self._pick_file)

        self._import_audio_btn = QPushButton("🎵  Chèn nhạc nền / Âm thanh (.mp3, .wav)")
        self._import_audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._import_audio_btn.setToolTip("Chèn file nhạc hoặc âm thanh bên ngoài vào track A1 BGM")
        self._import_audio_btn.clicked.connect(self._pick_audio_file)

        res_hdr = QLabel("Tài nguyên dự án")
        res_hdr.setObjectName("Muted")

        self._asset_list = QListWidget()
        self._asset_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._asset_list.setToolTip("Danh sách tài nguyên video / audio trong dự án")

        bin_lay.addWidget(self._drop_zone)
        bin_lay.addWidget(self._import_btn)
        bin_lay.addWidget(self._import_audio_btn)
        bin_lay.addWidget(res_hdr)
        bin_lay.addWidget(self._asset_list, stretch=1)
        self._tabs.addTab(bin_tab, "Media Bin")

        # --- Tab 2: Inspector (Zero horizontal scrollbar) ---
        self._insp_scroll = QScrollArea()
        self._insp_scroll.setWidgetResizable(True)
        self._insp_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._insp_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._insp_widget = QWidget()
        self._insp_widget.setMinimumWidth(0)
        self._insp_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        insp_lay = QVBoxLayout(self._insp_widget)
        insp_lay.setContentsMargins(2, 8, 6, 4)
        insp_lay.setSpacing(10)

        # 1. Clip / Subtitle section (compact grid)
        self._clip_group = QGroupBox("Clip · Phụ đề")
        clip_lay = QVBoxLayout(self._clip_group)
        clip_lay.setContentsMargins(10, 12, 10, 10)
        clip_lay.setSpacing(6)

        self._clip_name_lbl = QLabel("Chưa chọn clip")
        self._clip_name_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: 600;")
        self._clip_name_lbl.setWordWrap(True)
        clip_lay.addWidget(self._clip_name_lbl)

        time_row = QHBoxLayout()
        time_row.setSpacing(6)
        self._clip_start_spin = QDoubleSpinBox()
        self._clip_start_spin.setRange(0.0, 999.9)
        self._clip_start_spin.setSingleStep(0.1)
        self._clip_start_spin.setSuffix("s")
        self._clip_start_spin.setMinimumWidth(0)
        self._clip_start_spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._clip_dur_spin = QDoubleSpinBox()
        self._clip_dur_spin.setRange(0.1, 999.9)
        self._clip_dur_spin.setSingleStep(0.1)
        self._clip_dur_spin.setSuffix("s")
        self._clip_dur_spin.setMinimumWidth(0)
        self._clip_dur_spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        start_col = QVBoxLayout()
        start_col.setSpacing(2)
        start_col.addWidget(QLabel("Bắt đầu"))
        start_col.addWidget(self._clip_start_spin)

        dur_col = QVBoxLayout()
        dur_col.setSpacing(2)
        dur_col.addWidget(QLabel("Thời lượng"))
        dur_col.addWidget(self._clip_dur_spin)

        time_row.addLayout(start_col, stretch=1)
        time_row.addLayout(dur_col, stretch=1)
        clip_lay.addLayout(time_row)

        clip_lay.addWidget(QLabel("Nội dung phụ đề"))
        self._sub_text_edit = QTextEdit()
        self._sub_text_edit.setFixedHeight(54)
        self._sub_text_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._sub_text_edit.setPlaceholderText("Nội dung phụ đề Tiếng Việt...")
        clip_lay.addWidget(self._sub_text_edit)

        style_grid = QGridLayout()
        style_grid.setSpacing(6)
        self._sub_size_spin = QSpinBox()
        self._sub_size_spin.setRange(18, 140)
        self._sub_size_spin.setValue(56)
        self._sub_size_spin.setMinimumWidth(0)
        self._sub_size_spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._sub_pos_combo = QComboBox()
        self._sub_pos_combo.addItems(["bottom", "middle", "top"])
        self._sub_pos_combo.setMinimumWidth(0)
        self._sub_pos_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._sub_pos_combo.setMinimumContentsLength(4)
        self._sub_pos_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._sub_color_edit = QLineEdit("#FFFFFF")
        self._sub_color_edit.setMinimumWidth(0)
        self._sub_color_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._color_pick_btn = QPushButton("🎨")
        self._color_pick_btn.setFixedWidth(30)
        self._color_pick_btn.setToolTip("Chọn màu chữ phụ đề")
        self._color_pick_btn.clicked.connect(self._pick_sub_color)

        color_row = QHBoxLayout()
        color_row.setSpacing(3)
        color_row.addWidget(self._sub_color_edit, stretch=1)
        color_row.addWidget(self._color_pick_btn)

        style_grid.addWidget(QLabel("Cỡ chữ"), 0, 0)
        style_grid.addWidget(QLabel("Vị trí"), 0, 1)
        style_grid.addWidget(QLabel("Màu chữ"), 0, 2)
        style_grid.addWidget(self._sub_size_spin, 1, 0)
        style_grid.addWidget(self._sub_pos_combo, 1, 1)
        style_grid.addLayout(color_row, 1, 2)
        style_grid.setColumnStretch(0, 1)
        style_grid.setColumnStretch(1, 1)
        style_grid.setColumnStretch(2, 1)
        clip_lay.addLayout(style_grid)

        adv_grid = QGridLayout()
        adv_grid.setSpacing(6)
        self._sub_font_combo = QComboBox()
        self._sub_font_combo.addItems(SUBTITLE_FONTS)
        self._sub_font_combo.setMinimumWidth(0)
        self._sub_font_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._sub_font_combo.setMinimumContentsLength(5)
        self._sub_font_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._sub_bg_combo = QComboBox()
        for bg_id, bg_label in BG_STYLE_OPTIONS:
            self._sub_bg_combo.addItem(bg_label, bg_id)
        self._sub_bg_combo.setMinimumWidth(0)
        self._sub_bg_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._sub_bg_combo.setMinimumContentsLength(6)
        self._sub_bg_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._sub_anim_combo = QComboBox()
        for anim_id, anim_label in ANIMATION_OPTIONS:
            self._sub_anim_combo.addItem(anim_label, anim_id)
        self._sub_anim_combo.setMinimumWidth(0)
        self._sub_anim_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._sub_anim_combo.setMinimumContentsLength(6)
        self._sub_anim_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        adv_grid.addWidget(QLabel("Font chữ"), 0, 0)
        adv_grid.addWidget(QLabel("Nền phụ đề"), 0, 1)
        adv_grid.addWidget(self._sub_font_combo, 1, 0)
        adv_grid.addWidget(self._sub_bg_combo, 1, 1)
        adv_grid.addWidget(QLabel("Hiệu ứng chữ"), 2, 0, 1, 2)
        adv_grid.addWidget(self._sub_anim_combo, 3, 0, 1, 2)
        adv_grid.setColumnStretch(0, 1)
        adv_grid.setColumnStretch(1, 1)
        clip_lay.addLayout(adv_grid)

        apply_row = QHBoxLayout()
        apply_row.setSpacing(6)
        self._apply_clip_btn = QPushButton("Áp dụng câu này")
        self._apply_clip_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._apply_clip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_clip_btn.clicked.connect(self._apply_selected_changes)

        self._apply_all_sub_btn = QPushButton("Áp dụng tất cả")
        self._apply_all_sub_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._apply_all_sub_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_all_sub_btn.setToolTip("Áp dụng Font, Màu, Nền, Hiệu ứng và Vị trí cho toàn bộ phụ đề")
        self._apply_all_sub_btn.clicked.connect(self._apply_style_to_all_subtitles)

        apply_row.addWidget(self._apply_clip_btn, stretch=1)
        apply_row.addWidget(self._apply_all_sub_btn, stretch=1)
        clip_lay.addLayout(apply_row)
        insp_lay.addWidget(self._clip_group)

        # 2. Audio Mix & TTS section (no '&' mnemonic underline!)
        mix_group = QGroupBox("Âm thanh · Giọng đọc")
        mix_lay = QVBoxLayout(mix_group)
        mix_lay.setContentsMargins(10, 12, 10, 10)
        mix_lay.setSpacing(6)

        bgm_row = QHBoxLayout()
        bgm_row.setSpacing(6)
        bgm_lbl = QLabel("Nhạc nền")
        bgm_lbl.setFixedWidth(58)
        self._bgm_slider = QSlider(Qt.Orientation.Horizontal)
        self._bgm_slider.setRange(0, 150)
        self._bgm_slider.setValue(35)
        self._bgm_slider.setMinimumWidth(0)
        self._bgm_val_lbl = QLabel("35%")
        self._bgm_val_lbl.setFixedWidth(36)
        self._bgm_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._bgm_slider.valueChanged.connect(lambda v: self._bgm_val_lbl.setText(f"{v}%"))
        bgm_row.addWidget(bgm_lbl)
        bgm_row.addWidget(self._bgm_slider, stretch=1)
        bgm_row.addWidget(self._bgm_val_lbl)
        mix_lay.addLayout(bgm_row)

        dub_row = QHBoxLayout()
        dub_row.setSpacing(6)
        dub_lbl = QLabel("Giọng đọc")
        dub_lbl.setFixedWidth(58)
        self._dub_slider = QSlider(Qt.Orientation.Horizontal)
        self._dub_slider.setRange(0, 150)
        self._dub_slider.setValue(100)
        self._dub_slider.setMinimumWidth(0)
        self._dub_val_lbl = QLabel("100%")
        self._dub_val_lbl.setFixedWidth(36)
        self._dub_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._dub_slider.valueChanged.connect(lambda v: self._dub_val_lbl.setText(f"{v}%"))
        dub_row.addWidget(dub_lbl)
        dub_row.addWidget(self._dub_slider, stretch=1)
        dub_row.addWidget(self._dub_val_lbl)
        mix_lay.addLayout(dub_row)

        self._duck_chk = QCheckBox("Auto-Ducking (giảm BGM)")
        self._duck_chk.setChecked(True)
        self._duck_chk.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._duck_chk.setToolTip("Auto-Ducking: tự động giảm âm lượng nhạc nền khi có giọng đọc Tiếng Việt")
        mix_lay.addWidget(self._duck_chk)

        self._apply_mix_btn = QPushButton("Cập nhật Mix")
        self._apply_mix_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._apply_mix_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_mix_btn.clicked.connect(self._apply_mix)
        mix_lay.addWidget(self._apply_mix_btn)

        tts_grid = QGridLayout()
        tts_grid.setSpacing(6)
        self._engine_combo = QComboBox()
        for eng_id, eng_label in TTS_ENGINES:
            self._engine_combo.addItem(eng_label, eng_id)
        self._engine_combo.setMinimumWidth(0)
        self._engine_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._engine_combo.setMinimumContentsLength(5)
        self._engine_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._engine_combo.currentIndexChanged.connect(self._on_engine_changed)

        self._voice_combo = QComboBox()
        self._voice_combo.setMinimumWidth(0)
        self._voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._voice_combo.setMinimumContentsLength(6)
        self._voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._voice_combo.currentIndexChanged.connect(self._save_tts_prefs)

        self._demo_voice_btn = QPushButton("🔊")
        self._demo_voice_btn.setObjectName("IconBtn")
        self._demo_voice_btn.setFixedSize(26, 26)
        self._demo_voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_voice_btn.setToolTip("Nghe thử demo 1 câu ngẫu nhiên bằng giọng đang chọn")
        self._demo_voice_btn.clicked.connect(lambda: self._play_voice_demo("single"))

        self._voice_lbl = QLabel("Giọng đọc")
        tts_grid.addWidget(QLabel("TTS Engine"), 0, 0)
        tts_grid.addWidget(self._voice_lbl, 0, 1)
        tts_grid.addWidget(self._engine_combo, 1, 0)
        tts_grid.addWidget(self._voice_combo, 1, 1)
        tts_grid.addWidget(self._demo_voice_btn, 1, 2)
        tts_grid.setColumnStretch(0, 1)
        tts_grid.setColumnStretch(1, 2)
        mix_lay.addLayout(tts_grid)

        self._gender_voice_box = QWidget()
        gv_grid = QGridLayout(self._gender_voice_box)
        gv_grid.setContentsMargins(0, 0, 0, 0)
        gv_grid.setSpacing(4)
        self._male_voice_combo = QComboBox()
        self._male_voice_combo.setMinimumWidth(0)
        self._male_voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._male_voice_combo.setMinimumContentsLength(5)
        self._male_voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._male_voice_combo.currentIndexChanged.connect(self._save_tts_prefs)

        self._demo_male_btn = QPushButton("🔊")
        self._demo_male_btn.setObjectName("IconBtn")
        self._demo_male_btn.setFixedSize(24, 24)
        self._demo_male_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_male_btn.setToolTip("Nghe thử demo giọng Nam")
        self._demo_male_btn.clicked.connect(lambda: self._play_voice_demo("male"))

        self._female_voice_combo = QComboBox()
        self._female_voice_combo.setMinimumWidth(0)
        self._female_voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._female_voice_combo.setMinimumContentsLength(5)
        self._female_voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._female_voice_combo.currentIndexChanged.connect(self._save_tts_prefs)

        self._demo_female_btn = QPushButton("🔊")
        self._demo_female_btn.setObjectName("IconBtn")
        self._demo_female_btn.setFixedSize(24, 24)
        self._demo_female_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_female_btn.setToolTip("Nghe thử demo giọng Nữ")
        self._demo_female_btn.clicked.connect(lambda: self._play_voice_demo("female"))

        gv_grid.addWidget(QLabel("Giọng Nam"), 0, 0)
        gv_grid.addWidget(QLabel("Giọng Nữ"), 0, 2)
        gv_grid.addWidget(self._male_voice_combo, 1, 0)
        gv_grid.addWidget(self._demo_male_btn, 1, 1)
        gv_grid.addWidget(self._female_voice_combo, 1, 2)
        gv_grid.addWidget(self._demo_female_btn, 1, 3)
        gv_grid.setColumnStretch(0, 1)
        gv_grid.setColumnStretch(2, 1)
        mix_lay.addWidget(self._gender_voice_box)

        self._demo_status_lbl = QLabel("")
        self._demo_status_lbl.setWordWrap(True)
        self._demo_status_lbl.setStyleSheet(f"font-size: 11px; color: {ACCENT_CYAN};")
        self._demo_status_lbl.setVisible(False)
        mix_lay.addWidget(self._demo_status_lbl)

        self._populate_voices("edge_tts")

        self._auto_speaker_chk = QCheckBox("Tự nhận diện Nam/Nữ && phân giọng nhân vật")
        self._auto_speaker_chk.setChecked(True)
        self._auto_speaker_chk.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._auto_speaker_chk.setToolTip(
            "Bật: tự nhận diện Nam/Nữ và dùng 2 ô chọn giọng Nam/Nữ riêng. Tắt: chỉ dùng 1 ô chọn giọng."
        )
        self._auto_speaker_chk.toggled.connect(self._save_dub_options)
        mix_lay.addWidget(self._auto_speaker_chk)
        self._update_voice_visibility(True)

        self._speaker_cast_lbl = QLabel("Nhân vật: Chưa phân tích")
        self._speaker_cast_lbl.setObjectName("Muted")
        self._speaker_cast_lbl.setWordWrap(True)
        mix_lay.addWidget(self._speaker_cast_lbl)
        insp_lay.addWidget(mix_group)

        # 3. Hardsub Mask quick box
        blur_group = QGroupBox("Che Hardsub")
        blur_lay = QHBoxLayout(blur_group)
        blur_lay.setContentsMargins(10, 12, 10, 10)
        blur_lay.setSpacing(6)
        self._add_blur_btn = QPushButton("＋ Blur đáy")
        self._add_blur_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._add_blur_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_blur_btn.clicked.connect(
            lambda: self.controller.add_blur_box(BlurBox(x=0.05, y=0.78, width=0.90, height=0.14))
        )
        self._clear_blur_btn = QPushButton("Xóa")
        self._clear_blur_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._clear_blur_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_blur_btn.clicked.connect(self.controller.clear_blur_boxes)
        self._blur_count_lbl = QLabel("0 vùng")
        self._blur_count_lbl.setObjectName("BadgeNeutral")
        blur_lay.addWidget(self._add_blur_btn, stretch=2)
        blur_lay.addWidget(self._clear_blur_btn, stretch=1)
        blur_lay.addWidget(self._blur_count_lbl)
        insp_lay.addWidget(blur_group)

        insp_lay.addStretch(1)
        self._insp_scroll.setWidget(self._insp_widget)
        self._tabs.addTab(self._insp_scroll, "Inspector")

        # --- Tab 3: Subtitle List (quick jump & review) ---
        sub_tab = QWidget()
        sub_lay = QVBoxLayout(sub_tab)
        sub_lay.setContentsMargins(0, 8, 0, 0)
        sub_lay.setSpacing(6)
        sub_hint = QLabel("Bấm vào từng câu để nhảy tới mốc thời gian và chỉnh sửa:")
        sub_hint.setObjectName("Muted")
        sub_hint.setWordWrap(True)
        self._sub_list = QListWidget()
        self._sub_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._sub_list.setWordWrap(True)
        self._sub_list.itemClicked.connect(self._on_subtitle_list_clicked)
        sub_lay.addWidget(sub_hint)
        sub_lay.addWidget(self._sub_list, stretch=1)
        self._tabs.addTab(sub_tab, "Phụ đề")

    def _on_subtitle_list_clicked(self, item: QListWidgetItem) -> None:
        seg_id = item.data(Qt.ItemDataRole.UserRole)
        seg = next((s for s in self.controller.state.subtitles if s.id == seg_id), None)
        if seg:
            self.controller.set_playhead(seg.start_sec)
            self.controller.select_clip("T1_Subtitle", f"subclip_{seg.id}")
            self._tabs.setCurrentIndex(1)

    @property
    def inspector_scroll(self) -> QScrollArea:
        return self._insp_scroll

    def show_inspector_tab(self) -> None:
        self._tabs.setCurrentIndex(1)

    def _pick_file(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn video đầu vào",
            "",
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm);;All Files (*.*)",
        )
        if fpath:
            self.import_requested.emit(fpath)

    def _pick_audio_file(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file nhạc nền / âm thanh",
            "",
            "Audio Files (*.mp3 *.wav *.m4a *.aac *.ogg *.flac);;All Files (*.*)",
        )
        if fpath:
            self.import_audio_requested.emit(fpath)

    def _pick_sub_color(self) -> None:
        cur = QColor(self._sub_color_edit.text().strip() or "#FFFFFF")
        chosen = QColorDialog.getColor(cur, self, "Chọn màu chữ phụ đề")
        if chosen.isValid():
            self._sub_color_edit.setText(chosen.name().upper())

    def _populate_voices(self, engine: str) -> None:
        self._voice_combo.blockSignals(True)
        self._voice_combo.clear()
        for vid, vlabel in get_voice_catalog(engine):
            self._voice_combo.addItem(vlabel, vid)
        self._voice_combo.blockSignals(False)

        self._male_voice_combo.blockSignals(True)
        self._male_voice_combo.clear()
        for vid, vlabel in get_voice_catalog_by_gender(engine, "male"):
            self._male_voice_combo.addItem(vlabel, vid)
        self._male_voice_combo.blockSignals(False)

        self._female_voice_combo.blockSignals(True)
        self._female_voice_combo.clear()
        for vid, vlabel in get_voice_catalog_by_gender(engine, "female"):
            self._female_voice_combo.addItem(vlabel, vid)
        self._female_voice_combo.blockSignals(False)

    def _update_voice_visibility(self, auto_speaker: bool) -> None:
        self._voice_lbl.setVisible(not auto_speaker)
        self._voice_combo.setVisible(not auto_speaker)
        self._demo_voice_btn.setVisible(not auto_speaker)
        self._gender_voice_box.setVisible(auto_speaker)

    def _play_voice_demo(self, target: str) -> None:
        engine = self._engine_combo.currentData() or "edge_tts"
        if target == "male":
            combo = self._male_voice_combo
        elif target == "female":
            combo = self._female_voice_combo
        else:
            combo = self._voice_combo
        vid = combo.currentData() or ""
        vlabel = combo.currentText() or vid
        if vid:
            self._voice_demo.play_demo(engine=engine, voice=vid, voice_label=vlabel)

    @Slot(str)
    def _on_demo_loading(self, voice_label: str) -> None:
        self._demo_status_lbl.setVisible(True)
        self._demo_status_lbl.setText(f"⏳ Đang tạo demo giọng {voice_label}...")

    @Slot(str, str)
    def _on_demo_playing(self, voice_label: str, sample_text: str) -> None:
        self._demo_status_lbl.setVisible(True)
        self._demo_status_lbl.setText(f'🔊 {voice_label}: "{sample_text}"')

    @Slot()
    def _on_demo_finished(self) -> None:
        self._demo_status_lbl.setVisible(False)

    @Slot(str)
    def _on_demo_error(self, err: str) -> None:
        self._demo_status_lbl.setVisible(True)
        self._demo_status_lbl.setText(f"⚠ Lỗi nghe thử: {err[:120]}")

    def _on_engine_changed(self, _idx: int) -> None:
        engine = self._engine_combo.currentData() or "edge_tts"
        self._populate_voices(engine)
        self._save_tts_prefs()

    def _save_tts_prefs(self, _idx: int = 0) -> None:
        if self._updating_ui:
            return
        self.controller.set_tts_preferences(
            engine=self._engine_combo.currentData() or "edge_tts",
            voice=self._voice_combo.currentData() or "",
            male_voice=self._male_voice_combo.currentData() or "",
            female_voice=self._female_voice_combo.currentData() or "",
        )

    def _save_dub_options(self) -> None:
        if self._updating_ui:
            return
        auto_spk = self._auto_speaker_chk.isChecked()
        self._update_voice_visibility(auto_spk)
        self.controller.set_dubbing_options(
            auto_speaker_dubbing=auto_spk,
        )

    def _apply_mix(self) -> None:
        self.controller.update_audio_mix(
            bgm_volume=self._bgm_slider.value() / 100.0,
            dub_volume=self._dub_slider.value() / 100.0,
            auto_ducking=self._duck_chk.isChecked(),
        )

    def _apply_selected_changes(self) -> None:
        st = self.controller.state
        if not st.selected_track_id or not st.selected_clip_id:
            return
        track = st.get_track(st.selected_track_id)
        if not track:
            return
        clip = next((c for c in track.clips if c.id == st.selected_clip_id), None)
        if not clip:
            return
        new_s = self._clip_start_spin.value()
        new_d = self._clip_dur_spin.value()
        if abs(new_s - clip.start_sec) > 1e-3 or abs(new_d - clip.duration_sec) > 1e-3:
            self.controller.trim_clip(track.id, clip.id, new_s, new_s + new_d)

        if track.id == "T1_Subtitle":
            seg_id = clip.metadata.get("segment_id") or clip.asset_id
            self.controller.update_subtitle(
                segment_id=seg_id,
                new_text=self._sub_text_edit.toPlainText().strip(),
                font_size=self._sub_size_spin.value(),
                color=self._sub_color_edit.text().strip() or "#FFFFFF",
                position=self._sub_pos_combo.currentText(),
                font_name=self._sub_font_combo.currentText(),
                bg_style=self._sub_bg_combo.currentData() or "black_translucent",
                animation=self._sub_anim_combo.currentData() or "none",
            )

    def _apply_style_to_all_subtitles(self) -> None:
        if not self.controller.state.subtitles:
            return
        self.controller.update_subtitle(
            segment_id="all",
            font_size=self._sub_size_spin.value(),
            color=self._sub_color_edit.text().strip() or "#FFFFFF",
            position=self._sub_pos_combo.currentText(),
            font_name=self._sub_font_combo.currentText(),
            bg_style=self._sub_bg_combo.currentData() or "black_translucent",
            animation=self._sub_anim_combo.currentData() or "none",
        )

    @Slot(object)
    def _refresh_from_state(self, state: ProjectState) -> None:
        self._updating_ui = True
        try:
            self._asset_list.clear()
            for asset in state.assets.values():
                dims = f"{asset.width}x{asset.height} · " if asset.width else ""
                item = QListWidgetItem(f"🎬  {asset.filename}\n      {dims}{asset.duration_sec:.2f}s")
                self._asset_list.addItem(item)

            self._sub_list.clear()
            for idx, seg in enumerate(state.subtitles, 1):
                spk_badge = ""
                if seg.speaker_id:
                    short_v = seg.voice_id.replace("vi-VN-", "").replace("Neural", "") if seg.voice_id else ""
                    spk_badge = f" · {seg.speaker_id} ({short_v})" if short_v else f" · {seg.speaker_id}"
                s_item = QListWidgetItem(
                    f"#{idx:02d}  [{seg.start_sec:04.1f}s → {seg.end_sec:04.1f}s]{spk_badge}\n{seg.vi_text}"
                )
                s_item.setData(Qt.ItemDataRole.UserRole, seg.id)
                self._sub_list.addItem(s_item)

            bgm_pct = int(round(state.audio_mix.bgm_volume * 100))
            dub_pct = int(round(state.audio_mix.dub_volume * 100))
            self._bgm_slider.setValue(bgm_pct)
            self._bgm_val_lbl.setText(f"{bgm_pct}%")
            self._dub_slider.setValue(dub_pct)
            self._dub_val_lbl.setText(f"{dub_pct}%")
            self._duck_chk.setChecked(state.audio_mix.auto_ducking)
            self._blur_count_lbl.setText(f"{len(state.blur_boxes)} vùng")

            eng_idx = self._engine_combo.findData(state.tts_engine)
            if eng_idx >= 0 and self._engine_combo.currentIndex() != eng_idx:
                self._engine_combo.setCurrentIndex(eng_idx)
                self._populate_voices(state.tts_engine)
            if state.tts_voice:
                idx = self._voice_combo.findData(state.tts_voice)
                if idx >= 0:
                    self._voice_combo.setCurrentIndex(idx)
            if getattr(state, "tts_male_voice", ""):
                idx = self._male_voice_combo.findData(state.tts_male_voice)
                if idx >= 0:
                    self._male_voice_combo.setCurrentIndex(idx)
            if getattr(state, "tts_female_voice", ""):
                idx = self._female_voice_combo.findData(state.tts_female_voice)
                if idx >= 0:
                    self._female_voice_combo.setCurrentIndex(idx)

            auto_spk = bool(getattr(state, "auto_speaker_dubbing", True))
            self._auto_speaker_chk.setChecked(auto_spk)
            self._update_voice_visibility(auto_spk)
            spk_map = getattr(state, "speaker_voices", {}) or {}
            if spk_map:
                cast_parts = []
                for spk_id, info in spk_map.items():
                    vname = str(info.get("voice_id", "")).replace("vi-VN-", "").replace("Neural", "")
                    cast_parts.append(f"{spk_id} ({vname})")
                self._speaker_cast_lbl.setText("Nhân vật: " + ", ".join(cast_parts))
            else:
                self._speaker_cast_lbl.setText("Nhân vật: Chưa phân tích")

            clip = None
            if state.selected_track_id and state.selected_clip_id:
                tr = state.get_track(state.selected_track_id)
                if tr:
                    clip = next((c for c in tr.clips if c.id == state.selected_clip_id), None)

            if clip:
                self._clip_name_lbl.setText(clip.name or clip.id)
                self._clip_start_spin.setValue(clip.start_sec)
                self._clip_dur_spin.setValue(clip.duration_sec)
                seg_id = clip.metadata.get("segment_id") or clip.asset_id
                seg = next((s for s in state.subtitles if s.id == seg_id), None)
                if seg:
                    self._sub_text_edit.setPlainText(seg.vi_text)
                    self._sub_size_spin.setValue(seg.style.font_size)
                    self._sub_color_edit.setText(seg.style.primary_color)
                    self._sub_pos_combo.setCurrentText(seg.style.position)
                    self._sub_font_combo.setCurrentText(seg.style.font_name)
                    bg_idx = self._sub_bg_combo.findData(seg.style.bg_style)
                    if bg_idx >= 0:
                        self._sub_bg_combo.setCurrentIndex(bg_idx)
                    an_idx = self._sub_anim_combo.findData(seg.style.animation)
                    if an_idx >= 0:
                        self._sub_anim_combo.setCurrentIndex(an_idx)
                else:
                    self._sub_text_edit.clear()
            else:
                self._clip_name_lbl.setText("Chưa chọn clip")
        finally:
            self._updating_ui = False

    def current_tts_options(self) -> tuple[str, str]:
        return (
            self._engine_combo.currentData() or "edge_tts",
            self._voice_combo.currentData() or "",
        )
