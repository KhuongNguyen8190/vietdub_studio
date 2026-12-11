"""Application entry point for VietDub Studio (CapCut-style Local AI Video Editor)."""

from __future__ import annotations

import argparse
import faulthandler
import os
import sys
import threading
import traceback

from dotenv import load_dotenv
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ai.gemini_agent import GeminiVideoAgent
from core.controller import ProjectController
from core.ffmpeg_engine import PROJECT_ROOT
from ui.chat_panel import ChatPanel
from ui.main_window import MainWindow
from ui.theme import apply_capcut_theme


def create_app_window() -> tuple[ProjectController, MainWindow, GeminiVideoAgent]:
    """Assemble Controller, GeminiVideoAgent, MainWindow, and ChatPanel."""
    controller = ProjectController()
    agent = GeminiVideoAgent(controller=controller)
    chat_panel = ChatPanel(agent=agent)
    window = MainWindow(controller=controller, right_panel=chat_panel)
    agent.tools.export_path_picker = window.pick_export_path_blocking
    window._controller_ref = controller  # keep strong ref across lifetime
    window._agent_ref = agent
    icon_path = PROJECT_ROOT / "assets" / "vietdub.ico"
    if icon_path.exists():
        window.setWindowIcon(QIcon(str(icon_path)))
    return controller, window, agent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VietDub Studio Desktop Application")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify startup initialization and exit immediately without entering GUI loop.",
    )
    args, qt_args = parser.parse_known_args(argv)

    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false")
    # Note: Qt6 enables verbose FFmpeg debug logging if QT_FFMPEG_DEBUG is set to ANY value (even "0")
    os.environ.pop("QT_FFMPEG_DEBUG", None)
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        crash_fh = open(log_dir / "crash.log", "a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=crash_fh, all_threads=True)
    except Exception:
        pass

    def _log_unhandled(exc_type, exc_value, exc_tb) -> None:
        try:
            with open(log_dir / "app.log", "a", encoding="utf-8") as fh:
                fh.write("\n[UNHANDLED EXCEPTION]\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=fh)
        except Exception:
            pass

    sys.excepthook = _log_unhandled
    threading.excepthook = lambda args: _log_unhandled(args.exc_type, args.exc_value, args.exc_traceback)

    # When launched via pythonw.exe without console, send stdout/stderr to logs/app.log
    if sys.stdout is None or sys.stderr is None:
        log_fh = open(log_dir / "app.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("VietDub Studio")

    icon_path = PROJECT_ROOT / "assets" / "vietdub.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    apply_capcut_theme(app)

    _controller, window, _agent = create_app_window()
    if args.check:
        window.close()
        return 0

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
