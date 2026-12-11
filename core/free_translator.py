"""Zero-API-key free Vietnamese translator (optional local Ollama + free Google Translate endpoint)."""

from __future__ import annotations

import json
import os
import re
from typing import Iterable

from core.asr_engine import TranscriptSegment


def _translate_via_ollama(
    segments: list[TranscriptSegment],
    style: str,
    speaker_map: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, str]] | None:
    """Use a local Ollama LLM if OLLAMA_MODEL is configured and reachable."""
    model = os.getenv("OLLAMA_MODEL", "").strip()
    if not model:
        return None
    base_url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    payload = [
        {
            "id": s.id,
            "speaker": (speaker_map or {}).get(s.id, {}).get("speaker_id", "Speaker 1"),
            "gender": (speaker_map or {}).get(s.id, {}).get("gender", "unknown"),
            "source_text": s.text,
        }
        for s in segments
    ]
    prompt = (
        f"Dịch các câu sau sang Tiếng Việt khẩu ngữ tự nhiên (phong cách {style}), giữ đúng xưng hô theo giới tính nhân vật (nam/nữ), "
        "thêm từ đệm tự nhiên (nha, nhé, nè, á, ủa, trời ơi) và dấu phẩy ngắt nhịp thở để lồng tiếng nghe như người Việt thật. "
        'Chỉ trả về JSON array dạng [{"id":"...","vi_text":"...","emotion":"neutral|excited|question|sad|humorous"}].\n'
        + json.dumps(payload, ensure_ascii=False)
    )
    try:
        import requests

        resp = requests.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
            },
            timeout=60,
        )
        if resp.status_code != 200:
            return None
        content = resp.json().get("message", {}).get("content", "")
        fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
        if fence:
            content = fence.group(1).strip()
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            parsed = next((v for v in parsed.values() if isinstance(v, list)), [])
        if isinstance(parsed, list) and parsed:
            return [
                {"id": str(item["id"]), "vi_text": str(item["vi_text"])}
                for item in parsed
                if isinstance(item, dict) and "id" in item and "vi_text" in item
            ]
    except Exception:
        return None
    return None


