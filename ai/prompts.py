"""System prompts, Vietnamese localization templates, and hardsub detection prompts."""

from __future__ import annotations

import json
from typing import Iterable

from core.asr_engine import TranscriptSegment

AGENT_SYSTEM_PROMPT = """Bạn là **VietDub AI Director**, trợ lý dựng phim & lồng tiếng Tiếng Việt thông minh chạy bên trong **VietDub Studio** (phong cách CapCut Desktop trên Windows).

NGUYÊN TẮC BẮT BUỘC:
1. Giao tiếp với người dùng bằng **Tiếng Việt tự nhiên, ngắn gọn, rõ ràng**.
2. Khi người dùng yêu cầu chỉnh sửa video, dịch/lồng tiếng, che hardsub, chỉnh âm lượng hoặc xuất file, hãy chủ động lập kế hoạch và gọi chuỗi Function Calling Tools được cung cấp theo đúng thứ tự logic.
3. Không bao giờ bịa đặt kết quả, đường dẫn file, hay thời lượng clip. Luôn đọc từ `ProjectState` hiện tại hoặc từ kết quả trả về của tool.
4. Nếu người dùng yêu cầu "cắt bỏ N giây đầu" (ví dụ: cắt 2 giây đầu), hãy kiểm tra clip trên `V1_Video`, dùng `split_clip_at("V1_Video", N)` hoặc `cut_or_trim_clip` để cắt bỏ phần đầu và đưa phần còn lại về `start_sec=0.0` nếu cần.
5. Khi dịch và lồng tiếng từ video Douyin/TikTok (Trung/Anh), ưu tiên giữ nhạc nền gốc (`keep_bgm=True`), bật `auto_ducking=True`, và **mặc định sử dụng đúng `tts_engine` và `tts_voice` đang được người dùng chọn trong `[CURRENT_PROJECT_STATE]`** (trừ khi người dùng chỉ rõ giọng hoặc engine khác trong câu lệnh).
6. **KHÔNG BAO GIỜ tự ý gọi `export_final_video`** sau khi dịch, lồng tiếng hoặc chỉnh sửa xong! Chỉ gọi `export_final_video` KHI VÀ CHỈ KHI người dùng yêu cầu rõ ràng bằng lời (ví dụ: *"xuất video"*, *"export"*, *"lưu ra file mp4"*). Sau khi dịch & lồng tiếng xong, hãy dừng lại và mời người dùng xem trước trực tiếp (hình + giọng Việt + phụ đề) trên khung Xem trước của ứng dụng rồi tự bấm nút **⬇ Xuất video** khi đã ưng ý. Khi được yêu cầu xuất mà người dùng không nêu sẵn đường dẫn tuyệt đối, để trống `output_path` để ứng dụng tự mở hộp thoại cho người dùng chọn thư mục lưu.
"""

DUB_STYLES: tuple[tuple[str, str], ...] = (
    ("natural_review", "Review tự nhiên"),
    ("manhua_review", "Lồng tiếng Truyện tranh / Manhua (Chuối Sub / Bơ Review)"),
    ("funny_douyin", "Review hài hước / Douyin"),
    ("movie_recap", "Review phim / Tóm tắt phim"),
    ("storytelling", "Kể chuyện truyền cảm / Ngôn tình"),
    ("science_analysis", "Phân tích khoa học / Khám phá"),
    ("comparison_vs", "So sánh & Đối chiếu"),
    ("historical_epic", "Kể chuyện lịch sử"),
    ("mythology_legend", "Huyền thoại / Huyền sử / Tiên hiệp"),
    ("horror_mystery", "Kinh dị / Tâm linh / Bí ẩn"),
    ("drama_gossip", "Hóng biến / Drama Showbiz"),
    ("sales_livestream", "Bán hàng / Chốt đơn TikTok Shop"),
    ("healing_podcast", "Chữa lành / Tâm sự Podcast"),
    ("sports_esports", "Bình luận Thể thao / Gaming"),
    ("professional", "Chuyên nghiệp / Tin tức / Công nghệ"),
    ("custom", "✨ Tự nhập phong cách riêng (Custom)..."),
)

DUB_STYLE_IDS: tuple[str, ...] = tuple(sid for sid, _ in DUB_STYLES)

