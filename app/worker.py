import sys

# 🔥 FIX PyInstaller issue: sys.stdout/stderr can be None in subprocess
# Create a safe wrapper that implements isatty() for transformers library
class SafeStdout:
    def __init__(self, original=None):
        self.original = original or sys.stderr
    
    def write(self, msg):
        try:
            if self.original and hasattr(self.original, 'write'):
                self.original.write(msg)
        except Exception:
            pass
    
    def flush(self):
        try:
            if self.original and hasattr(self.original, 'flush'):
                self.original.flush()
        except Exception:
            pass
    
    def isatty(self):
        """transformers lib calls this - always return False for non-TTY"""
        return False

if sys.stdout is None or not hasattr(sys.stdout, 'isatty'):
    sys.stdout = SafeStdout(sys.stderr)
if sys.stderr is None or not hasattr(sys.stderr, 'isatty'):
    sys.stderr = SafeStdout()

import time
import traceback
import multiprocessing
import os
from PySide6.QtCore import QThread, Signal

# =========================================================================
# HÀM WRAPPER (CHẠY TRONG PROCESS CON)
# =========================================================================
def _ai_process_wrapper(input_path, output_dir, media_id, queue, cancel_event=None):
    """
    Process con: Chỉ load Torch khi thực sự cần Whisper/NLLB -> Chạy -> Trả về -> Tự hủy -> GPU được giải phóng.
    """
    try:
        import os
        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("MKL_NUM_THREADS", "1")
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

        # --- CÁC HÀM CALLBACK ---
        def proxy_progress_cb(percent, message):
            queue.put(("progress", percent, message))

        def proxy_cancel_cb():
            return bool(cancel_event is not None and cancel_event.is_set())

        # --- LAZY IMPORT (KHÔNG import torch sớm để Fast-Path Sidecar/LRCLIB chạy <1s) ---
        from ai.pipeline import run_ai_pipeline

        # --- CHẠY PIPELINE ---
        result = run_ai_pipeline(
            input_path=input_path,
            output_dir=output_dir,
            media_id=media_id,
            progress_cb=proxy_progress_cb,
            cancel_cb=proxy_cancel_cb,
            device_policy="auto",
        )

        # --- GỬI KẾT QUẢ VỀ ---
        queue.put(("finished", result))
        try:
            queue.close()
            queue.join_thread()
        except Exception:
            time.sleep(0.15)

    except Exception as e:
        if cancel_event is not None and cancel_event.is_set():
            return
        # Lấy traceback chi tiết
        error_msg = traceback.format_exc()

        # Ghi vào file log tại storage_dir() (luôn có quyền ghi kể cả khi cài ở Program Files)
        try:
            from paths import storage_dir
            log_path = storage_dir() / "error_log.txt"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"\n--- ERROR AT {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                f.write(error_msg)
                f.write("-" * 30 + "\n")
        except Exception:
            pass

        queue.put(("failed", error_msg))
        try:
            queue.close()
            queue.join_thread()
        except Exception:
            pass

