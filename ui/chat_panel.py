"""Top-Right Gemini AI Director chat panel: bubbles, quick actions, and collapsible tool cards."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

from dotenv import set_key
from PySide6.QtCore import QEvent, QObject, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ai.gemini_agent import GeminiVideoAgent
from ai.prompts import DUB_STYLES
from core.ffmpeg_engine import PROJECT_ROOT
from core.tts_engine import TTS_ENGINES, get_voice_catalog, get_voice_catalog_by_gender
from ui.main_window import WorkerRunnable
from ui.voice_demo import VoiceDemoPlayer
from ui.theme import (
    ACCENT_CYAN,
    ACCENT_SOFT,
    BG_CARD,
    BG_ELEVATED,
    BG_INPUT,
    BORDER_STRONG,
    BORDER_SUBTLE,
    DANGER_RED,
    MONO_FAMILY,
    SUCCESS_GREEN,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    WARNING_AMBER,
    style_panel,
)

TOOL_LABELS: dict[str, tuple[str, str]] = {
    "inspect_video_and_extract_script": ("🔎", "Phân tích video & lời thoại"),
    "translate_and_dub_to_vietnamese": ("🎙", "Dịch & lồng tiếng Việt"),
    "cut_or_trim_clip": ("✂", "Cắt / chỉnh độ dài clip"),
    "split_clip_at": ("⫽", "Tách đôi clip"),
    "update_subtitle_text_or_style": ("💬", "Sửa phụ đề"),
    "detect_and_mask_hardsub": ("🔲", "Che chữ cứng (hardsub)"),
    "adjust_audio_mix": ("🎚", "Chỉnh âm lượng"),
    "export_final_video": ("⬇", "Xuất video"),
}


class ToolCardWidget(QFrame):
    """Compact collapsible card showing one Gemini tool call."""

    def __init__(self, tool_name: str, args: dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tool_name = tool_name
        self._expanded = False
        self._args = args
        self.setObjectName("ToolCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._apply_state_style(WARNING_AMBER)

        icon, label = TOOL_LABELS.get(tool_name, ("⚙", tool_name))

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 8, 8)
        root.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        icon_lbl = QLabel(icon)
        icon_lbl.setFixedWidth(18)
        icon_lbl.setStyleSheet("font-size: 14px;")
        self._name_lbl = QLabel(label)
        self._name_lbl.setStyleSheet(f"font-weight: 600; color: {TEXT_PRIMARY};")
        self._status_pill = QLabel("Đang chạy…")
        self._set_pill(self._status_pill, WARNING_AMBER)
        self._toggle_btn = QPushButton("⌄")
        self._toggle_btn.setObjectName("IconBtn")
        self._toggle_btn.setFixedSize(26, 24)
        self._toggle_btn.setToolTip("Xem chi tiết tham số & kết quả")
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.clicked.connect(self._toggle_details)

        hdr.addWidget(icon_lbl)
        hdr.addWidget(self._name_lbl, stretch=1)
        hdr.addWidget(self._status_pill)
        hdr.addWidget(self._toggle_btn)
        root.addLayout(hdr)

        self._error_lbl = QLabel()
        self._error_lbl.setWordWrap(True)
        self._error_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._error_lbl.setStyleSheet(f"color: {DANGER_RED}; font-size: 12px;")
        self._error_lbl.setVisible(False)
        root.addWidget(self._error_lbl)

        self._details = QLabel()
        self._details.setWordWrap(True)
        self._details.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._details.setStyleSheet(
            f"font-family: {MONO_FAMILY}; font-size: 11px; color: {TEXT_SECONDARY};"
            f"background-color: {BG_INPUT}; border: 1px solid {BORDER_SUBTLE};"
            "border-radius: 6px; padding: 8px;"
        )
        self._details.setText(self._format_details(None))
        self._details.setVisible(False)
        root.addWidget(self._details)

    def _apply_state_style(self, accent: str) -> None:
        self.setStyleSheet(
            f"#ToolCard {{ background-color: {BG_CARD}; border: 1px solid {BORDER_SUBTLE};"
            f" border-left: 3px solid {accent}; border-radius: 8px; }}"
        )

    @staticmethod
    def _set_pill(lbl: QLabel, color: str) -> None:
        lbl.setStyleSheet(
            f"color: {color}; background-color: {BG_ELEVATED}; border-radius: 8px;"
            "padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )

    def _format_details(self, result: Optional[dict[str, Any]]) -> str:
        parts = [f"tool: {self.tool_name}", "args:", json.dumps(self._args, ensure_ascii=False, indent=2)]
        if result is not None:
            parts += ["", "result:", json.dumps(result, ensure_ascii=False, indent=2)]
        return "\n".join(parts)

    def mark_finished(self, result: dict[str, Any], elapsed_sec: float) -> None:
        ok = bool(result.get("ok", False))
        color = SUCCESS_GREEN if ok else DANGER_RED
        elapsed = f"{elapsed_sec:.1f}s" if elapsed_sec >= 1 else f"{elapsed_sec * 1000:.0f}ms"
        self._status_pill.setText(("✓ " if ok else "✕ ") + elapsed)
        self._set_pill(self._status_pill, color)
        self._apply_state_style(color)
        if not ok and result.get("error"):
            err = str(result["error"])
            self._error_lbl.setText(err if len(err) < 220 else err[:217] + "…")
            self._error_lbl.setVisible(True)
        self._details.setText(self._format_details(result))

    def _toggle_details(self) -> None:
        self._expanded = not self._expanded
        self._details.setVisible(self._expanded)
        self._toggle_btn.setText("⌃" if self._expanded else "⌄")


class _MessageBubble(QFrame):
    """Chat bubble; user messages align right, assistant left."""

    def __init__(self, text: str, is_user: bool, author: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Bubble")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if is_user:
            style = (
                f"#Bubble {{ background-color: {ACCENT_SOFT}; border: 1px solid rgba(34,211,238,0.35);"
                " border-radius: 12px; border-top-right-radius: 4px; }"
            )
        else:
            style = (
                f"#Bubble {{ background-color: {BG_CARD}; border: 1px solid {BORDER_SUBTLE};"
                " border-radius: 12px; border-top-left-radius: 4px; }"
            )
        self.setStyleSheet(style)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(3)
        if not is_user:
            who = QLabel(author)
            who.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {ACCENT_CYAN};")
            lay.addWidget(who)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.MarkdownText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(f"color: {TEXT_PRIMARY}; line-height: 140%;")
        lay.addWidget(body)


class _ApiSettingsDialog(QDialog):
    """Modal dialog for editing GEMINI_API_KEY and GEMINI_MODEL in .env."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Gemini API")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 14)
        lay.setSpacing(12)

        title = QLabel("Kết nối Gemini")
        title.setObjectName("PanelTitle")
        hint = QLabel("API key được lưu cục bộ trong file .env của dự án.")
        hint.setObjectName("Muted")
        lay.addWidget(title)
        lay.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(10)
        self._key_edit = QLineEdit(os.getenv("GEMINI_API_KEY", ""))
        self._key_edit.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self._key_edit.setPlaceholderText("Dán API key vào đây")
        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.addItems(["gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon"])
        self._model_combo.setCurrentText(os.getenv("GEMINI_MODEL", "gemini-4-hydrogen"))
        form.addRow("API key", self._key_edit)
        form.addRow("Model (Gemini 4)", self._model_combo)
        lay.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("PrimaryBtn")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self._key_edit.text().strip(), (self._model_combo.currentText().strip() or "gemini-4-hydrogen")