def translate_text_free_gtranslate(text: str, source_lang: str = "auto", target_lang: str = "vi") -> str:
    """Translate a single string via the free public Google Translate endpoint (no API key)."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    import requests

    resp = requests.get(
        "https://translate.googleapis.com/translate_a/single",
        params={
            "client": "gtx",
            "sl": source_lang,
            "tl": target_lang,
            "dt": "t",
            "q": cleaned,
        },
        timeout=12,
    )
    resp.raise_for_status()
    data = resp.json()
    chunks = data[0] if isinstance(data, list) and data else []
    translated = "".join(str(part[0]) for part in chunks if isinstance(part, list) and part and part[0])
    return translated.strip() or cleaned


_NATURAL_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\bLấy một phần tóc ở mỗi bên\b", "Mọi người lấy mỗi bên một lọn tóc nhỏ"),
    (r"\bbuộc chúng lại với nhau\b", "buộc gọn lại với nhau"),
    (r"\brất dễ dàng\b", "cực kỳ dễ luôn"),
    (r"\brất đẹp\b", "xinh lắm luôn"),
    (r"\brất ngon\b", "ngon xỉu luôn"),
    (r"\brất tốt\b", "ổn áp lắm luôn"),
    (r"\brất tệ\b", "toang thật sự"),
    (r"\brất tự nhiên\b", "nhìn tự nhiên lắm"),
    (r"\btuy nhiên\b", "nhưng mà"),
    (r"\bdo đó\b", "nên là"),
    (r"\bvì vậy\b", "thành ra là"),
    (r"\bkhông thể tin được\b", "không tin nổi luôn á"),
    (r"\btiếp theo\b", "kế tiếp nè"),
    (r"\bnhư thế này\b", "như vầy nha"),
    (r"\bnhư thế nào\b", "sao ta"),
    (r"\btại sao bạn lại\b", "ủa sao bạn lại"),
    (r"\bchờ một chút\b", "đợi xíu nha"),
    (r"\bđừng lo lắng\b", "đừng có lo nha"),
    (r"\bcảm ơn rất nhiều\b", "cảm ơn nhiều lắm luôn á"),
    (r"\bxin lỗi\b", "ui xin lỗi nha"),
    (r"\bchúng ta hãy\b", "tụi mình cùng"),
    (r"\bhãy cùng\b", "cùng"),
    (r"\bbạn có biết không\b", "mọi người biết không"),
    (r"\bbạn có thể\b", "mọi người có thể"),
    (r"\bthực sự rất\b", "cực kỳ"),
    (r"\bvô cùng\b", "cực kỳ"),
    (r"\bxin chào mọi người\b", "hello mọi người nha"),
    (r"\brất vui\b", "vui quá trời luôn"),
    (r"\brất buồn\b", "buồn ghê á"),
    (r"\brất khó\b", "khó nhằn phết"),
    (r"\bkhông biết\b", "chả biết nữa"),
    (r"\btất nhiên\b", "dĩ nhiên rồi"),
    (r"\bquá tuyệt vời\b", "đỉnh nóc luôn á"),
    (r"\bthật tuyệt vời\b", "xịn thật sự luôn"),
]

_BREATH_CONJUNCTIONS_RE = re.compile(
    r"\s+(nhưng mà|nên là|thành ra|cơ mà|xong rồi|với lại|tại vì|bởi vì)\s+",
    flags=re.IGNORECASE,
)


def infer_emotion_from_text(text: str) -> str:
    """Infer lightweight prosody emotion tag from punctuation, vocalizations, and Vietnamese cues."""
    low = text.lower().strip()
    if any(k in low for k in ("ha ha", "haha", "hì hì", "khà khà", "hehe", "mắc cười", "cười xỉu", "bựa", "lầy")):
        return "humorous"
    if any(k in low for k in ("haizz", "hazz", "thở dài", "thôi xong", "cạn lời", "mệt ghê")):
        return "sigh"
    if "?" in low or any(k in low for k in ("ủa ", "hả", "sao vậy", "vậy trời", "đúng không")):
        return "question"
    if "!" in low or any(k in low for k in ("trời ơi", "xịn", "đỉnh", "xỉu", "quá trời", "wow", "cực kỳ")):
        return "excited"
    if "..." in low or any(k in low for k in ("buồn", "tiếc", "thương", "xót", "khóc")):
        return "sad"
    return "neutral"


def _insert_breathing_pauses(text: str) -> str:
    """Insert a comma before natural Vietnamese conjunctions in longer sentences for TTS breathing."""
    if len(text.split()) < 8:
        return text

    def _repl(match: re.Match[str]) -> str:
        prefix = text[: match.start()]
        if prefix.rstrip().endswith((",", ".", "!", "?", "...")):
            return match.group(0)
        return f", {match.group(1)} "

    return _BREATH_CONJUNCTIONS_RE.sub(_repl, text, count=1)


def naturalize_vietnamese_for_dubbing(
    text: str,
    style: str = "natural_review",
    seg_idx: int = 0,
    total_segs: int = 1,
    speaker_gender: str = "unknown",
    max_syllables: int = 0,
) -> str:
    """
    Post-process literal Vietnamese translations into warmer, natural spoken Vietnamese
    with comfortable TTS breathing rhythm and gender-aware colloquial phrasing.
    """
    out = re.sub(r"\s+", " ", text.strip())
    if not out:
        return out

    for pattern, repl in _NATURAL_REPLACEMENTS:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)

    # Soften stiff first-person "Tôi" in casual spoken styles
    if style in ("natural_review", "funny_douyin", "manhua_review", "drama_gossip", "sales_livestream"):
        first_person = "mình" if speaker_gender != "male" or seg_idx % 2 == 0 else "tôi"
        if speaker_gender == "female":
            first_person = "mình"
        out = re.sub(r"\bTôi\b", first_person.capitalize(), out)
        out = re.sub(r"\btôi\b", first_person, out)

    out = _insert_breathing_pauses(out)
    out = out[0].upper() + out[1:]

    words_count = len(out.split())
    budget_ok = max_syllables <= 0 or (words_count + 2) <= max_syllables

    already_soft = re.search(
        r"(nhé|nha|nè|nhỉ|luôn|đấy|đó|rồi|ạ|á|ta|trời|hả|vậy|chứ|ha ha|hì hì)[.!?]*$",
        out,
        flags=re.IGNORECASE,
    )
    if budget_ok and not already_soft and words_count >= 3 and style in ("natural_review", "funny_douyin", "storytelling"):
        if out.endswith("?"):
            base = out.rstrip("? ")
            out = f"{base} vậy ta?" if style == "funny_douyin" else f"{base} hả?"
        elif out.endswith("!"):
            base = out.rstrip("! ")
            out = f"{base} luôn á!"
        else:
            base = out.rstrip(".! ")
            if seg_idx == 0:
                out = f"{base} nha."
            elif seg_idx == total_segs - 1 and style != "storytelling":
                out = f"{base} nhé!"
            elif seg_idx % 3 == 1:
                out = f"{base} nè."
            elif seg_idx % 3 == 2:
                out = f"{base} luôn á."

    # Expressive comedic vocalizations (sighs & laughs) for humorous / gossip styles only
    if style in ("funny_douyin", "drama_gossip") and words_count >= 3:
        low_out = out.lower()
        has_vocal_cue = any(
            k in low_out
            for k in ("ha ha", "haha", "hì hì", "khà khà", "haizz", "hazz", "trời đất", "ủa ")
        )
        extra_room = max_syllables <= 0 or (len(out.split()) + 3) <= max_syllables
        if not has_vocal_cue and extra_room:
            if any(k in low_out for k in ("không ", "chán", "mệt", "khó", "toang", "buồn", "lỗi", "tệ", "chịu")):
                out = f"Haizz... {out[0].lower()}{out[1:]}"
            elif any(k in low_out for k in ("xịn", "đỉnh", "vui", "xinh", "ngon", "cười", "hay", "thích")) or out.endswith("!"):
                laugh = "Hì hì" if speaker_gender == "female" else "Ha ha"
                out = f"{laugh}, {out[0].lower()}{out[1:]}"
            elif seg_idx % 3 == 1:
                out = f"Ha ha, {out[0].lower()}{out[1:]}"

    return out


def translate_segments_free(
    segments: Iterable[TranscriptSegment],
    style: str = "natural_review",
    speaker_map: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """
    Translate TranscriptSegments to natural spoken Vietnamese without requiring any paid API key.
    Tries local Ollama (if OLLAMA_MODEL is set), then free Google Translate + Vietnamese naturalizer.
    """
    seg_list = list(segments)
    if not seg_list:
        return []

    ollama_res = _translate_via_ollama(seg_list, style=style, speaker_map=speaker_map)
    if ollama_res and len(ollama_res) == len(seg_list):
        return ollama_res

    results: list[dict[str, str]] = []
    total = len(seg_list)
    for idx, seg in enumerate(seg_list):
        spk_info = (speaker_map or {}).get(seg.id, {})
        gender = spk_info.get("gender", "unknown")
        slot = max(0.3, seg.end_sec - seg.start_sec)
        max_syllables = max(4, int(round(slot * 4.6)))
        try:
            vi = translate_text_free_gtranslate(seg.text, source_lang="auto", target_lang="vi")
            vi = naturalize_vietnamese_for_dubbing(
                vi,
                style=style,
                seg_idx=idx,
                total_segs=total,
                speaker_gender=gender,
                max_syllables=max_syllables,
            )
        except Exception:
            vi = seg.text
        results.append(
            {
                "id": seg.id,
                "vi_text": vi,
                "emotion": infer_emotion_from_text(vi),
            }
        )
    return results
