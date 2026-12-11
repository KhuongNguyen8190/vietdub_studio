# VietDub Studio — Local AI Video Editor (CapCut-Style)

Ứng dụng Desktop chạy local trên **Windows 11** giúp nhập video ngắn `.mp4` (Douyin/TikTok Trung Quốc hoặc video tiếng Anh), tách nhạc nền giữ lại BGM, tự động dịch thuật bản địa hóa và lồng tiếng **Tiếng Việt tự nhiên**, làm mờ/che hardsub cũ, chèn phụ đề kiểu CapCut và cho phép chỉnh sửa trên **Multi-track Timeline** kết hợp điều khiển toàn quyền bằng **Gemini 4 Hydrogen (`gemini-4-hydrogen`)**.

## 1. Yêu cầu hệ thống
- **Windows 11 (64-bit)**
- **FFmpeg & FFprobe** đã có trên `PATH`
- **uv** (hoặc Python 3.12 x64)

## 2. Cài đặt nhanh
```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

Cấu hình API Key trong `.env` (tự động tạo từ `.env.example` khi chạy):
```env
GEMINI_API_KEY=<API_KEY_CUA_BAN>
GEMINI_MODEL=gemini-4-hydrogen
```

## 3. Khởi chạy ứng dụng
- **Cách 1 (Khuyên dùng - không hiện cửa sổ CMD đen):** Nháy đúp **`VietDubStudio.exe`** ngay tại thư mục gốc dự án (có thể tạo shortcut ra Desktop).
- **Cách 2 (Xem log console khi debug):** Chạy **`run_windows.bat`** hoặc trong PowerShell:
```powershell
.\run_windows.bat
```
*(Nếu cần build lại `VietDubStudio.exe`, chạy `.\build_exe.bat`.)*

## 4. Thành phần mở rộng (Tùy chọn)
- **libmpv Video Preview mượt hơn:** Đặt `libmpv-2.dll` vào thư mục `bin/`. Nếu chưa có, app tự động chạy bằng `QMediaPlayer` không gây lỗi.
- **VieNeu-TTS (48kHz local & clone giọng) / audio-separator / demucs:** Xem thêm `requirements-optional.txt` và `third_party/VieNeu-TTS/`.
- **Video-Subtitle-Remover (AI xóa chữ cứng GPU):** Tích hợp qua `core/vsr_hook.py` khi có GPU NVIDIA CUDA.

## 5. Kiểm thử tự động
```powershell
$env:QT_QPA_PLATFORM="offscreen"
.venv\Scripts\pytest.exe tests/ -v
```