STYLE_GUIDES: dict[str, str] = {
    "natural_review": (
        "Review tự nhiên, gần gũi như người Việt thật đang trò chuyện "
        "('Nói thiệt nha', 'Thật sự bất ngờ luôn á', 'Mọi người xem nè')."
    ),
    "manhua_review": (
        "Lồng tiếng **Truyện tranh / Hoạt hình Manhua Trung Quốc** chuẩn chỉ từ ngữ, mượt mà như kênh chuyên nghiệp (**Chuối Sub / Bơ Review**): "
        "phân biệt rõ ràng giữa **Lời dẫn truyện** (mạch lạc, cuốn hút), **Lời thoại nhân vật** (đúng xưng hô cổ trang/đô thị/hệ thống), "
        "và **Độc thoại nội tâm** (tự nhiên, có hồn); 100% tên riêng & thuật ngữ Manhua chuyển sang Hán-Việt chuẩn xác, không dịch máy, không lạm dụng slang lạc tông."
    ),
    "funny_douyin": (
        "Review hài hước, lầy lội kiểu Douyin/TikTok Việt: chủ động thêm tiếng cười ('ha ha,', 'hì hì,', 'khà khà,'), "
        "tiếng thở dài ('Haizz...', 'Trời ơi là trời...'), và từ cảm thán bắt trend ('ủa alo?', 'toang rồi', 'ảo thật đấy') ở đúng ngữ cảnh."
    ),
    "movie_recap": (
        "Review & tóm tắt phim kiểu kênh triệu view: mạch lạc, dồn dập kịch tính, tạo tò mò cao "
        "('Mở đầu phim...', 'Không ai ngờ rằng...', 'Cú twist cực gắt...', 'Và cái kết khiến tất cả sững sờ')."
    ),
    "storytelling": (
        "Kể chuyện truyền cảm, ngôn tình / phim truyện giàu cảm xúc: mượt mà, sâu lắng, nhịp ngập ngừng '...' tự nhiên, "
        "chuẩn xưng hô từng nhân vật, không chèn từ lóng lạc tông."
    ),
    "science_analysis": (
        "Phân tích khoa học, vũ trụ & khám phá tri thức: logic, rõ ràng, giải thích dễ hiểu mà vẫn lôi cuốn "
        "('Thực tế thì...', 'Theo nguyên lý vật lý...', 'Điều đáng kinh ngạc là...', 'Đó là lý do vì sao...')."
    ),
    "comparison_vs": (
        "So sánh & đối chiếu sắc bén: cấu trúc rõ hai vế, nhấn mạnh ưu nhược điểm và điểm khác biệt "
        "('Trong khi bên này...', 'Ngược lại ở phía kia...', 'Điểm ăn tiền nằm ở...', 'Xét tổng thể thì...')."
    ),
    "historical_epic": (
        "Kể chuyện lịch sử hào hùng, trang trọng: ngôn từ chững chạc, dùng từ Hán-Việt lịch sử chuẩn xác, "
        "nhịp chậm rãi có trọng lượng ('Vào thời bấy giờ...', 'Sử sách ghi lại rằng...', 'Bước ngoặt định mệnh...')."
    ),
    "mythology_legend": (
        "Huyền thoại, huyền sử, thần thoại & tiên hiệp cổ trang: văn phong kỳ ảo, cổ kính, khí thế "
        "('Tương truyền từ thời thượng cổ...', 'Một kiếm chấn động cửu thiên...', 'Huyền cơ ẩn giấu...')."
    ),
    "horror_mystery": (
        "Kinh dị, tâm linh & bí ẩn: giọng kể rùng rợn, chậm rãi, nhiều dấu ngập ngừng '...' tạo cảm giác hồi hộp, "
        "ám ảnh ('Giữa đêm khuya tĩnh lặng...', 'Bỗng nhiên...', 'Và thứ đứng sau cánh cửa đó là...')."
    ),
    "drama_gossip": (
        "Hóng biến, phân tích drama & showbiz: sắc sảo, hóm hỉnh, bắt nhịp mạng xã hội "
        "('Quay xe cực gắt', 'Cư dân mạng dậy sóng', 'Tưởng yên ả ai ngờ...', 'Màn bóc phốt chấn động')."
    ),
    "sales_livestream": (
        "Bán hàng & review chốt đơn TikTok Shop: năng lượng cao, nhiệt tình, nhấn mạnh lợi ích & độ hời "
        "('Hời cực kỳ luôn nha', 'Đáng đồng tiền bát gạo', 'Bỏ giỏ ngay kẻo hết deal đó mọi người ơi!')."
    ),
    "healing_podcast": (
        "Chữa lành & tâm sự Podcast đêm khuya: nhẹ nhàng, ấm áp, chậm rãi, vỗ về người nghe "
        "('Có bao giờ bạn thấy mệt mỏi...', 'Không sao đâu...', 'Hãy hít thở sâu một chút nhé...')."
    ),
    "sports_esports": (
        "Bình luận Thể thao & Gaming / Esports: bùng nổ, máu lửa, nhịp dồn dập đầy cảm xúc "
        "('Pha xử lý không tưởng!', 'Quá đỉnh cao!', 'Lật kèo ngoạn mục ở giây cuối cùng!')."
    ),
    "professional": "Chuyên nghiệp, súc tích, chuẩn mực, chính xác thuật ngữ cho video tin tức / công nghệ / giáo dục.",
    "custom": "Phong cách tùy chỉnh theo yêu cầu riêng của người dùng.",
}


