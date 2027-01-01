import json
import os
from pathlib import Path
import subprocess


def _resolve_media_tool(name: str) -> str:
    try:
        from core.audio_effects import find_tool
        found = find_tool(name)
        if found:
            return str(found)
    except Exception:
        pass
    return name


def _probe_audio_delay_ms(input_p: Path, startupinfo=None, creationflags: int = 0) -> int:
    """Measure leading audio stream delay relative to container start_time (ms), clamped safely to [0, 30000]."""
    ffprobe = _resolve_media_tool("ffprobe")
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        "-select_streams", "a:0",
        str(input_p.absolute()),
    ]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            startupinfo=startupinfo,
            creationflags=creationflags,
        )
        if res.returncode != 0 or not res.stdout:
            return 0
        data = json.loads(res.stdout)
        fmt_st = float((data.get("format") or {}).get("start_time") or 0.0)
        streams = data.get("streams") or []
        if not streams:
            return 0
        aud_st = float(streams[0].get("start_time") or fmt_st)
        delta_s = aud_st - fmt_st
        if 0.015 < delta_s <= 30.0:
            return int(round(delta_s * 1000.0))
    except Exception:
        pass
    return 0


def extract_audio(input_path: str, output_path: str):
    """
    Trích audio chuẩn hóa cho Whisper: Mono, 16kHz, WAV.
    Giữ nguyên độ trễ đầu luồng audio (container start_time delta) và bù khoảng đứt PTS để mốc phụ đề không bị lệch.
    """
    input_p = Path(input_path)
    output_p = Path(output_path)

    if not input_p.exists():
        raise FileNotFoundError(f"Không tìm thấy file đầu vào: {input_p}")

    # Đảm bảo thư mục lưu trữ tồn tại
    output_p.parent.mkdir(parents=True, exist_ok=True)

    startupinfo = None
    creationflags = 0
    if os.name == 'nt':  # Nếu là Windows
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE  # Ẩn cửa sổ
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    delay_ms = _probe_audio_delay_ms(input_p, startupinfo=startupinfo, creationflags=creationflags)
    af_parts = ["aresample=async=1"]
    if delay_ms > 0:
        af_parts.append(f"adelay={delay_ms}:all=1")

    # Lệnh FFmpeg tối ưu
    cmd = [
        _resolve_media_tool("ffmpeg"),
        "-y",                   # Ghi đè file cũ
        "-i", str(input_p.absolute()), # Dùng đường dẫn tuyệt đối cho chắc chắn
        "-vn",                  # Loại bỏ video
        "-af", ",".join(af_parts),
        "-acodec", "pcm_s16le", # Codec wav chuẩn
        "-ac", "1",             # Chuyển về Mono
        "-ar", "16000",         # Tần số lấy mẫu 16kHz
        "-loglevel", "error",   # Chỉ hiện lỗi, ẩn log rác
        str(output_p.absolute())
    ]

    try:
        print(f"🎵 Đang trích xuất âm thanh: {input_p.name}...")
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            startupinfo=startupinfo,
            creationflags=creationflags,
        )
        return True
    except subprocess.CalledProcessError as e:
        error_msg = (e.stderr or b"").decode("utf-8", errors="replace")
        print(f"❌ Lỗi FFmpeg: {error_msg}")
        return False

    except Exception as e:
        # Lỗi lạ khác
        print(f"❌ Lỗi không xác định khi tách âm thanh: {e}")
        return False