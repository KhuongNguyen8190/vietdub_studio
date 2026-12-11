---
name: vn-douyin-dubbing-pipeline
description: Localization, smart sentence segmentation, Edge-TTS/VieNeu-TTS synthesis, FFmpeg atempo duration alignment, BGM ducking, and Windows UTF-8 ASS subtitle generation rules for ZH/EN to Vietnamese short-video dubbing.
---

# Vietnamese Douyin/TikTok Dubbing Pipeline Skill

## 1. Golden Rules for ZH/EN -> Vietnamese Localization
- **Natural Spoken Vietnamese (Thoát ý, đúng văn phong video ngắn):**
  - Never translate word-for-word or keep stiff Sino-Vietnamese (Hán-Việt) structures from Chinese Douyin scripts.
  - Adapt idioms, exclamations, and pacing to Vietnamese TikTok/Reels culture depending on requested `style`:
    - `natural_review`: Mộc mạc, lôi cuốn, dùng từ tự nhiên ("Anh em xem này...", "Thật sự không thể tin nổi").
    - `funny_douyin`: Hài hước, bắt trend nhẹ nhàng, câu ngắn gọn, nhấn nhá ("Ối dồi ôi", "Ảo thật đấy").
    - `storytelling`: Truyền cảm, mạch lạc, có nhịp nghỉ cảm xúc.
    - `professional`: Súc tích, chuẩn xác, rõ ý cho video kiến thức/tech.
- **Syllable Budget (Kiểm soát độ dài âm tiết để khớp khung hình):**
  - Natural Vietnamese TTS (`vi-VN-NamMinhNeural`, `vi-VN-HoaiMyNeural`) speaks cleanly at **4.0 to 4.8 syllables/second**.
  - For a slot of `slot_duration` seconds, target `max_syllables = max(3, int(slot_duration * 4.5))`.
  - If a translated line exceeds `1.15 * max_syllables`, rewrite it concisely BEFORE calling TTS so `atempo` never sounds robotic.

## 2. Smart Sentence & Clause Segmentation (VideoLingo Pattern)
- Inspired by `third_party/VideoLingo`:
  - Never cut in the middle of a phrase or compound Vietnamese word (e.g., never split `"điện / thoại"` or `"không / thể"` across lines or segments).
  - Use `faster-whisper(..., word_timestamps=True)` and group words into segments bounded by punctuation (`。`, `！`, `？`, `.`, `!`, `?`, `，`, `,`), pause gaps (`>= 0.35s`), max duration (`<= 5.0s`), and max character length (`<= 38` chars per subtitle segment for 9:16 vertical video).
  - For 2-line display wrapping in `.ass`: split near the midpoint at whitespace or punctuation so each line is `<= 34` characters.

## 3. Audio Separation & BGM Preservation
- Douyin videos rely heavily on background music and sound effects.
- Separation priority chain (`core/separator_engine.py`):
  1. `audio-separator` (MDX-Net / Demucs ONNX) -> produces clean `instrumental.wav` + `vocals.wav`.
  2. `demucs` CLI fallback if installed.
  3. **Zero-crash FFmpeg fallback:** If neither heavy ML separator is installed on a CPU-only setup, attenuate center-channel vocals using FFmpeg `pan`/`stereotools` or retain attenuated source audio (`volume=0.25`) so dubbing never fails.

## 4. Duration Alignment (`atempo` & Gap Management)
- Let `slot_duration = seg.end_sec - seg.start_sec` (minimum `0.3s`), and `tts_duration = probe(raw_tts)`.
- Compute `ratio = tts_duration / slot_duration`:
  - If `0.92 <= ratio <= 1.05`: keep natural speed (`1.0x`), pad silence if slightly shorter.
  - If `ratio > 1.05`: speed up audio via FFmpeg `atempo`.
    - **Safe Natural Range:** `0.90 <= atempo <= 1.30`.
    - If `ratio > 1.30` and there is empty gap after `seg.end_sec` (before `next_seg.start_sec - 0.05`), borrow up to half the gap or extend `slot_duration` up to `min(next_start - 0.05, start + tts_duration / 1.28)` before capping `atempo`.
    - Note: FFmpeg `atempo` accepts `[0.5, 100.0]`; if chaining is ever needed outside `[0.5, 2.0]`, chain `atempo=...,atempo=...`.
  - If `ratio < 0.90`: do NOT slow down below `0.90x` (sounds slurred); keep `1.0x` (or `0.95x`) and pad trailing silence with `apad` so voice aligns cleanly to the start of the visual cue.

## 5. Audio Mixing & Auto-Ducking
- Default mix (`AudioMixConfig`): `bgm_volume = 0.35`, `dub_volume = 1.0`, `auto_ducking = True`.
- When `auto_ducking=True`, use FFmpeg `sidechaincompress` keyed by the combined `A2_Dub_VI` track against `A1_BGM`:
  - `threshold=0.03:ratio=6:attack=40:release=350:level_sc=1` (drops BGM by ~`-12dB` smoothly whenever Vietnamese speech is active, and restores BGM during pauses).
- Finish final audio bus with `loudnorm=I=-14:TP=-1.5:LRA=11` for TikTok/Shorts loudness parity.

## 6. Vietnamese UTF-8 `.ass` Subtitles on Windows
- Always write `.ass` files with `encoding="utf-8-sig"` (UTF-8 with BOM) and `\r\n` or `\n` line endings so Windows `libass` renders every Vietnamese tone mark (`ă, â, đ, ê, ô, ơ, ư, ắ, ằ, ẳ, ẵ, ặ...`) cleanly without tofu boxes (`□`).
- **Font Selection:** Prefer `Be Vietnam Pro`, `Montserrat`, `Segoe UI`, or `Arial` (verified installed on Windows with full Latin Extended-Additional glyph coverage). Provide `fontsdir` pointing to `assets/fonts` when custom fonts are bundled.
- **CapCut Vertical Safe Zone (1080x1920):**
  - `PlayResX: 1080`, `PlayResY: 1920`
  - Bottom style (`\an2`): `MarginV: 260` (stays safely above TikTok/Douyin bottom caption & avatar overlay).
  - Bold white text (`&H00FFFFFF`), crisp dark outline (`OutlineColour: &H00000000`, `Outline: 4`), soft drop shadow (`Shadow: 2`), `BorderStyle: 1`.
