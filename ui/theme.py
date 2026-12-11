"""VietDub Studio dark design system: palette, global QSS, and small styling helpers."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication, QWidget

# --- Palette -----------------------------------------------------------------
BG_CANVAS = "#0B0C10"
BG_PANEL = "#14151B"
BG_CARD = "#1B1D25"
BG_ELEVATED = "#242733"
BG_INPUT = "#101117"
BORDER_SUBTLE = "#262935"
BORDER_STRONG = "#353949"

ACCENT_CYAN = "#22D3EE"
ACCENT_CYAN_HOVER = "#67E8F9"
ACCENT_SOFT = "rgba(34, 211, 238, 0.12)"
ACCENT_TEXT_ON = "#06151A"

TEXT_PRIMARY = "#E8EAF0"
TEXT_SECONDARY = "#B4B8C5"
TEXT_MUTED = "#8B90A0"
TEXT_FAINT = "#5C6070"

DANGER_RED = "#F87171"
SUCCESS_GREEN = "#34D399"
WARNING_AMBER = "#FBBF24"

TRACK_COLORS = {
    "VIDEO": "#3B82F6",
    "AUDIO_BGM": "#10B981",
    "AUDIO_DUB": "#F59E0B",
    "SUBTITLE": "#A855F7",
}

TRACK_ICONS = {
    "VIDEO": "🎬",
    "AUDIO_BGM": "🎵",
    "AUDIO_DUB": "🎙",
    "SUBTITLE": "💬",
}

FONT_FAMILY = "Segoe UI"
MONO_FAMILY = "Cascadia Mono, Consolas, monospace"

DARK_QSS = f"""
* {{
    font-family: "{FONT_FAMILY}", "Segoe UI Variable", Arial, sans-serif;
    font-size: 13px;
    color: {TEXT_PRIMARY};
    outline: none;
}}
QMainWindow, QDialog {{
    background-color: {BG_CANVAS};
}}
QWidget {{
    background: transparent;
}}
QLabel {{
    background: transparent;
    border: none;
}}
QToolTip {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    padding: 6px 8px;
}}

/* ---------- Panels ---------- */
#Panel {{
    background-color: {BG_PANEL};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 12px;
}}
#TopBar {{
    background-color: {BG_PANEL};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 12px;
}}
#PanelTitle {{
    font-size: 13px;
    font-weight: 600;
    color: {TEXT_PRIMARY};
}}
#PanelSubtitle, #Muted {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
#Badge {{
    background-color: {ACCENT_SOFT};
    color: {ACCENT_CYAN};
    border-radius: 9px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 600;
}}
#BadgeNeutral {{
    background-color: {BG_ELEVATED};
    color: {TEXT_SECONDARY};
    border-radius: 9px;
    padding: 2px 9px;
    font-size: 11px;
}}
#Divider {{
    background-color: {BORDER_SUBTLE};
    min-width: 1px; max-width: 1px;
}}

/* ---------- Buttons ---------- */
QPushButton {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 8px;
    padding: 6px 12px;
    min-height: 18px;
}}
QPushButton:hover {{
    background-color: {BG_ELEVATED};
    border-color: {BORDER_STRONG};
}}
QPushButton:pressed {{
    background-color: {BG_INPUT};
}}
QPushButton:disabled {{
    color: {TEXT_FAINT};
    background-color: {BG_PANEL};
    border-color: {BORDER_SUBTLE};
}}
QPushButton#PrimaryBtn {{
    background-color: {ACCENT_CYAN};
    color: {ACCENT_TEXT_ON};
    border: none;
    font-weight: 600;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {ACCENT_CYAN_HOVER};
}}
QPushButton#PrimaryBtn:disabled {{
    background-color: #1E5560;
    color: #7FA9B1;
}}
QPushButton#GhostBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {TEXT_SECONDARY};
}}
QPushButton#GhostBtn:hover {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}
QPushButton#ChipBtn {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 10px;
    padding: 8px 10px;
    text-align: left;
    color: {TEXT_SECONDARY};
}}
QPushButton#ChipBtn:hover {{
    border-color: {ACCENT_CYAN};
    color: {TEXT_PRIMARY};
    background-color: {ACCENT_SOFT};
}}
QPushButton#IconBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 4px;
    color: {TEXT_SECONDARY};
    font-size: 14px;
}}
QPushButton#IconBtn:hover {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}
QPushButton#PlayBtn {{
    background-color: {ACCENT_CYAN};
    color: {ACCENT_TEXT_ON};
    border: none;
    border-radius: 20px;
    font-size: 15px;
    font-weight: 700;
    min-width: 40px; max-width: 40px;
    min-height: 40px; max-height: 40px;
    padding: 0px;
}}
QPushButton#PlayBtn:hover {{
    background-color: {ACCENT_CYAN_HOVER};
}}
QPushButton#TrackToggle {{
    background-color: transparent;
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    padding: 0px;
    font-size: 10px;
    font-weight: 700;
    color: {TEXT_MUTED};
    min-width: 22px; max-width: 22px;
    min-height: 20px; max-height: 20px;
}}
QPushButton#TrackToggle:hover {{
    border-color: {TEXT_MUTED};
    color: {TEXT_PRIMARY};
}}
QPushButton#TrackToggle:checked {{
    background-color: {WARNING_AMBER};
    border-color: {WARNING_AMBER};
    color: {ACCENT_TEXT_ON};
}}