# =========================================================================
# CLASS AIWORKER (MAIN PROCESS)
# =========================================================================
class AIWorker(QThread):
    started = Signal(str)           
    progress = Signal(int, str)     
    data_ready = Signal(str, list)    
    failed = Signal(str, str)       
    
    def __init__(self, media_id: str, input_path: str, output_dir: str, parent=None):
        super().__init__(parent)
        self.media_id = media_id
        self.input_path = input_path
        self.output_dir = output_dir
        self._cancelled = False
        self._process = None
        self._queue = None
        self._cancel_event = None
                    
    def run(self):
        if self._cancelled or self.isInterruptionRequested():
            return
        self.started.emit(self.media_id)
        try:
            ctx = multiprocessing.get_context('spawn') # Bắt buộc cho PyTorch/Windows
            queue = multiprocessing.Queue()
            self._queue = queue
            cancel_event = ctx.Event() if hasattr(ctx, "Event") else None
            self._cancel_event = cancel_event
            if self._cancelled or self.isInterruptionRequested():
                return

            proc_kwargs = {
                "input_path": self.input_path,
                "output_dir": self.output_dir,
                "media_id": self.media_id,
                "queue": queue,
            }
            if cancel_event is not None:
                proc_kwargs["cancel_event"] = cancel_event

            # Khởi tạo Process con
            self._process = ctx.Process(
                target=_ai_process_wrapper,
                kwargs=proc_kwargs,
            )
            self._process.start()
            if self._cancelled or self.isInterruptionRequested():
                if cancel_event is not None:
                    try:
                        cancel_event.set()
                    except Exception:
                        pass
                return

            # Vòng lặp chính: Chạy cho đến khi xong việc hoặc bị dừng
            # Thêm isInterruptionRequested() để hỗ trợ hàm stop()
            while not self.isInterruptionRequested():
                
                # 1. Kiểm tra Cancel thủ công
                if self._cancelled:
                    break 

                # 2. Đọc tin nhắn từ Queue TRƯỚC khi kết luận process chết (tránh race khi child gửi finished rồi thoát ngay)
                try:
                    msg = queue.get(timeout=0.1)
                    msg_type = msg[0]

                    if msg_type == "progress":
                        if not self._cancelled and not self.isInterruptionRequested():
                            self.progress.emit(msg[1], msg[2])

                    elif msg_type == "finished":
                        if not self._cancelled and not self.isInterruptionRequested():
                            result = msg[1]
                            segments = result.get("segments", []) if result else []
                            self.data_ready.emit(self.media_id, segments)
                        break

                    elif msg_type == "failed":
                        if not self._cancelled and not self.isInterruptionRequested():
                            error_trace = msg[1]
                            self.failed.emit(self.media_id, error_trace)
                        break

                except multiprocessing.queues.Empty:
                    if self._cancelled or self.isInterruptionRequested():
                        break
                    if not self._process.is_alive():
                        # Grace drain once more in case the pipe flushed right as child exited
                        try:
                            msg = queue.get(timeout=0.05)
                            msg_type = msg[0]
                            if msg_type == "finished":
                                if not self._cancelled and not self.isInterruptionRequested():
                                    result = msg[1]
                                    self.data_ready.emit(self.media_id, result.get("segments", []) if result else [])
                                break
                            if msg_type == "failed":
                                if not self._cancelled and not self.isInterruptionRequested():
                                    self.failed.emit(self.media_id, msg[1])
                                break
                            if msg_type == "progress":
                                if not self._cancelled and not self.isInterruptionRequested():
                                    self.progress.emit(msg[1], msg[2])
                                continue
                        except multiprocessing.queues.Empty:
                            pass
                        if not self._cancelled and not self.isInterruptionRequested():
                            self.failed.emit(self.media_id, "Lỗi: AI Process bị dừng đột ngột.")
                        break
        finally:
            # Cleanup an toàn dù bị hủy, lỗi hay thoát sớm
            self._cleanup_process()

    # =========================
    # CONTROL
    # =========================
    def cancel(self):
        """Hủy nhẹ nhàng (đặt cờ & báo trực tiếp process con dọn file tạm)"""
        self._cancelled = True
        ev = getattr(self, "_cancel_event", None)
        if ev is not None:
            try:
                ev.set()
            except Exception:
                pass

    def stop(self):
        """
        🛑 QUAN TRỌNG: Dừng Thread an toàn.
        Gọi hàm này trước khi đóng App hoặc chuyển bài để tránh lỗi QThread Destroyed.
        """
        if self.isRunning():
            self.cancel()               # 1. Đặt cờ hủy & báo process con
            self.requestInterruption()  # 2. Yêu cầu Qt ngắt
            self.wait()                 # 3. CHỜ (Block) cho đến khi run() thoát hẳn
            
    def _cleanup_process(self):
        """Dừng process con an toàn và giải phóng queue/refs."""
        process = self._process
        queue = self._queue
        ev = getattr(self, "_cancel_event", None)

        try:
            if ev is not None and self._cancelled:
                try:
                    ev.set()
                except Exception:
                    pass
            if process is not None:
                # Cho process con 1.2s tự thoát qua finally (xóa sạch file WAV tạm) trước khi terminate
                if getattr(process, "is_alive", lambda: False)() and self._cancelled:
                    try:
                        process.join(timeout=1.2)
                    except Exception:
                        pass
                if getattr(process, "is_alive", lambda: False)():
                    # Terminate grandchild subprocesses (e.g. orphaned FFmpeg) before terminating AI process
                    pid = getattr(process, "pid", None)
                    if pid:
                        try:
                            import psutil
                            for child in reversed(psutil.Process(pid).children(recursive=True)):
                                try:
                                    child.terminate()
                                except Exception:
                                    pass
                        except Exception:
                            pass
                    try:
                        process.terminate()
                    except Exception:
                        try:
                            process.kill()
                        except Exception:
                            pass
                try:
                    process.join(timeout=3)
                except Exception:
                    pass
        finally:
            if queue is not None:
                try:
                    queue.close()
                except Exception:
                    pass
                try:
                    queue.join_thread()
                except Exception:
                    pass

            self._process = None
            self._queue = None
            self._cancel_event = None