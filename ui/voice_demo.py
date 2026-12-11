"""Asynchronous, zero-crash Windows voice demo previewer for TTS voice models."""

from __future__ import annotations

import sys
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot

from core.tts_engine import TTSEngine, get_prebuilt_demo_clip


class _DemoSignals(QObject):
    finished = Signal(object)
    error = Signal(int, str)


class _DemoRunnable(QRunnable):
    def __init__(self, gen: int, fn: Callable[[], dict[str, Any]]) -> None:
        super().__init__()
        self._gen = gen
        self._fn = fn
        self.signals = _DemoSignals()

    def run(self) -> None:
        try:
            res = self._fn()
            self.signals.finished.emit(res)
        except Exception as exc:
            self.signals.error.emit(self._gen, str(exc))


def _play_wav_async(wav_path: str) -> None:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC)


def _stop_wav_playback() -> None:
    if sys.platform == "win32":
        import winsound

        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass


class VoiceDemoPlayer(QObject):
    """Generates and plays random Vietnamese demo snippets for any TTS engine/voice."""

    demo_loading = Signal(str)
    demo_playing = Signal(str, str)
    demo_finished = Signal()
    demo_error = Signal(str)

    def __init__(self, tts_engine: Optional[TTSEngine] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._tts = tts_engine or TTSEngine()
        self._pool = QThreadPool.globalInstance()
        self._gen: int = 0
        self._is_active: bool = False
        self._last_text: str = ""
        self._done_timer = QTimer(self)
        self._done_timer.setSingleShot(True)
        self._done_timer.timeout.connect(self._on_playback_timeout)

    @property
    def is_active(self) -> bool:
        return self._is_active

    def play_demo(self, engine: str, voice: str, voice_label: str = "", text: Optional[str] = None) -> None:
        """Stop any current demo and play a pre-built demo clip immediately (fallback to TTS only if missing)."""
        if not voice:
            return
        self.stop(emit_signal=False)
        self._gen += 1
        gen = self._gen
        self._is_active = True
        short_label = (voice_label or voice).split("—", 1)[0].strip()
        prev_text = self._last_text

        # Instant 0ms playback from pre-built assets/voice_demos/
        if not text:
            prebuilt = get_prebuilt_demo_clip(voice=voice, last_text=prev_text)
            if prebuilt is not None:
                wav_path, used_text, dur_sec = prebuilt
                self._last_text = used_text
                try:
                    _play_wav_async(str(wav_path))
                    self.demo_playing.emit(short_label, used_text)
                    self._done_timer.start(int((max(0.5, dur_sec) + 0.15) * 1000))
                except Exception as exc:
                    self._is_active = False
                    self.demo_error.emit(f"Không phát được âm thanh demo: {exc}")
                return

        self.demo_loading.emit(short_label)

        def _work() -> dict[str, Any]:
            wav_path, used_text, dur_sec = self._tts.synthesize_demo(
                voice=voice,
                engine=engine,
                text=text,
                last_text=prev_text,
            )
            return {
                "gen": gen,
                "wav_path": str(wav_path),
                "text": used_text,
                "dur_sec": dur_sec,
                "label": short_label,
            }

        runnable = _DemoRunnable(gen, _work)
        runnable.signals.finished.connect(self._on_synth_done, Qt.ConnectionType.QueuedConnection)
        runnable.signals.error.connect(self._on_synth_error, Qt.ConnectionType.QueuedConnection)
        self._pool.start(runnable)

    def stop(self, emit_signal: bool = True) -> None:
        """Immediately stop any active voice demo playback or cancel in-flight synthesis."""
        self._gen += 1
        self._done_timer.stop()
        _stop_wav_playback()
        was_active = self._is_active
        self._is_active = False
        if emit_signal and was_active:
            self.demo_finished.emit()

    @Slot(object)
    def _on_synth_done(self, payload: dict[str, Any]) -> None:
        if payload.get("gen") != self._gen:
            return
        self._last_text = str(payload.get("text", ""))
        wav_path = str(payload["wav_path"])
        dur_sec = max(0.5, float(payload.get("dur_sec", 2.5)))
        label = str(payload.get("label", ""))
        try:
            _play_wav_async(wav_path)
            self.demo_playing.emit(label, self._last_text)
            self._done_timer.start(int((dur_sec + 0.15) * 1000))
        except Exception as exc:
            self._is_active = False
            self.demo_error.emit(f"Không phát được âm thanh demo: {exc}")

    @Slot(int, str)
    def _on_synth_error(self, gen: int, err: str) -> None:
        if gen != self._gen:
            return
        self._is_active = False
        self.demo_error.emit(err)

    @Slot()
    def _on_playback_timeout(self) -> None:
        self._is_active = False
        self.demo_finished.emit()
