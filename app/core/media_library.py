import json
import logging
import os
import sys
import time
import threading
import subprocess
from pathlib import Path
from dataclasses import dataclass, asdict, replace
from typing import Optional, List, Dict, Tuple

# Giả sử class SubtitleManager của bạn nằm ở đây
from core.subtitle_manager import SubtitleManager

logger = logging.getLogger(__name__)

SUPPORTED_EXTS = {
    ".mp3", ".mp4", ".mkv", ".wav", ".mov", ".avi",
    ".flac", ".m4a", ".opus", ".ogg", ".aac", ".webm",
}

# ============================================================
# 1. HÀM HỖ TRỢ LẤY METADATA (FFPROBE)
# ============================================================
def get_raw_metadata(file_path: str) -> Tuple[str, str, float]:
    """
    Trả về (title, artist, duration) dùng ffprobe.
    Nếu không có, trả về (filename, 'Unknown Artist', 0)
    """
    default_title = Path(file_path).stem
    default_artist = "Unknown Artist"
    
    try:
        cmd = [
            'ffprobe', '-v', 'quiet', '-print_format', 'json',
            '-show_format', file_path
        ]
        # 🔥 FIX: Ẩn cửa sổ Console trên Windows
        startupinfo = None
        if sys.platform == "win32":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            
        # Timeout 3s để tránh treo app nếu file lỗi
        result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3, startupinfo=startupinfo)
        data = json.loads(result.stdout)
        
        # 1. Lấy Tags
        tags = data.get('format', {}).get('tags', {})
        
        # Title
        title = tags.get('title') or tags.get('TITLE')
        if not title:
            title = default_title
            
        # Artist
        artist = tags.get('artist') or tags.get('ARTIST')
        if not artist and " - " in title: # Thử tách tên nếu có dạng "Title - Artist"
             parts = title.split(" - ")
             if len(parts) >= 2:
                 title = parts[0].strip()
                 artist = parts[1].strip()
        
        if not artist:
            artist = default_artist

        # Duration
        raw_dur = data.get('format', {}).get('duration', '0')
        try:
            duration = float(raw_dur)
        except (ValueError, TypeError):
            duration = 0.0  # Fallback nếu gặp "N/A"

        return title, artist, duration

    except Exception as e:
        logger.error(f"⚠️ Lỗi đọc meta {Path(file_path).name}: {e}")
        return default_title, default_artist, 0.0


# ============================================================
# 2. DATA MODEL (Thêm artist)
# ============================================================
@dataclass
class MediaMetadata:
    id: str
    path: str
    title: str
    artist: str = "Unknown Artist"
    thumbnail: Optional[str] = None
    duration: float = 0
    mtime: Optional[float] = None


