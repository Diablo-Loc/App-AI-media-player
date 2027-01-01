import os
import urllib.request
import ssl

def ensure_ytdlp_exists(exe_path, status_signal=None, log_signal=None, progress_signal=None, cancel_cb=None):
    if cancel_cb and cancel_cb():
        return False
    if os.path.exists(exe_path):
        # Kiểm tra thêm: nếu file quá nhỏ (ví dụ < 1MB) thì coi như lỗi, tải lại
        if os.path.getsize(exe_path) > 1024 * 1024:
            return True

    tmp_path = exe_path + ".tmp" # Tải vào file tạm
    try:
        parent_dir = os.path.dirname(os.path.abspath(tmp_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        if status_signal: status_signal.emit("🚀 Đang khởi tạo tải yt-dlp...")
        if log_signal: log_signal.emit("🌐 [HỆ THỐNG] Đang kết nối GitHub...")

        url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
        context = ssl.create_default_context()
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})

        open_options = {'context': context}
        if cancel_cb is not None:
            open_options['timeout'] = 10
        with urllib.request.urlopen(req, **open_options) as response:
            try:
                total_size = int(response.getheader('Content-Length') or 0)
            except (TypeError, ValueError):
                total_size = 0
            downloaded = 0
            block_size = 8192
            first_two = b""

            if log_signal: log_signal.emit(f"📦 Dung lượng: {total_size / (1024*1024):.2f} MB")

            with open(tmp_path, 'wb') as out_file:
                while True:
                    if cancel_cb and cancel_cb():
                        raise InterruptedError('yt-dlp download cancelled')
                    buffer = response.read(block_size)
                    if not buffer: break
                    if len(first_two) < 2:
                        first_two += buffer[: 2 - len(first_two)]
                    downloaded += len(buffer)
                    out_file.write(buffer)
                    
                    if progress_signal and total_size > 0:
                        progress_signal.emit(downloaded, total_size)
                    
                    if status_signal and total_size > 0:
                        percent = int(downloaded * 100 / total_size)
                        status_signal.emit(f"📥 Đang tải bộ máy: {percent}%")

        # TẢI XONG MỚI ĐỔI TÊN: Đảm bảo file không bị lỗi nửa chừng
        if cancel_cb and cancel_cb():
            raise InterruptedError('yt-dlp download cancelled')
        if downloaded < 1024 * 1024 or first_two != b"MZ":
            raise RuntimeError(f"Tệp yt-dlp.exe tải về không hợp lệ ({downloaded} bytes).")
        if total_size > 0 and downloaded != total_size:
            raise RuntimeError(f"Tải yt-dlp.exe chưa hoàn tất ({downloaded}/{total_size} bytes).")
        os.replace(tmp_path, exe_path)

        if log_signal: log_signal.emit("✅ Tải hoàn tất!")
        return True
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        if log_signal: log_signal.emit(f"❌ Lỗi tải: {e}")
        return False
