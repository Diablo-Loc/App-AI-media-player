import os
from pathlib import Path
from PySide6.QtCore import QThread, Signal
from control.worker_lifecycle import OwnedProcesses
from thumbnail.thumbnail_manager import CACHE_DIR, ThumbnailManager
from thumbnail.cache_batch import ThumbnailCacheBatch

class ThumbnailWorker(QThread):
    # Signal trả về: (ID_video, Đường_dẫn_ảnh)
    thumbnail_ready = Signal(str, str) 

    def __init__(self, media_library):
        super().__init__()
        self.library = media_library # 🔥 Cần giữ tham chiếu tới Library để gọi hàm Save
        lib_lock = getattr(media_library, 'lock', None)
        if lib_lock is not None:
            with lib_lock:
                self.queue = list(media_library.items.values())
        else:
            self.queue = list(media_library.items.values())
        self.is_running = True
        self._processes = OwnedProcesses()

    def run(self):
        batch = ThumbnailCacheBatch(self.library)
        try:
            self._scan(batch)
        finally:
            self._processes.stop()
            self._processes.wait()
            batch.flush(sync=True)

    def _scan(self, batch):
        for item in self.queue:
            if not self.is_running or self.isInterruptionRequested():
                break

            # 1. TỐI ƯU: Nếu trong Metadata đã có đường dẫn & file hợp lệ (>1KB) -> bỏ qua ngay
            if item.thumbnail and ThumbnailManager._is_valid_image(Path(item.thumbnail)):
                continue

            # 2. Kiểm tra cache trước để bỏ qua msleep(20) khi hit cache trên đĩa
            expected_cache = CACHE_DIR / f"{item.id}.jpg"
            was_cached = ThumbnailManager._is_valid_image(expected_cache)
            try:
                thumb_path = ThumbnailManager.get_thumbnail(item, processes=self._processes)
            except TypeError:
                thumb_path = ThumbnailManager.get_thumbnail(item)

            if thumb_path:
                batch.stage(item.id, thumb_path)
                self.thumbnail_ready.emit(item.id, thumb_path)

            if not was_cached and self.is_running:
                self.msleep(20)

    def stop(self):
        self.is_running = False
        self.requestInterruption()
        self._processes.stop()
        try:
            self.wait(1500)
        except Exception:
            pass
        self.queue = []

    def cancel(self):
        self.is_running = False
        self.requestInterruption()
        self._processes.stop()