# ============================================================
# 3. MEDIA LIBRARY (Nâng cấp Logic Scan)
# ============================================================
class MediaLibrary:
    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        subtitle_mgr: Optional[SubtitleManager] = None,
    ):
        if db_path is None:
            from paths import storage_dir
            self.db_path = storage_dir() / "library_cache.json"
        else:
            self.db_path = Path(db_path)
        self.items: Dict[str, MediaMetadata] = {}
        if subtitle_mgr is not None:
            self.subtitle_mgr = subtitle_mgr
        else:
            from paths import storage_dir
            self.subtitle_mgr = SubtitleManager(storage_root=str(storage_dir()))
        self.lock = threading.RLock()
        self._save_lock = threading.Lock()
        self.load()
        logger.info("✅ MediaLibrary initialized")

    def scan_folder(self, folder_path: str) -> List[MediaMetadata]:
        folder = Path(folder_path)
        if not folder.exists():
            return []

        new_items_in_scan: List[MediaMetadata] = []

        logger.info(f"📂 Đang quét: {folder_path}")

        count_cache = 0
        count_scan = 0
        
        def _walk_files(root_dir: str):
            stack = [root_dir]
            while stack:
                if getattr(self, '_cancel_scan', lambda: False)():
                    return
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        entries = list(it)
                except OSError:
                    continue
                for entry in entries:
                    if getattr(self, '_cancel_scan', lambda: False)():
                        return
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            yield entry
                    except OSError:
                        continue

        for entry in _walk_files(str(folder)):
            if getattr(self, '_cancel_scan', lambda: False)():
                break
            file = Path(entry.path)
            ext = file.suffix.lower()
            if ext in {'.part', '.ytdl', '.tmp', '.temp'} or ext not in SUPPORTED_EXTS:
                continue

            try:
                media_id = self.subtitle_mgr.get_reliable_id(file)
                if not media_id:
                    continue
                abs_path = str(file.resolve())
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue

            # --- LOGIC QUAN TRỌNG ---
            with self.lock:
                existing = self.items.get(media_id)
            if existing is not None:
                # A. File ĐÃ CÓ trong DB — chỉ update đường dẫn và mtime, KHÔNG ffprobe lại
                count_cache += 1
                with self.lock:
                    existing.path = abs_path
                    existing.mtime = stat.st_mtime
                    need_dur = existing.duration == 0
                if need_dur:
                    _t, _a, d = get_raw_metadata(abs_path)
                    with self.lock:
                        existing.duration = d
                meta = existing
            else:
                # B. File MỚI HOÀN TOÀN — chạy FFprobe ngoài lock
                count_scan += 1
                logger.debug(f"🔍 Phân tích file mới: {file.name}")
                raw_title, raw_artist, raw_duration = get_raw_metadata(abs_path)

                meta = MediaMetadata(
                    id=media_id,
                    path=abs_path,
                    title=raw_title,
                    artist=raw_artist,
                    duration=raw_duration,
                    mtime=stat.st_mtime,
                    thumbnail=None
                )
                with self.lock:
                    self.items[media_id] = meta

            new_items_in_scan.append(meta)

        self.save()
        print(f"-"*30)
        print(f"📊 KẾT QUẢ QUÉT: {folder_path}")
        print(f"✅ Lấy từ Cache: {count_cache} file (Siêu tốc)")
        print(f"🐌 Quét mới:     {count_scan} file (Chậm)")
        print(f"-"*30)
        return new_items_in_scan

    def update_thumbnail_in_db(self, media_id, thumb_path):
        """Worker gọi hàm này khi tạo xong ảnh để lưu vào JSON"""
        with self.lock:
            if media_id not in self.items:
                return
            self.items[media_id].thumbnail = thumb_path
        self.save()
        logger.info(f"💾 Đã lưu path thumbnail cho {media_id}")

    def cleanup(self):
        """
        Xóa các mục trong DB mà file thực tế không còn tồn tại.
        Nên gọi hàm này khi khởi động App hoặc định kỳ.
        """
        removed_count = 0
        with self.lock:
            snapshot = [(mid, meta.path) for mid, meta in self.items.items()]

        ids_to_remove = [mid for mid, path in snapshot if not Path(path).exists()]
        if ids_to_remove:
            with self.lock:
                for mid in ids_to_remove:
                    if self.items.pop(mid, None) is not None:
                        removed_count += 1
        if removed_count > 0:
            logger.info(f"🧹 Đã dọn dẹp {removed_count} file rác khỏi thư viện.")
            self.save()

    def stage_thumbnail_in_db(self, media_id, thumb_path):
        """RAM update for the owned batch worker; the synchronous API stays intact."""
        with self.lock:
            item = self.items.get(media_id)
            if item is None or item.thumbnail == thumb_path:
                return False
            item.thumbnail = thumb_path
            return True

    def save(self, *, sync: bool = True):
        """
        Lưu file JSON với cơ chế chống lỗi WinError 5 (Access Denied)
        """
        # 1. Dùng Lock để đảm bảo chỉ 1 luồng được ghi file tại 1 thời điểm
        with self._save_lock:
            self._last_save_succeeded = False
            temp_path: Optional[Path] = None
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                
                # Convert data sang dict
                with self.lock:
                    snapshot = [(mid, replace(meta)) for mid, meta in self.items.items()]
                data = {mid: asdict(meta) for mid, meta in snapshot}
                
                temp_path = self.db_path.parent / f".{self.db_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"

                # Ghi vào file tạm trước kèm flush (+ fsync khi yêu cầu bền vững)
                with open(temp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    if sync:
                        try:
                            os.fsync(f.fileno())
                        except OSError:
                            pass

                # 2. Cơ chế Retry (Thử lại) khi replace file
                max_retries = 5
                for i in range(max_retries):
                    try:
                        temp_path.replace(self.db_path)
                        temp_path = None
                        break
                    except PermissionError:
                        if i < max_retries - 1:
                            time.sleep(0.1)
                        else:
                            logger.error(f"❌ Không thể ghi đè file DB sau {max_retries} lần thử.")
                            raise
                self._last_save_succeeded = True
                            
            except Exception as e:
                logger.error(f"❌ Save library failed: {e}")
            finally:
                if temp_path is not None:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass

    def load(self):
        if not self.db_path.exists(): return
        try:
            with open(self.db_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            valid_fields = {"id", "path", "title", "artist", "thumbnail", "duration", "mtime"}
            loaded: Dict[str, MediaMetadata] = {}
            for mid, info in data.items():
                if not isinstance(info, dict):
                    continue
                cleaned = {k: v for k, v in info.items() if k in valid_fields}
                cleaned.setdefault("id", str(mid))
                if not cleaned.get("path"):
                    continue
                cleaned["title"] = str(cleaned.get("title") or Path(str(cleaned["path"])).stem)
                cleaned["artist"] = str(cleaned.get("artist") or "Unknown Artist")
                try:
                    cleaned["duration"] = float(cleaned.get("duration") or 0.0)
                except (TypeError, ValueError):
                    cleaned["duration"] = 0.0
                loaded[str(mid)] = MediaMetadata(**cleaned)
            with self.lock:
                self.items = loaded
        except Exception as e:
            logger.error(f"❌ Load library failed: {e}")