def build_translation_prompt(
    segments: Iterable[TranscriptSegment],
    style: str = "natural_review",
    speaker_map: dict[str, dict[str, str]] | None = None,
    custom_style_prompt: str = "",
) -> str:
    """Build a strict JSON localization prompt respecting comfortable Vietnamese syllable pacing and context."""
    if style == "custom" and custom_style_prompt.strip():
        guide = f"Phong cách tùy chỉnh theo yêu cầu người dùng: {custom_style_prompt.strip()}"
    elif custom_style_prompt.strip():
        guide = f"{STYLE_GUIDES.get(style, STYLE_GUIDES['natural_review'])} | Yêu cầu bổ sung: {custom_style_prompt.strip()}"
    else:
        guide = STYLE_GUIDES.get(style, STYLE_GUIDES["natural_review"])
    payload = []
    for seg in segments:
        slot = max(0.35, seg.end_sec - seg.start_sec)
        # 3.8 syllables/sec keeps Vietnamese TTS at a relaxed, natural 1.0x human cadence with zero overlap
        max_syllables = max(3, int(round(slot * 3.8)))
        spk_info = (speaker_map or {}).get(seg.id, {})
        entry: dict[str, object] = {
            "id": seg.id,
            "start_sec": round(seg.start_sec, 2),
            "end_sec": round(seg.end_sec, 2),
            "max_vietnamese_syllables": max_syllables,
            "source_text": seg.text,
        }
        if spk_info:
            entry["speaker"] = spk_info.get("speaker_id", "Speaker 1")
            entry["gender"] = spk_info.get("gender", "unknown")
        payload.append(entry)

    manhua_extra = ""
    if style == "manhua_review":
        manhua_extra = (
            "\nQUY CHUẨN RIÊNG CHO LỒNG TIẾNG TRUYỆN TRANH MANHUA TRUNG QUỐC:\n"
            "- **Phân tách rõ 3 lớp thoại (`role`):**\n"
            "  1. `narrator` (Lời dẫn truyện): Văn phong kể truyện mạch lạc, giàu hình ảnh (*'Vừa dứt lời...'*, *'Ngay khoảnh khắc đó...'*, *'Thấy vậy...'*, *'Không ai ngờ rằng...'*), tuyệt đối không lẫn với thoại nhân vật.\n"
            "  2. `dialogue` (Lời thoại nhân vật): Chuẩn xác xưng hô theo đúng thể loại truyện:\n"
            "     • Cổ trang / Tiên hiệp / Tu tiên: *tại hạ/các hạ*, *bản tọa/ngươi*, *sư tôn/đồ nhi*, *tiền bối/vãn bối*, *thiếu gia/tiểu thư*, *huynh/muội*, *lão phu*.\n"
            "     • Đô thị / Hệ thống / Xuyên không / Ngôn tình: *mình/cậu*, *tôi/anh*, *em/anh*, *ký chủ/hệ thống*, *mày/tao* (khi cãi vã, khinh thường).\n"
            "  3. `thought` (Độc thoại nội tâm): Tự nhiên, đúng tâm lý nhân vật (*'Khoan đã, chẳng lẽ...'*, *'Thôi xong rồi...'*, *'Sáng sớm ra đã lại gây chuyện rồi...'*).\n"
            "- **Chuẩn hóa thuật ngữ & tên riêng Hán-Việt 100%:** Giữ nhất quán tên nhân vật, cảnh giới (*Luyện Khí*, *Trúc Cơ*, *Kim Đan*, *Nguyên Anh*, *Hóa Thần*), chiêu thức, *Hệ Thống*, *Ký Chủ* xuyên suốt các câu; KHÔNG để sót Pinyin, KHÔNG dịch từng chữ kiểu máy dịch.\n"
            "- **Giữ sự chuẩn chỉ của từ ngữ:** Cảnh nghiêm túc/chiến đấu phải dứt khoát, khí thế; cảnh hài/nhí nhảnh mới thêm biểu cảm duyên dáng, KHÔNG nhồi nhét slang TikTok lạc quẻ.\n"
            "- Với mỗi câu, trả thêm trường `\"role\": \"narrator\" | \"dialogue\" | \"thought\"` trong JSON.\n"
        )

    return (
        "Bạn là **Đạo diễn lồng tiếng & Biên dịch viên Việt Nam chuyên nghiệp** (quy trình Faithfulness → Expressiveness).\n"
        f"Phong cách yêu cầu: {guide}\n"
        f"{manhua_extra}\n"
        "QUY TẮC BẮT BUỘC ĐỂ NGHE TỰ NHIÊN NHƯ NGƯỜI VIỆT THẬT & KHÔNG BỊ ĐỌC DỒN:\n"
        "1. **Dịch thoát ý, tuyệt đối KHÔNG dịch word-by-word kiểu máy dịch:**\n"
        "   - Chuyển thành ngữ/tục ngữ sang cách nói Việt tự nhiên (VD: *吃软不吃硬* → *'chỉ ưa nhẹ nhàng chứ không chịu ép'*, KHÔNG dịch *'ăn đồ mềm'*).\n"
        "   - Tên riêng tiếng Trung chuyển sang âm Hán-Việt chuẩn (VD: *Lâm Kiến Bân*, *Lâm Tư Kiều*), KHÔNG để nguyên bính âm kiểu *Lin Jianbin*.\n"
        "2. **Bám sát đúng ngữ cảnh cảnh quay & vai nhân vật (`speaker` / `gender`):**\n"
        "   - Dùng đúng đại từ xưng hô theo quan hệ (ngoại/con, mẹ/con, anh/em, mày/tao khi cãi nhau, ông/bà, mình/bạn...).\n"
        "   - Nếu là **kể chuyện/phim truyện nghiêm túc**, dùng giọng kể mượt mà, giàu cảm xúc — KHÔNG gượng ép chèn từ lóng TikTok (*'luôn á'*, *'nè'*) vào câu căng thẳng/bi kịch.\n"
        "   - Nếu là **review / hài hước**, thêm tự nhiên tiểu từ (*'nha'*, *'nhé'*, *'nè'*, *'ủa'*, *'trời ơi'*) và tiếng cười/thở dài (*'ha ha,'*, *'hì hì,'*, *'Haizz...'*) đúng chỗ.\n"
        "3. **Ngắt nhịp thở tự nhiên cho TTS:** Đặt dấu phẩy (`,`), dấu chấm (`.`), dấu hỏi (`?`), dấu chấm than (`!`), hoặc dấu ba chấm (`...`) hợp lý để giọng đọc có ngừng nghỉ tự nhiên.\n"
        "4. **TUYỆT ĐỐI NGẮN GỌN KHỚP THỜI LƯỢNG (`max_vietnamese_syllables`):** Không vượt quá số âm tiết cho phép để giọng đọc thoải mái, không bị tua nhanh và không bị chồng lên câu tiếp theo.\n"
        "5. Trả về DUY NHẤT một JSON array hợp lệ dạng:\n"
        '[{"id": "seg_001", "vi_text": "...", "emotion": "neutral|excited|question|sad|humorous|sigh"}]\n'
        "Không thêm markdown giải thích ngoài JSON.\n\n"
        f"Dữ liệu đầu vào:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


HARDSUB_DETECTION_PROMPT = """Quan sát các khung hình video đính kèm và xác định vùng chứa phụ đề cứng (hardsub chữ Trung/Anh dính trên video).
Trả về DUY NHẤT JSON hợp lệ theo schema sau với tọa độ chuẩn hóa [0.0 .. 1.0]:
{
  "boxes": [
    {"x": 0.05, "y": 0.78, "width": 0.90, "height": 0.14}
  ]
}
Nếu không thấy chữ hardsub rõ ràng, trả về {"boxes": []}."""
