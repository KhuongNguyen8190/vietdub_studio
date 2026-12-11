"""Tests for acoustic gender/speaker detection, multi-voice casting, natural Vietnamese phrasing, and prosody."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from ai.prompts import build_translation_prompt
from core.asr_engine import TranscriptSegment
from core.controller import ProjectController
from core.dubbing_pipeline import DubbingPipeline
from core.free_translator import (
    infer_emotion_from_text,
    naturalize_vietnamese_for_dubbing,
)
from core.speaker_analyzer import (
    SpeakerAnalyzer,
    compute_segment_prosody,
)
from core.tts_engine import is_humorous_voice, resolve_edge_voice_name


def _synth_harmonic_voice(
    f0_hz: float,
    duration_sec: float = 1.2,
    sr: int = 16000,
    bright: bool = False,
) -> np.ndarray:
    """Create a synthetic voiced harmonic signal with controlled F0 and spectral tilt."""
    t = np.linspace(0.0, duration_sec, int(sr * duration_sec), endpoint=False, dtype=np.float32)
    sig = np.zeros_like(t)
    harmonics = 8 if bright else 4
    for k in range(1, harmonics + 1):
        amp = (0.7 ** (k - 1)) if bright else (0.45 ** (k - 1))
        sig += amp * np.sin(2.0 * np.pi * (f0_hz * k) * t)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.45
    return sig.astype(np.float32)


def test_speaker_analyzer_detects_male_female_and_distinct_voices() -> None:
    sr = 16000
    male1 = _synth_harmonic_voice(112.0, duration_sec=1.2, sr=sr, bright=False)
    female1 = _synth_harmonic_voice(228.0, duration_sec=1.2, sr=sr, bright=True)
    male2 = _synth_harmonic_voice(142.0, duration_sec=1.2, sr=sr, bright=True)
    audio = np.concatenate([male1, female1, male2])

    segs = [
        TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=1.2, text="Hello there", language="en"),
        TranscriptSegment(id="seg_002", start_sec=1.2, end_sec=2.4, text="Hi! How are you?", language="en"),
        TranscriptSegment(id="seg_003", start_sec=2.4, end_sec=3.6, text="I am great, thanks.", language="en"),
    ]

    analyzer = SpeakerAnalyzer()
    seg_res_edge, profs_edge = analyzer.analyze_samples(audio, segs, sample_rate=sr, engine="edge_tts")

    assert seg_res_edge["seg_001"].gender == "male"
    assert seg_res_edge["seg_002"].gender == "female"
    assert seg_res_edge["seg_003"].gender == "male"
    assert seg_res_edge["seg_001"].voice_id == "vi-VN-NamMinhNeural"
    assert seg_res_edge["seg_002"].voice_id == "vi-VN-HoaiMyNeural"
    # Two male speakers with distinct F0/timbre should get different speaker IDs or pitch offsets
    assert len(profs_edge) >= 2
    if seg_res_edge["seg_001"].speaker_id != seg_res_edge["seg_003"].speaker_id:
        assert seg_res_edge["seg_001"].pitch_offset_hz != seg_res_edge["seg_003"].pitch_offset_hz

    seg_res_vn, _ = analyzer.analyze_samples(audio, segs, sample_rate=sr, engine="vieneu_tts")
    assert seg_res_vn["seg_001"].voice_id in ("Hải Đăng", "Thiện Minh", "Minh Đức", "Adam bựa", "Quang Sơn")
    assert seg_res_vn["seg_002"].voice_id in ("Mai Anh", "Ngọc Huyền", "Trúc Ly", "Thùy Dung", "Kim Thanh", "Ngọc Trân")


def test_naturalize_vietnamese_and_prosody() -> None:
    literal = "Tuy nhiên tôi không thể tin được điều này rất tốt và bạn có thể thử"
    natural = naturalize_vietnamese_for_dubbing(
        literal,
        style="natural_review",
        seg_idx=0,
        total_segs=2,
        speaker_gender="female",
    )
    assert "nhưng mà" in natural.lower()
    assert "ổn áp" in natural.lower()
    assert "mình" in natural.lower()
    assert natural.endswith(("nha.", "nhé!", "nè.", "á."))

    p_q = compute_segment_prosody("Ủa sao lại làm vậy hả?", emotion="question", slot_duration_sec=1.5)
    p_sad = compute_segment_prosody("Tiếc quá đi mất...", emotion="sad", slot_duration_sec=2.5)
    assert int(p_q.pitch.replace("Hz", "")) > int(p_sad.pitch.replace("Hz", ""))
    assert infer_emotion_from_text("Trời ơi xịn quá trời luôn!") == "excited"


def test_translation_prompt_includes_speaker_and_gender() -> None:
    segs = [
        TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=2.0, text="How are you?", language="en"),
    ]
    prompt = build_translation_prompt(
        segs,
        style="natural_review",
        speaker_map={"seg_001": {"speaker_id": "Nữ 1", "gender": "female"}},
    )
    assert '"speaker": "Nữ 1"' in prompt
    assert '"gender": "female"' in prompt


def test_dubbing_pipeline_populates_speaker_metadata(tmp_path: Path) -> None:
    from core.ffmpeg_engine import run_ffmpeg

    sr = 16000
    male = _synth_harmonic_voice(115.0, duration_sec=1.2, sr=sr, bright=False)
    female = _synth_harmonic_voice(230.0, duration_sec=1.2, sr=sr, bright=True)
    pcm = (np.clip(np.concatenate([male, female]), -1.0, 1.0) * 32767.0).astype(np.int16)

    wav_path = tmp_path / "dialog.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    mp4_path = tmp_path / "dialog.mp4"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=2.4",
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(mp4_path),
        ]
    )

    ctrl = ProjectController()
    ctrl.import_video(path=str(mp4_path), duration_sec=2.4, width=320, height=240, fps=30.0, has_audio=True)

    pipe = DubbingPipeline(ctrl)
    mock_segs = [
        TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=1.2, text="Hello!", language="en"),
        TranscriptSegment(id="seg_002", start_sec=1.2, end_sec=2.4, text="Hi there!", language="en"),
    ]
    res = pipe.run(
        engine="edge_tts",
        keep_bgm=False,
        auto_speaker_dubbing=True,
        mock_segments=mock_segs,
        mock_audio=True,
        translator_fn=lambda s, _st: [
            {"id": x.id, "vi_text": "Chào mọi người nha!" if x.id == "seg_001" else "Ủa chào anh nha!", "emotion": "excited"}
            for x in s
        ],
    )

    assert res["ok"] is True
    assert res["speakers_detected"] == 2
    assert len(ctrl.state.subtitles) == 2
    assert ctrl.state.subtitles[0].speaker_gender == "male"
    assert ctrl.state.subtitles[1].speaker_gender == "female"
    assert ctrl.state.subtitles[0].voice_id == "vi-VN-NamMinhNeural"
    assert ctrl.state.subtitles[1].voice_id == "vi-VN-HoaiMyNeural"
    assert len(ctrl.state.speaker_voices) == 2


def test_humorous_voices_add_laughs_sighs_and_prosody() -> None:
    assert is_humorous_voice("vi-VN-NamMinhNeural#funny") is True
    assert is_humorous_voice("Adam bựa") is True
    assert is_humorous_voice("vi-VN-HoaiMyNeural") is False
    assert resolve_edge_voice_name("vi-VN-HoaiMyNeural#funny") == "vi-VN-HoaiMyNeural"

    sad_line = naturalize_vietnamese_for_dubbing(
        "Cái này chán và khó quá",
        style="funny_douyin",
        seg_idx=0,
        total_segs=2,
        speaker_gender="male",
        max_syllables=20,
    )
    assert sad_line.startswith("Haizz...")

    happy_line = naturalize_vietnamese_for_dubbing(
        "Món này rất ngon và rất đẹp!",
        style="funny_douyin",
        seg_idx=1,
        total_segs=2,
        speaker_gender="female",
        max_syllables=20,
    )
    assert "hì hì" in happy_line.lower()

    p_sigh = compute_segment_prosody(sad_line, emotion="sigh", slot_duration_sec=2.0)
    p_laugh = compute_segment_prosody(happy_line, emotion="humorous", slot_duration_sec=2.0)
    assert int(p_laugh.pitch.replace("Hz", "")) > int(p_sigh.pitch.replace("Hz", ""))
    assert int(p_laugh.rate.replace("%", "")) > int(p_sigh.rate.replace("%", ""))


def test_zero_overlap_and_exact_selected_voice_lock(tmp_path: Path) -> None:
    from core.ffmpeg_engine import run_ffmpeg

    mp4_path = tmp_path / "tight_slots.mp4"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=8.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=120:sample_rate=44100:duration=8.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(mp4_path),
        ]
    )

    ctrl = ProjectController()
    ctrl.import_video(path=str(mp4_path), duration_sec=8.0, width=320, height=240, fps=30.0, has_audio=True)
    ctrl.set_tts_preferences(
        engine="edge_tts",
        voice="vi-VN-HoaiMyNeural",
        male_voice="vi-VN-NamMinhNeural#funny",
        female_voice="vi-VN-HoaiMyNeural#funny",
    )
    ctrl.set_dubbing_options(auto_speaker_dubbing=False)

    # Deliberately tight 1.0s slots with long 2.4s synthesized clips to verify zero overlap
    mock_segs = [
        TranscriptSegment(id=f"seg_{i:03d}", start_sec=i * 1.0, end_sec=(i + 1) * 1.0, text=f"Long line {i}", language="en")
        for i in range(4)
    ]
    used_voices: list[str] = []

    def _long_synth(txt: str, out_wav: Path, v: str, _eng: str) -> Path:
        used_voices.append(v)
        run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=2.4",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-acodec",
                "pcm_s16le",
                str(out_wav),
            ]
        )
        return out_wav

    pipe = DubbingPipeline(ctrl)
    res = pipe.run(
        voice="vi-VN-HoaiMyNeural",
        engine="edge_tts",
        keep_bgm=False,
        auto_speaker_dubbing=False,
        mock_segments=mock_segs,
        synthesizer_fn=_long_synth,
        translator_fn=lambda s, _st: [{"id": x.id, "vi_text": f"Câu dài số {x.id} kiểm tra không chồng giọng"} for x in s],
    )
    assert res["ok"] is True
    # 1) Exact voice lock: every single segment used the user's selected HoaiMy voice
    assert used_voices == ["vi-VN-HoaiMyNeural"] * 4
    assert all(s.voice_id == "vi-VN-HoaiMyNeural" for s in ctrl.state.subtitles)

    # 2) Zero audio clip overlap & zero subtitle overlap
    dub_clips = sorted(ctrl.state.get_track("A2_Dub_VI").clips, key=lambda c: c.start_sec)
    assert len(dub_clips) == 4
    for i in range(len(dub_clips) - 1):
        assert dub_clips[i].end_sec <= dub_clips[i + 1].start_sec + 1e-6

    subs = sorted(ctrl.state.subtitles, key=lambda s: s.start_sec)
    for i in range(len(subs) - 1):
        assert subs[i].end_sec <= subs[i + 1].start_sec + 1e-6


def test_custom_male_female_voices_and_ui_toggle() -> None:
    from PySide6.QtWidgets import QApplication

    from ai.gemini_agent import GeminiVideoAgent
    from core.speaker_analyzer import SpeakerProfile, assign_voices_to_speakers
    from ui.chat_panel import ChatPanel

    _app = QApplication.instance() or QApplication([])

    profs = [
        SpeakerProfile(speaker_id="Nam 1", gender="male", f0_median_hz=120.0, voice_id=""),
        SpeakerProfile(speaker_id="Nữ 1", gender="female", f0_median_hz=220.0, voice_id=""),
    ]
    cast = assign_voices_to_speakers(
        profs,
        engine="vieneu_tts",
        male_voice="Thiện Minh",
        female_voice="Ngọc Huyền",
    )
    assert cast["Nam 1"].voice_id == "Thiện Minh"
    assert cast["Nữ 1"].voice_id == "Ngọc Huyền"

    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl)
    panel = ChatPanel(agent)
    try:
        # Auto ON -> Male/Female row visible, single voice combo & button hidden
        panel._auto_speaker_chk.setChecked(True)
        assert not panel._gender_voice_row.isHidden()
        assert panel._tts_voice_combo.isHidden()
        assert panel._demo_single_btn.isHidden()

        # Auto OFF -> only 1 single voice combo & button visible, Male/Female row hidden
        panel._auto_speaker_chk.setChecked(False)
        assert panel._gender_voice_row.isHidden()
        assert not panel._tts_voice_combo.isHidden()
        assert not panel._demo_single_btn.isHidden()
    finally:
        panel.close()


def test_voice_demo_random_text_and_synthesis(tmp_path: Path, monkeypatch) -> None:
    from core.ffmpeg_engine import run_ffmpeg
    from core.tts_engine import (
        DEMO_FUNNY_SAMPLE_TEXTS,
        DEMO_SAMPLE_TEXTS,
        TTSEngine,
        pick_random_demo_text,
    )

    t1 = pick_random_demo_text("vi-VN-HoaiMyNeural")
    assert t1 in DEMO_SAMPLE_TEXTS
    t2 = pick_random_demo_text("vi-VN-HoaiMyNeural", last_text=t1)
    assert t2 in DEMO_SAMPLE_TEXTS and t2 != t1

    tf = pick_random_demo_text("vi-VN-NamMinhNeural#funny")
    assert tf in DEMO_FUNNY_SAMPLE_TEXTS

    engine = TTSEngine()
    called: list[dict[str, object]] = []

    def _fake_synth(text, out_wav, voice="", engine="edge_tts", rate="+0%", pitch="+0Hz", volume="+0%", **_kw):
        called.append({"text": text, "voice": voice, "engine": engine, "rate": rate, "pitch": pitch})
        run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=0.8",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-acodec",
                "pcm_s16le",
                str(out_wav),
            ]
        )
        return Path(out_wav)

    monkeypatch.setattr(engine, "synthesize", _fake_synth)
    wav_path, used_text, dur = engine.synthesize_demo(
        voice="vi-VN-HoaiMyNeural#funny",
        engine="edge_tts",
        cache_dir=tmp_path,
    )
    assert wav_path.exists()
    assert used_text in DEMO_FUNNY_SAMPLE_TEXTS
    assert dur >= 0.7
    assert called[0]["voice"] == "vi-VN-HoaiMyNeural#funny"


def test_prebuilt_instant_demos_exist_for_all_voices(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from core.tts_engine import (
        EDGE_VI_VOICES,
        GTTS_VI_VOICES,
        TIKTOK_VI_VOICES,
        VIENEU_VOICE_CATALOG,
        get_prebuilt_demo_clip,
    )
    from ui.voice_demo import VoiceDemoPlayer

    _app = QApplication.instance() or QApplication([])

    all_voices = [*TIKTOK_VI_VOICES, *GTTS_VI_VOICES, *EDGE_VI_VOICES, *VIENEU_VOICE_CATALOG]
    assert len(all_voices) == 22
    seen_files: set[str] = set()
    for vid, _lbl in all_voices:
        clip = get_prebuilt_demo_clip(vid)
        assert clip is not None, f"Missing pre-built demo for {vid}"
        wav_p, txt, dur = clip
        assert wav_p.exists() and wav_p.stat().st_size > 1000
        assert wav_p.name not in seen_files, f"Duplicate demo file {wav_p.name} for {vid}"
        seen_files.add(wav_p.name)
        assert len(txt) > 5
        assert dur > 0.5

    # Verify VoiceDemoPlayer plays instantly without calling synthesize_demo
    player = VoiceDemoPlayer()
    monkeypatch.setattr(
        player._tts,
        "synthesize_demo",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("Should not synthesize when pre-built exists")),
    )
    monkeypatch.setattr("ui.voice_demo._play_wav_async", lambda _p: None)
    played: list[tuple[str, str]] = []
    player.demo_playing.connect(lambda lbl, txt: played.append((lbl, txt)))

    player.play_demo("edge_tts", "vi-VN-HoaiMyNeural", "Hoài My — Nữ")
    player.stop(emit_signal=False)
    assert len(played) == 1
    assert played[0][0] == "Hoài My"


def test_all_dub_styles_and_custom_prompt() -> None:
    from PySide6.QtWidgets import QApplication

    from ai.gemini_agent import GeminiVideoAgent
    from ai.prompts import DUB_STYLE_IDS, DUB_STYLES, STYLE_GUIDES
    from ui.chat_panel import ChatPanel

    _app = QApplication.instance() or QApplication([])

    assert len(DUB_STYLES) == 16
    for required in (
        "manhua_review",
        "funny_douyin",
        "movie_recap",
        "science_analysis",
        "comparison_vs",
        "historical_epic",
        "mythology_legend",
        "horror_mystery",
        "custom",
    ):
        assert required in DUB_STYLE_IDS
        assert required in STYLE_GUIDES

    segs = [TranscriptSegment(id="seg_001", start_sec=0.0, end_sec=3.0, text="男主一拳打飞反派", language="zh")]
    p_manhua = build_translation_prompt(segs, style="manhua_review")
    assert "Chuối Sub" in p_manhua and "Bơ Review" in p_manhua
    assert "Lời dẫn truyện" in p_manhua and "Lời thoại nhân vật" in p_manhua and "Độc thoại nội tâm" in p_manhua

    p_custom = build_translation_prompt(segs, style="custom", custom_style_prompt="Giọng miền Tây hài hước")
    assert "Giọng miền Tây hài hước" in p_custom

    pr_fast = compute_segment_prosody("Anh main bật hack rồi!", dub_style="manhua_review")
    pr_horror = compute_segment_prosody("Giữa đêm khuya tĩnh lặng...", dub_style="horror_mystery")
    assert int(pr_fast.pitch.replace("Hz", "")) > int(pr_horror.pitch.replace("Hz", ""))
    assert int(pr_fast.rate.replace("%", "")) > int(pr_horror.rate.replace("%", ""))

    ctrl = ProjectController()
    agent = GeminiVideoAgent(ctrl)
    panel = ChatPanel(agent)
    try:
        assert panel._dub_style_combo.count() == 16
        idx_custom = panel._dub_style_combo.findData("custom")
        panel._dub_style_combo.setCurrentIndex(idx_custom)
        assert not panel._custom_style_edit.isHidden()

        idx_manhua = panel._dub_style_combo.findData("manhua_review")
        panel._dub_style_combo.setCurrentIndex(idx_manhua)
        assert panel._custom_style_edit.isHidden()
    finally:
        panel.close()