class _EnterToSend(QObject):
    """Enter sends, Shift+Enter inserts a newline."""

    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self._callback()
                return True
        return False


class ChatPanel(QWidget):
    """Top-Right Gemini AI Director chat panel."""

    prompt_submitted = Signal(str)

    def __init__(self, agent: GeminiVideoAgent, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        style_panel(self)
        self.agent = agent
        self._thread_pool = QThreadPool.globalInstance()
        self._active_cards: list[ToolCardWidget] = []
        self._is_running = False
        self._syncing_tts = False
        self._run_started_ts: float = 0.0
        self._last_pct: int = 0
        self._progress_history: list[str] = []
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed_label)
        self._voice_demo = VoiceDemoPlayer(parent=self)
        self._voice_demo.demo_loading.connect(self._on_demo_loading)
        self._voice_demo.demo_playing.connect(self._on_demo_playing)
        self._voice_demo.demo_finished.connect(self._on_demo_finished)
        self._voice_demo.demo_error.connect(self._on_demo_error)

        self._init_ui()
        self._bind_agent()
        self._refresh_header_status()
        self._sync_tts_from_state(self.agent.controller.state)

    # ------------------------------------------------------------------ UI
    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        avatar = QLabel("✨")
        avatar.setFixedSize(32, 32)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet(f"background-color: {ACCENT_SOFT}; border-radius: 16px; font-size: 15px;")

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title = QLabel("AI Director")
        title.setObjectName("PanelTitle")
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self._key_dot = QLabel("●")
        self._key_dot.setStyleSheet("font-size: 9px;")
        self._status_lbl = QLabel()
        self._status_lbl.setObjectName("Muted")
        self._status_lbl.setMinimumWidth(0)
        self._status_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        status_row.addWidget(self._key_dot)
        status_row.addWidget(self._status_lbl, stretch=1)
        title_col.addWidget(title)
        title_col.addLayout(status_row)

        self._model_badge = QLabel("gemini-4-hydrogen")
        self._model_badge.setObjectName("Badge")

        self._clear_btn = QPushButton("⟲")
        self._clear_btn.setObjectName("IconBtn")
        self._clear_btn.setFixedSize(30, 30)
        self._clear_btn.setToolTip("Cuộc trò chuyện mới")
        self._clear_btn.clicked.connect(self._clear_conversation)

        self._settings_btn = QPushButton("⚙")
        self._settings_btn.setObjectName("IconBtn")
        self._settings_btn.setFixedSize(30, 30)
        self._settings_btn.setToolTip("Cấu hình API key & model")
        self._settings_btn.clicked.connect(self._open_settings)

        hdr.addWidget(avatar)
        hdr.addLayout(title_col, stretch=1)
        hdr.addWidget(self._model_badge)
        hdr.addWidget(self._clear_btn)
        hdr.addWidget(self._settings_btn)
        root.addLayout(hdr)

        # Feed (Ignored horizontal policy prevents long bubbles/cards from pushing splitter)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._feed_widget = QWidget()
        self._feed_widget.setMinimumWidth(0)
        self._feed_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._feed_layout = QVBoxLayout(self._feed_widget)
        self._feed_layout.setContentsMargins(0, 4, 4, 4)
        self._feed_layout.setSpacing(8)
        self._feed_layout.addStretch(1)
        self._scroll.setWidget(self._feed_widget)
        root.addWidget(self._scroll, stretch=1)

        self._add_bubble(
            "Xin chào 👋 Hãy import video rồi ra lệnh bằng tiếng Việt, ví dụ:\n\n"
            "*“Dịch phong cách hài hước, lồng giọng nữ, che chữ Trung ở dưới và xuất video”*",
            is_user=False,
        )

        # Detailed Live Progress Card
        self._progress_card = QFrame()
        self._progress_card.setObjectName("ProgressCard")
        self._progress_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._progress_card.setStyleSheet(
            f"#ProgressCard {{ background-color: {BG_CARD}; border: 1px solid rgba(34,211,238,0.35); border-radius: 10px; }}"
        )
        pc_lay = QVBoxLayout(self._progress_card)
        pc_lay.setContentsMargins(10, 8, 10, 8)
        pc_lay.setSpacing(4)

        pc_top = QHBoxLayout()
        pc_top.setSpacing(6)
        self._progress_title = QLabel("Đang xử lý...")
        self._progress_title.setWordWrap(True)
        self._progress_title.setMinimumWidth(0)
        self._progress_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._progress_title.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {ACCENT_CYAN};")

        self._progress_pct_lbl = QLabel("0% · 00:00")
        self._progress_pct_lbl.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {TEXT_MUTED};")
        pc_top.addWidget(self._progress_title, stretch=1)
        pc_top.addWidget(self._progress_pct_lbl, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        pc_lay.addLayout(pc_top)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setFixedHeight(6)
        self._progress.setTextVisible(False)
        pc_lay.addWidget(self._progress)

        self._progress_log_lbl = QLabel("")
        self._progress_log_lbl.setWordWrap(True)
        self._progress_log_lbl.setMinimumWidth(0)
        self._progress_log_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._progress_log_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        pc_lay.addWidget(self._progress_log_lbl)

        self._progress_card.setVisible(False)
        root.addWidget(self._progress_card)

        # Voice & TTS Model Selector (right above chat input)
        voice_bar = QFrame()
        voice_bar.setObjectName("VoiceBar")
        voice_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        voice_bar.setStyleSheet(
            f"#VoiceBar {{ background-color: {BG_CARD}; border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
        )
        vb_lay = QVBoxLayout(voice_bar)
        vb_lay.setContentsMargins(10, 6, 10, 8)
        vb_lay.setSpacing(5)

        vb_hdr = QLabel("🎙 Giọng lồng tiếng (chọn trước khi ra lệnh)")
        vb_hdr.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {TEXT_MUTED};")
        vb_lay.addWidget(vb_hdr)

        vb_row = QHBoxLayout()
        vb_row.setSpacing(6)

        self._tts_engine_combo = QComboBox()
        self._tts_engine_combo.setMinimumWidth(0)
        self._tts_engine_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._tts_engine_combo.setMinimumContentsLength(8)
        self._tts_engine_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._tts_engine_combo.setToolTip("Chọn model tổng hợp giọng nói (VieNeu-TTS 48kHz local hoặc Edge-TTS online)")
        for eng_id, eng_label in TTS_ENGINES:
            self._tts_engine_combo.addItem(eng_label, eng_id)
        self._tts_engine_combo.currentIndexChanged.connect(self._on_tts_engine_changed)

        self._tts_voice_combo = QComboBox()
        self._tts_voice_combo.setMinimumWidth(0)
        self._tts_voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._tts_voice_combo.setMinimumContentsLength(10)
        self._tts_voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._tts_voice_combo.setToolTip("Chọn giọng đọc (tên, giới tính, vùng miền Bắc/Trung/Nam)")
        self._tts_voice_combo.currentIndexChanged.connect(self._on_tts_voice_changed)

        self._demo_single_btn = QPushButton("🔊")
        self._demo_single_btn.setObjectName("IconBtn")
        self._demo_single_btn.setFixedSize(28, 28)
        self._demo_single_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_single_btn.setToolTip("Nghe demo 1 câu Tiếng Việt ngẫu nhiên bằng giọng đang chọn")
        self._demo_single_btn.clicked.connect(lambda: self._play_voice_demo("single"))

        vb_row.addWidget(self._tts_engine_combo, stretch=4)
        vb_row.addWidget(self._tts_voice_combo, stretch=6)
        vb_row.addWidget(self._demo_single_btn)
        vb_lay.addLayout(vb_row)

        # Dual Male / Female voice row (visible ONLY when auto Nam/Nữ detection is ON)
        self._gender_voice_row = QWidget()
        gv_lay = QHBoxLayout(self._gender_voice_row)
        gv_lay.setContentsMargins(0, 0, 0, 0)
        gv_lay.setSpacing(4)

        male_lbl = QLabel("Nam:")
        male_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self._tts_male_voice_combo = QComboBox()
        self._tts_male_voice_combo.setMinimumWidth(0)
        self._tts_male_voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._tts_male_voice_combo.setMinimumContentsLength(5)
        self._tts_male_voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._tts_male_voice_combo.setToolTip("Chọn giọng đọc cho nhân vật Nam")
        self._tts_male_voice_combo.currentIndexChanged.connect(self._on_tts_voice_changed)

        self._demo_male_btn = QPushButton("🔊")
        self._demo_male_btn.setObjectName("IconBtn")
        self._demo_male_btn.setFixedSize(26, 26)
        self._demo_male_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_male_btn.setToolTip("Nghe demo 1 câu ngẫu nhiên bằng giọng Nam đang chọn")
        self._demo_male_btn.clicked.connect(lambda: self._play_voice_demo("male"))

        female_lbl = QLabel("Nữ:")
        female_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self._tts_female_voice_combo = QComboBox()
        self._tts_female_voice_combo.setMinimumWidth(0)
        self._tts_female_voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._tts_female_voice_combo.setMinimumContentsLength(5)
        self._tts_female_voice_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._tts_female_voice_combo.setToolTip("Chọn giọng đọc cho nhân vật Nữ")
        self._tts_female_voice_combo.currentIndexChanged.connect(self._on_tts_voice_changed)

        self._demo_female_btn = QPushButton("🔊")
        self._demo_female_btn.setObjectName("IconBtn")
        self._demo_female_btn.setFixedSize(26, 26)
        self._demo_female_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._demo_female_btn.setToolTip("Nghe demo 1 câu ngẫu nhiên bằng giọng Nữ đang chọn")
        self._demo_female_btn.clicked.connect(lambda: self._play_voice_demo("female"))

        gv_lay.addWidget(male_lbl)
        gv_lay.addWidget(self._tts_male_voice_combo, stretch=1)
        gv_lay.addWidget(self._demo_male_btn)
        gv_lay.addWidget(female_lbl)
        gv_lay.addWidget(self._tts_female_voice_combo, stretch=1)
        gv_lay.addWidget(self._demo_female_btn)
        vb_lay.addWidget(self._gender_voice_row)

        # Live Voice Demo preview bar (shown only while loading/playing a demo snippet)
        self._demo_banner = QWidget()
        db_lay = QHBoxLayout(self._demo_banner)
        db_lay.setContentsMargins(2, 2, 2, 0)
        db_lay.setSpacing(6)
        self._demo_status_lbl = QLabel("")
        self._demo_status_lbl.setWordWrap(True)
        self._demo_status_lbl.setMinimumWidth(0)
        self._demo_status_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._demo_status_lbl.setStyleSheet(f"font-size: 11px; color: {ACCENT_CYAN};")
        self._demo_stop_btn = QPushButton("■")
        self._demo_stop_btn.setObjectName("IconBtn")
        self._demo_stop_btn.setFixedSize(24, 24)
        self._demo_stop_btn.setToolTip("Dừng nghe demo")
        self._demo_stop_btn.clicked.connect(self._voice_demo.stop)
        db_lay.addWidget(self._demo_status_lbl, stretch=1)
        db_lay.addWidget(self._demo_stop_btn)
        self._demo_banner.setVisible(False)
        vb_lay.addWidget(self._demo_banner)

        vb_row2 = QHBoxLayout()
        vb_row2.setSpacing(6)
        self._auto_speaker_chk = QCheckBox("Tự nhận diện Nam/Nữ && phân giọng")
        self._auto_speaker_chk.setChecked(True)
        self._auto_speaker_chk.setToolTip(
            "Bật: tự nhận diện Nam/Nữ và dùng 2 ô chọn giọng Nam & Nữ riêng. Tắt: dùng duy nhất 1 giọng đã chọn."
        )
        self._auto_speaker_chk.setStyleSheet(f"font-size: 11px; color: {TEXT_PRIMARY};")
        self._auto_speaker_chk.toggled.connect(self._on_dub_options_changed)

        self._dub_style_combo = QComboBox()
        self._dub_style_combo.setMinimumWidth(0)
        self._dub_style_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._dub_style_combo.setMinimumContentsLength(6)
        self._dub_style_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._dub_style_combo.setToolTip("Chọn chủ đề & phong cách lồng tiếng (Truyện tranh, Hài hước, Khoa học, Lịch sử, Custom...)")
        for st_id, st_label in DUB_STYLES:
            self._dub_style_combo.addItem(st_label, st_id)
        self._dub_style_combo.currentIndexChanged.connect(self._on_dub_options_changed)

        vb_row2.addWidget(self._auto_speaker_chk, stretch=5)
        vb_row2.addWidget(self._dub_style_combo, stretch=5)
        vb_lay.addLayout(vb_row2)

        # Custom style free-text input (shown only when "custom" style is selected)
        self._custom_style_edit = QLineEdit()
        self._custom_style_edit.setPlaceholderText(
            "Nhập phong cách lồng tiếng riêng (VD: kiểu Chuối Sub cà khịa, giọng miền Tây, anime HTV3...)"
        )
        self._custom_style_edit.setVisible(False)
        self._custom_style_edit.editingFinished.connect(self._on_dub_options_changed)
        vb_lay.addWidget(self._custom_style_edit)
        root.addWidget(voice_bar)

        # Composer
        composer = QFrame()
        composer.setObjectName("Composer")
        composer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        composer.setStyleSheet(
            f"#Composer {{ background-color: {BG_INPUT}; border: 1px solid {BORDER_STRONG}; border-radius: 12px; }}"
        )
        comp_lay = QHBoxLayout(composer)
        comp_lay.setContentsMargins(10, 6, 6, 6)
        comp_lay.setSpacing(6)

        self._prompt_edit = QPlainTextEdit()
        self._prompt_edit.setFixedHeight(56)
        self._prompt_edit.setPlaceholderText("Nhập yêu cầu… (Enter để gửi, Shift+Enter xuống dòng)")
        self._prompt_edit.setStyleSheet("QPlainTextEdit { background: transparent; border: none; padding: 2px; }")
        self._enter_filter = _EnterToSend(self._on_send_clicked)
        self._prompt_edit.installEventFilter(self._enter_filter)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(4)
        self._send_btn = QPushButton("➤")
        self._send_btn.setObjectName("PrimaryBtn")
        self._send_btn.setFixedSize(40, 36)
        self._send_btn.setToolTip("Gửi (Enter)")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_send_clicked)

        self._cancel_btn = QPushButton("■")
        self._cancel_btn.setFixedSize(40, 36)
        self._cancel_btn.setToolTip("Dừng tác vụ")
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self.agent.cancel)

        btn_col.addStretch(1)
        btn_col.addWidget(self._send_btn)
        btn_col.addWidget(self._cancel_btn)

        comp_lay.addWidget(self._prompt_edit, stretch=1)
        comp_lay.addLayout(btn_col)
        root.addWidget(composer)

    def _bind_agent(self) -> None:
        # Always use explicit QueuedConnection to @Slot methods so worker-thread
        # emissions NEVER touch Qt widgets off the Main GUI Thread (prevents 0xc0000005).
        q = Qt.ConnectionType.QueuedConnection
        self.agent.thinking_started.connect(self._on_thinking, q)
        self.agent.tool_call_started.connect(self._on_tool_started, q)
        self.agent.tool_call_finished.connect(self._on_tool_finished, q)
        self.agent.assistant_message.connect(self._on_assistant_message, q)
        self.agent.agent_error.connect(self._on_agent_error, q)
        self.agent.run_finished.connect(self._on_run_finished, q)
        self.agent.controller.task_progress.connect(self._on_task_progress, q)
        self.agent.controller.state_changed.connect(self._sync_tts_from_state, q)

    @Slot(str)
    def _on_assistant_message(self, txt: str) -> None:
        self._add_bubble(txt, is_user=False)

    def _populate_tts_voices(
        self,
        engine_id: str,
        selected_voice: Optional[str] = None,
        selected_male: Optional[str] = None,
        selected_female: Optional[str] = None,
    ) -> None:
        self._tts_voice_combo.blockSignals(True)
        self._tts_voice_combo.clear()
        for vid, vlabel in get_voice_catalog(engine_id):
            self._tts_voice_combo.addItem(vlabel, vid)
        if selected_voice:
            idx = self._tts_voice_combo.findData(selected_voice)
            if idx >= 0:
                self._tts_voice_combo.setCurrentIndex(idx)
        self._tts_voice_combo.blockSignals(False)

        self._tts_male_voice_combo.blockSignals(True)
        self._tts_male_voice_combo.clear()
        for vid, vlabel in get_voice_catalog_by_gender(engine_id, "male"):
            self._tts_male_voice_combo.addItem(vlabel, vid)
        if selected_male:
            idx = self._tts_male_voice_combo.findData(selected_male)
            if idx >= 0:
                self._tts_male_voice_combo.setCurrentIndex(idx)
        self._tts_male_voice_combo.blockSignals(False)

        self._tts_female_voice_combo.blockSignals(True)
        self._tts_female_voice_combo.clear()
        for vid, vlabel in get_voice_catalog_by_gender(engine_id, "female"):
            self._tts_female_voice_combo.addItem(vlabel, vid)
        if selected_female:
            idx = self._tts_female_voice_combo.findData(selected_female)
            if idx >= 0:
                self._tts_female_voice_combo.setCurrentIndex(idx)
        self._tts_female_voice_combo.blockSignals(False)

    def _update_voice_selector_visibility(self, auto_speaker: bool) -> None:
        """Show 2 Male/Female combos when auto detection is ON; show 1 single voice combo when OFF."""
        self._tts_voice_combo.setVisible(not auto_speaker)
        self._demo_single_btn.setVisible(not auto_speaker)
        self._gender_voice_row.setVisible(auto_speaker)

    def _play_voice_demo(self, target: str) -> None:
        engine = self._tts_engine_combo.currentData() or "edge_tts"
        if target == "male":
            combo = self._tts_male_voice_combo
        elif target == "female":
            combo = self._tts_female_voice_combo
        else:
            combo = self._tts_voice_combo
        voice_id = combo.currentData() or ""
        voice_label = combo.currentText() or voice_id
        if voice_id:
            self._voice_demo.play_demo(engine=engine, voice=voice_id, voice_label=voice_label)

    @Slot(str)
    def _on_demo_loading(self, voice_label: str) -> None:
        self._demo_banner.setVisible(True)
        self._demo_status_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self._demo_status_lbl.setText(f"⏳ Đang tạo demo giọng {voice_label}...")

    @Slot(str, str)
    def _on_demo_playing(self, voice_label: str, sample_text: str) -> None:
        self._demo_banner.setVisible(True)
        self._demo_status_lbl.setStyleSheet(f"font-size: 11px; color: {ACCENT_CYAN};")
        self._demo_status_lbl.setText(f'🔊 {voice_label}: "{sample_text}"')

    @Slot()
    def _on_demo_finished(self) -> None:
        self._demo_banner.setVisible(False)

    @Slot(str)
    def _on_demo_error(self, err: str) -> None:
        self._demo_banner.setVisible(True)
        self._demo_status_lbl.setStyleSheet(f"font-size: 11px; color: {DANGER_RED};")
        self._demo_status_lbl.setText(f"⚠ Lỗi nghe thử: {err[:140]}")

    @Slot(object)
    def _sync_tts_from_state(self, state) -> None:
        self._syncing_tts = True
        try:
            eng_idx = self._tts_engine_combo.findData(state.tts_engine)
            if eng_idx >= 0 and eng_idx != self._tts_engine_combo.currentIndex():
                self._tts_engine_combo.blockSignals(True)
                self._tts_engine_combo.setCurrentIndex(eng_idx)
                self._tts_engine_combo.blockSignals(False)
            self._populate_tts_voices(
                state.tts_engine,
                selected_voice=state.tts_voice,
                selected_male=getattr(state, "tts_male_voice", None),
                selected_female=getattr(state, "tts_female_voice", None),
            )
            auto_spk = bool(getattr(state, "auto_speaker_dubbing", True))
            self._auto_speaker_chk.blockSignals(True)
            self._auto_speaker_chk.setChecked(auto_spk)
            self._auto_speaker_chk.blockSignals(False)
            self._update_voice_selector_visibility(auto_spk)
            st_id = getattr(state, "dub_style", "natural_review")
            st_idx = self._dub_style_combo.findData(st_id)
            if st_idx >= 0:
                self._dub_style_combo.blockSignals(True)
                self._dub_style_combo.setCurrentIndex(st_idx)
                self._dub_style_combo.blockSignals(False)
            self._custom_style_edit.blockSignals(True)
            self._custom_style_edit.setText(getattr(state, "custom_dub_style", ""))
            self._custom_style_edit.blockSignals(False)
            self._custom_style_edit.setVisible(st_id == "custom")
        finally:
            self._syncing_tts = False

    def _flush_ui_tts_prefs_to_controller(self) -> None:
        eng_id = self._tts_engine_combo.currentData() or "edge_tts"
        voice_id = self._tts_voice_combo.currentData() or ""
        male_id = self._tts_male_voice_combo.currentData() or ""
        female_id = self._tts_female_voice_combo.currentData() or ""
        style_id = self._dub_style_combo.currentData() or "natural_review"
        self._custom_style_edit.setVisible(style_id == "custom")
        self.agent.controller.set_tts_preferences(
            engine=eng_id,
            voice=voice_id,
            male_voice=male_id,
            female_voice=female_id,
        )
        self.agent.controller.set_dubbing_options(
            auto_speaker_dubbing=self._auto_speaker_chk.isChecked(),
            dub_style=style_id,
            custom_dub_style=self._custom_style_edit.text().strip(),
        )

    def _on_tts_engine_changed(self, _idx: int) -> None:
        if self._syncing_tts:
            return
        eng_id = self._tts_engine_combo.currentData() or "edge_tts"
        self._populate_tts_voices(eng_id)
        self._flush_ui_tts_prefs_to_controller()

    def _on_tts_voice_changed(self, _idx: int) -> None:
        if self._syncing_tts:
            return
        self._flush_ui_tts_prefs_to_controller()

    def _on_dub_options_changed(self, *_args) -> None:
        if self._syncing_tts:
            return
        self._update_voice_selector_visibility(self._auto_speaker_chk.isChecked())
        self._flush_ui_tts_prefs_to_controller()

    def _fmt_elapsed(self) -> str:
        if self._run_started_ts <= 0:
            return "00:00"
        sec = max(0, int(time.monotonic() - self._run_started_ts))
        m, s = divmod(sec, 60)
        return f"{m:02d}:{s:02d}"

    def _update_elapsed_label(self) -> None:
        if not self._is_running:
            return
        pct_str = f"{self._last_pct}%" if self._last_pct > 0 else "..."
        self._progress_pct_lbl.setText(f"{pct_str} · ⏱ {self._fmt_elapsed()}")

    def _record_progress_line(self, msg: str, pct: Optional[int] = None) -> None:
        clean = (msg or "").strip()
        if not clean:
            return
        self._status_lbl.setText(clean)
        self._progress_title.setText(clean)
        if pct is not None:
            if 0 < pct <= 100:
                self._progress.setRange(0, 100)
                self._progress.setValue(pct)
                self._last_pct = pct
            elif pct == 0:
                self._progress.setRange(0, 0)
                self._last_pct = 0
        self._update_elapsed_label()
        if not self._progress_history or self._progress_history[-1].split("] ", 1)[-1] != clean:
            stamp = time.strftime("%H:%M:%S")
            self._progress_history.append(f"[{stamp}] {clean}")
            if len(self._progress_history) > 5:
                self._progress_history = self._progress_history[-5:]
            self._progress_log_lbl.setText("\n".join(self._progress_history))
        if self.agent.last_used_model:
            self._model_badge.setText(self.agent.last_used_model)

    @Slot(str, int)
    def _on_task_progress(self, msg: str, pct: int) -> None:
        if self._is_running and msg:
            self._progress_card.setVisible(True)
            self._record_progress_line(msg, pct=pct)

    def _refresh_header_status(self) -> None:
        self._model_badge.setText(self.agent.model_name)
        has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
        self._key_dot.setStyleSheet(f"font-size: 9px; color: {SUCCESS_GREEN if has_key else WARNING_AMBER};")
        self._status_lbl.setText("Sẵn sàng" if has_key else "Chưa có API key — bấm ⚙")

    def _open_settings(self) -> None:
        dlg = _ApiSettingsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            api_key, model_name = dlg.values()
            os.environ["GEMINI_API_KEY"] = api_key
            os.environ["GEMINI_MODEL"] = model_name
            env_path = PROJECT_ROOT / ".env"
            if not env_path.exists():
                env_path.write_text("", encoding="utf-8")
            set_key(str(env_path), "GEMINI_API_KEY", api_key)
            set_key(str(env_path), "GEMINI_MODEL", model_name)
            self.agent._dead_models.clear()
            self._refresh_header_status()

    def _clear_conversation(self) -> None:
        if self._is_running:
            return
        while self._feed_layout.count() > 1:
            item = self._feed_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._active_cards.clear()
        self.agent.clear_history()
        self._add_bubble("Đã bắt đầu cuộc trò chuyện mới. Bạn muốn làm gì với video?", is_user=False)

    # -------------------------------------------------------------- feed
    def _append_feed_row(self, widget: QWidget, align: str = "full") -> None:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if align == "right":
            lay.addStretch(1)
            lay.addWidget(widget, stretch=6)
        elif align == "left":
            lay.addWidget(widget, stretch=6)
            lay.addStretch(1)
        else:
            lay.addWidget(widget)
        idx = max(0, self._feed_layout.count() - 1)
        self._feed_layout.insertWidget(idx, row)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        sb = self._scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _add_bubble(self, text: str, is_user: bool) -> None:
        bubble = _MessageBubble(text, is_user=is_user, author=f"Gemini · {self.agent.model_name}")
        self._append_feed_row(bubble, align="right" if is_user else "left")

    def _on_send_clicked(self) -> None:
        txt = self._prompt_edit.toPlainText().strip()
        if not txt or self._is_running:
            return
        self._prompt_edit.clear()
        self.send_prompt(txt)

    def send_prompt(self, prompt_text: str) -> None:
        if self._is_running:
            return
        # Always flush exact UI-selected voice/engine/mode before launching worker
        self._flush_ui_tts_prefs_to_controller()
        self._is_running = True
        self._run_started_ts = time.monotonic()
        self._last_pct = 0
        self._progress_history.clear()
        self._progress_log_lbl.setText("")
        self._progress.setRange(0, 0)
        self._send_btn.setEnabled(False)
        self._cancel_btn.setVisible(True)
        self._progress_card.setVisible(True)
        self._elapsed_timer.start()
        self._record_progress_line("Đang khởi chạy yêu cầu (ưu tiên model mạnh nhất)...", pct=0)
        self._add_bubble(prompt_text, is_user=True)
        self.prompt_submitted.emit(prompt_text)

        worker = WorkerRunnable(self.agent.run_prompt, prompt_text)
        self._thread_pool.start(worker)

    @Slot(str)
    def _on_thinking(self, status: str) -> None:
        self._progress_card.setVisible(True)
        self._record_progress_line(status)

    @Slot(str, dict)
    def _on_tool_started(self, tool_name: str, args: dict[str, Any]) -> None:
        card = ToolCardWidget(tool_name, args)
        self._active_cards.append(card)
        self._append_feed_row(card)
        self._record_progress_line(TOOL_LABELS.get(tool_name, ("", tool_name))[1] + "…")

    @Slot(str, dict, float)
    def _on_tool_finished(self, tool_name: str, result: dict[str, Any], elapsed: float) -> None:
        for card in reversed(self._active_cards):
            if card.tool_name == tool_name:
                card.mark_finished(result, elapsed)
                break

    @Slot(str)
    def _on_agent_error(self, err: str) -> None:
        frame = QFrame()
        frame.setObjectName("ErrorCard")
        frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        frame.setStyleSheet(
            "#ErrorCard { background-color: rgba(248,113,113,0.10);"
            " border: 1px solid rgba(248,113,113,0.45); border-radius: 10px; }"
        )
        lay = QHBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 8)
        icon = QLabel("⚠")
        icon.setStyleSheet(f"color: {DANGER_RED}; font-size: 14px;")
        lbl = QLabel(err)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #FCA5A5;")
        lay.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        lay.addWidget(lbl, stretch=1)
        self._append_feed_row(frame)

    @Slot()
    def _on_run_finished(self) -> None:
        self._is_running = False
        self._elapsed_timer.stop()
        self._send_btn.setEnabled(True)
        self._cancel_btn.setVisible(False)
        self._progress_card.setVisible(False)
        self._refresh_header_status()

    @property
    def tool_cards(self) -> list[ToolCardWidget]:
        return list(self._active_cards)
