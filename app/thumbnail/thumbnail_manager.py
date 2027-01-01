import os
import subprocess
import sys
import threading
from pathlib import Path
from paths import storage_dir

# Cấu hình đường dẫn Cache
CACHE_DIR = storage_dir() / "thumbnails"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
_STDLIB_SUBPROCESS_RUN = subprocess.run

class ThumbnailManager:
    @staticmethod
    def _run_ffmpeg(cmd, startupinfo, *, timeout: float, processes=None) -> bool:
        if processes is None or subprocess.run is not _STDLIB_SUBPROCESS_RUN:
            res = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                timeout=timeout,
            )
            return getattr(res, 'returncode', 0) == 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
        )
        processes.track(proc)
        try:
            proc.wait(timeout=timeout)
            return proc.returncode == 0
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
            return False
        finally:
            processes.release(proc)

    @staticmethod
    def get_thumbnail(media_item, *, processes=None):
        """
        Quy trình tạo Thumbnail chuẩn High-End:
        1. Tìm Cache -> Có thì trả về ngay.
        2. Thử trích xuất Embedded Cover Art (Ưu tiên số 1).
        3. Nếu không có -> Chụp Frame tại giây 15 (Tránh intro đen).
        4. Nếu video quá ngắn -> Chụp Frame tại giây 1.
        """
        
        # 1. Kiểm tra đầu vào
        video_path = getattr(media_item, 'path', None)
        video_id = str(media_item.id)
        
        if not video_path or not os.path.exists(video_path):
            return None

        # Đường dẫn file ảnh đầu ra
        thumb_filename = f"{video_id}.jpg"
        thumb_path = CACHE_DIR / thumb_filename
        str_thumb_path = str(thumb_path)

        # ✅ CACHE HIT: Chỉ chấp nhận ảnh hợp lệ (>1KB), xóa ngay file lỗi <1KB
        if ThumbnailManager._is_valid_image(thumb_path):
            return str_thumb_path
        if thumb_path.exists():
            try:
                thumb_path.unlink(missing_ok=True)
            except OSError:
                pass

        if processes is not None and getattr(processes, 'stopped', False):
            return None

        # 🔥 Cấu hình ẩn Console trên Windows (tránh nháy đen)
        startupinfo = None
        if sys.platform == "win32":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        # Resolve bundled FFmpeg cleanly even when bin/ is not on PATH
        ffmpeg_exe = 'ffmpeg'
        try:
            from core.audio_effects import find_tool
            ffmpeg_exe = str(find_tool('ffmpeg'))
        except Exception:
            pass

        tmp_thumb = CACHE_DIR / f".{video_id}.{os.getpid()}.{threading.get_ident()}.tmp.jpg"
        str_tmp_thumb = str(tmp_thumb)

        # =========================================================
        # 💎 BƯỚC 1: TRÍCH XUẤT COVER ART (EMBEDDED)
        # =========================================================
        try:
            cmd_extract = [
                ffmpeg_exe, '-y',
                '-i', str(video_path),
                '-map', '0:v',
                '-map', '-0:V',
                '-an',
                '-frames:v', '1',
                '-c:v', 'mjpeg',
                '-q:v', '2',
                '-update', '1',
                str_tmp_thumb
            ]

            ok_extract = ThumbnailManager._run_ffmpeg(cmd_extract, startupinfo, timeout=4.0, processes=processes)
            stopped = bool(processes is not None and getattr(processes, 'stopped', False))

            if ok_extract and not stopped and ThumbnailManager._is_valid_image(tmp_thumb):
                os.replace(tmp_thumb, thumb_path)
                return str_thumb_path

            tmp_thumb.unlink(missing_ok=True)
        except Exception:
            try:
                tmp_thumb.unlink(missing_ok=True)
            except OSError:
                pass

        if processes is not None and getattr(processes, 'stopped', False):
            return None

        # File thuần âm thanh không có video stream nên bỏ qua bước chụp frame 00:00:15
        ext = os.path.splitext(str(video_path))[1].lower()
        if ext in ('.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.opus', '.wma', '.alac', '.aiff', '.aif', '.ape', '.wv'):
            return None

        # =========================================================
        # 📸 BƯỚC 2: SMART CAPTURE (CHỤP MÀN HÌNH)
        # =========================================================
        timestamps = ["00:00:15", "00:00:01"]

        for time_offset in timestamps:
            if processes is not None and getattr(processes, 'stopped', False):
                return None
            success = ThumbnailManager._capture_frame(
                video_path, str_tmp_thumb, time_offset, startupinfo, ffmpeg_exe=ffmpeg_exe, processes=processes
            )
            if success:
                try:
                    os.replace(tmp_thumb, thumb_path)
                    return str_thumb_path
                except OSError:
                    try:
                        tmp_thumb.unlink(missing_ok=True)
                    except OSError:
                        pass
            else:
                try:
                    tmp_thumb.unlink(missing_ok=True)
                except OSError:
                    pass

        return None

    @staticmethod
    def _capture_frame(video_path, output_path, time_offset, startupinfo, *, ffmpeg_exe='ffmpeg', processes=None):
        """Hàm chụp ảnh màn hình với chất lượng cao"""
        try:
            cmd = [
                ffmpeg_exe, '-y',
                '-ss', time_offset,
                '-i', str(video_path),
                '-frames:v', '1',
                '-vf', 'scale=800:-1:flags=lanczos',
                '-q:v', '2',
                '-update', '1',
                output_path
            ]
            ok_cap = ThumbnailManager._run_ffmpeg(cmd, startupinfo, timeout=10.0, processes=processes)
            if not ok_cap or (processes is not None and getattr(processes, 'stopped', False)):
                return False
            return ThumbnailManager._is_valid_image(Path(output_path))
        except Exception:
            return False

    @staticmethod
    def _is_valid_image(path: Path):
        """Kiểm tra file có tồn tại và có dữ liệu không"""
        try:
            return path.exists() and path.stat().st_size > 1000
        except OSError:
            return False