/* ---------- Inputs ---------- */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {BG_INPUT};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 8px;
    padding: 6px 8px;
    selection-background-color: {ACCENT_CYAN};
    selection-color: {ACCENT_TEXT_ON};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {ACCENT_CYAN};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {TEXT_PRIMARY};
    padding: 4px;
}}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 16px;
    border: none;
    background: transparent;
}}

QCheckBox {{
    spacing: 8px;
    color: {TEXT_SECONDARY};
}}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border-radius: 4px;
    border: 1px solid {BORDER_STRONG};
    background-color: {BG_INPUT};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT_CYAN};
    border-color: {ACCENT_CYAN};
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {BORDER_STRONG};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT_CYAN};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {TEXT_PRIMARY};
    width: 14px; height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{
    background: {ACCENT_CYAN_HOVER};
}}

QProgressBar {{
    background-color: {BG_ELEVATED};
    border: none;
    border-radius: 2px;
    max-height: 4px;
    min-height: 4px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background-color: {ACCENT_CYAN};
    border-radius: 2px;
}}

/* ---------- Tabs ---------- */
QTabWidget::pane {{
    border: none;
    background: transparent;
    top: -1px;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_MUTED};
    padding: 8px 14px;
    margin-right: 4px;
    border: none;
    border-bottom: 2px solid transparent;
    font-weight: 600;
}}
QTabBar::tab:hover {{
    color: {TEXT_PRIMARY};
}}
QTabBar::tab:selected {{
    color: {ACCENT_CYAN};
    border-bottom: 2px solid {ACCENT_CYAN};
}}

/* ---------- Group boxes (Inspector sections) ---------- */
QGroupBox {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 10px;
    margin-top: 14px;
    padding: 14px 10px 10px 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: {TEXT_SECONDARY};
}}
QFormLayout QLabel, QGroupBox QLabel {{
    color: {TEXT_MUTED};
    font-weight: 400;
}}

/* ---------- Lists ---------- */
QListWidget {{
    background-color: transparent;
    border: none;
}}
QListWidget::item {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 8px;
    padding: 8px 10px;
    margin-bottom: 6px;
    color: {TEXT_SECONDARY};
}}
QListWidget::item:hover {{
    border-color: {BORDER_STRONG};
}}
QListWidget::item:selected {{
    background-color: {ACCENT_SOFT};
    border-color: {ACCENT_CYAN};
    color: {TEXT_PRIMARY};
}}

/* ---------- Scroll & splitter ---------- */
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {BORDER_STRONG};
    border-radius: 3px;
    min-height: 24px;
    min-width: 24px;
}}
QScrollBar::handle:hover {{
    background: {TEXT_FAINT};
}}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    background: none;
    border: none;
    width: 0px; height: 0px;
}}
QSplitter::handle {{
    background: transparent;
}}
QSplitter::handle:horizontal {{ width: 8px; }}
QSplitter::handle:vertical {{ height: 8px; }}

QStatusBar {{
    background-color: {BG_CANVAS};
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QStatusBar::item {{ border: none; }}
QMessageBox QLabel {{ color: {TEXT_PRIMARY}; }}
"""


def style_panel(widget: QWidget, object_name: str = "Panel") -> QWidget:
    """Give a plain QWidget a styled rounded panel background."""
    widget.setObjectName(object_name)
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    return widget


def apply_capcut_theme(app: QApplication) -> None:
    """Apply PySide6-Fluent-Widgets dark theme plus the VietDub dark QSS."""
    import contextlib
    import io

    try:
        # Suppress QFluentWidgets Pro promotional stdout banner on import
        with contextlib.redirect_stdout(io.StringIO()):
            from qfluentwidgets import Theme, setTheme, setThemeColor

        setTheme(Theme.DARK)
        setThemeColor(QColor(ACCENT_CYAN))
    except Exception:
        pass
    base_font = QFont(FONT_FAMILY, 10)
    base_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(base_font)
    app.setStyleSheet(DARK_QSS)
