import ctypes
import multiprocessing
import os
import io
from pathlib import Path
import sys
import logging
import shutil
import time

if os.name == "nt":
    os.environ["PYTHONIOENCODING"] = "utf-8"

# Prevent OpenBLAS/MKL/NumExpr from reserving ~620 MB of unused multi-core GEMM thread buffers at `import numpy`
# (zero effect on BoTube 64-bit audio DSP or Whisper/Torch AI subprocesses, huge RAM commit win on 4-8GB PCs!).
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# =====================================================================
# 🌟 CẤU HÌNH ĐƯỜNG DẪN BẤT BIẾN (TỰ CO GIÃN THEO MÔI TRƯỜNG)
# =====================================================================
if getattr(sys, 'frozen', False):
    # Khi đã đóng gói thành file EXE, app_resources nằm ngay cạnh file EXE
    APP_ROOT = os.path.dirname(sys.executable)
else:
    # Khi chạy code thô .py trong môi trường phát triển (VS Code)
    current_file_path = os.path.abspath(__file__)
    current_dir = os.path.dirname(current_file_path)
    
    # BẪY TỰ ĐỘNG: Nếu file chạy nằm trong thư mục app/ thì lùi 2 cấp, nếu ở gốc thì lùi 1 cấp
    if os.path.basename(current_dir) == "app":
        APP_ROOT = os.path.dirname(current_dir)
    else:
        APP_ROOT = current_dir

# =====================================================================
# 🗃️ 1. ĐỒNG BỘ MÔI TRƯỜNG AI DI ĐỘNG (PYTHONPATH)
# =====================================================================
PORTABLE_LIBS_DIR = os.path.join(APP_ROOT, "app_resources", "libs")

if os.path.exists(PORTABLE_LIBS_DIR):
    if PORTABLE_LIBS_DIR not in sys.path:
        sys.path.insert(0, PORTABLE_LIBS_DIR)
    
    # CHỐT CHẶN CHO .EXE: Ép đường dẫn này để Process con tự động thừa kế
    os.environ["PYTHONPATH"] = PORTABLE_LIBS_DIR + os.pathsep + os.environ.get("PYTHONPATH", "")
    print(f"✅ [Hệ thống] Đã khóa mục tiêu môi trường AI di động: {PORTABLE_LIBS_DIR}")
else:
    print(f"⚠️ [Hệ thống] Chưa phát hiện thư mục libs di động tại: {PORTABLE_LIBS_DIR}")

# =====================================================================
# 🛠️ 2. ÉP GHIM THƯ MỤC BIN (FFMPEG) VÀO PATH HỆ THỐNG (SỬA LỖI WINERROR 2)
# =====================================================================
# Định vị thư mục bin chứa 3 file exe (ffmpeg, ffprobe, ffplay)
BIN_DIR = os.path.join(APP_ROOT, "bin")

if os.path.exists(BIN_DIR):
    # CƯỠNG ÉP nạp thư mục bin vào đầu biến PATH. 
    # Mẹo này giúp bất kỳ đoạn code nào gọi 'ffmpeg' đều chạy trực tiếp được luôn!
    os.environ["PATH"] = BIN_DIR + os.pathsep + os.environ.get("PATH", "")
    print(f"✅ [Hệ thống] Đã đồng bộ bộ công cụ xử lý âm thanh tự động: {BIN_DIR}")
else:
    # Thử quét thêm trường hợp nằm trong app_resources/bin phòng hờ
    ALT_BIN_DIR = os.path.join(APP_ROOT, "app_resources", "bin")
    if os.path.exists(ALT_BIN_DIR):
        os.environ["PATH"] = ALT_BIN_DIR + os.pathsep + os.environ.get("PATH", "")
        print(f"✅ [Hệ thống] Đã đồng bộ bộ công cụ xử lý âm thanh (Dự phòng): {ALT_BIN_DIR}")
    else:
        print(f"⚠️ [Hệ thống] Không tìm thấy thư mục bin chứa FFmpeg tại: {BIN_DIR}")

# =====================================================================
# 3. FIX PyInstaller issue & Exception Handling
# =====================================================================
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

# Intercept PyInstaller spawned multiprocessing workers (e.g. YouTube AI worker)
# BEFORE importing PySide6/MainWindow (~150 MB RAM & ~1.5s spawn savings per AI job).
if __name__ == "__main__":
    multiprocessing.freeze_support()

def global_exception_handler(exctype, value, traceback):
    logging.error("Unhandled Exception:", exc_info=(exctype, value, traceback))
    try:
        from PySide6.QtWidgets import QApplication as _QApp, QMessageBox as _QMsg
        if _QApp.instance():
            _QMsg.critical(None, "Lỗi Hệ Thống", f"Đã xảy ra lỗi:\n{value}")
    except Exception:
        pass
    sys.__excepthook__(exctype, value, traceback)
    sys.exit(1)

sys.excepthook = global_exception_handler

# 4. Lightweight Qt + path imports first so second-instance handoff exits in ~120ms without loading MainWindow
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox
from pipeline.utils import TempFileManager
from paths import storage_dir, get_icon_path, asset_dir, project_root

def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s"
    )

def check_system_dependencies():
    """ Kiểm tra an toàn hệ thống dựa trên PATH đã được ghim động """
    ffmpeg_ok = shutil.which("ffmpeg") is not None
    ffprobe_ok = shutil.which("ffprobe") is not None
    return ffmpeg_ok and ffprobe_ok

# --- Main Entry ---
def main():
    setup_logging()

    # 🔥 Thiết lập AppUserModelID TRƯỚC QApplication (chuẩn Microsoft MSDN)
    # để Taskbar, SMTC và Windows Volume Mixer luôn nhận đúng danh tính BoTube
    if sys.platform == 'win32':
        try:
            app_id = 'BoTube.MediaPlayer.1'
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception as e:
            print(f"⚠️ Không thể set AppUserModelID: {e}")

    # ✅ 1. Tạo QApplication TẠI ĐÂY (chỉ 1 lần duy nhất)
    app = QApplication(sys.argv)
    app.setApplicationName("BoTube")
    app.setOrganizationName("BoTube Studio")

    # 🔒 Chống mở trùng 2 cửa sổ BoTube + chuyển tiếp file "Open with BoTube"
    from core.single_instance import SingleInstanceBridge, extract_cli_media_paths
    cli_media_paths = extract_cli_media_paths(sys.argv)
    instance_bridge = SingleInstanceBridge(parent=app)
    if instance_bridge.try_handoff(cli_media_paths):
        sys.exit(0)
    if not instance_bridge.start_listening():
        # Another BoTube instance is mid-startup; wait briefly and hand off instead of spawning a duplicate
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if instance_bridge.try_handoff(cli_media_paths, timeout_ms=1000):
                break
            time.sleep(0.15)
        sys.exit(0)
    app.aboutToQuit.connect(instance_bridge.close)

    # Chỉ dọn temp_cache sau khi xác nhận đây là instance chính (không xóa file AI của cửa sổ đang chạy!)
    try:
        TempFileManager.initialize()
    except Exception as e:
        print(f"⚠️ Lỗi khởi tạo TempFileManager: {e}")

    # Import các module nặng sau khi qua chốt single-instance handoff
    from core.media_library import MediaLibrary
    from core.subtitle_manager import SubtitleManager
    from control.ai_controller import AIController
    from control.app_controller import AppController
    from ui.main_window import MainWindow
    
    # Set app icon (for taskbar, dialogs, etc)
    icon_path = get_icon_path("app_icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
        print(f"✅ Icon loaded from: {icon_path}")
    else:
        print(f"⚠️ Icon not found at: {icon_path}")

    # 2. Kiểm tra FFmpeg
    if not check_system_dependencies():
        bin_folder = project_root() / "bin"
        asset_folder = asset_dir()
        
        error_msg = (
            "❌ Lỗi: Không tìm thấy FFmpeg hoặc FFprobe!\n\n"
            "Ứng dụng cần FFmpeg để xử lý video và âm thanh.\n\n"
            "Cách khắc phục:\n"
            "1️⃣ Cài đặt FFmpeg vào biến môi trường PATH\n"
            "   (Download từ https://ffmpeg.org/download.html)\n\n"
            "2️⃣ Hoặc copy file 'ffmpeg.exe' và 'ffprobe.exe':\n"
        )
        
        # Hiển thị path khác nhau tùy theo mode
        if getattr(sys, 'frozen', False):
            exe_bin = Path(sys.executable).resolve().parent / "bin"
            error_msg += f"   Cho EXE: vào thư mục {exe_bin}\n   Hoặc: vào thư mục {asset_folder}"
        else:
            error_msg += f"   Cho Dev: vào thư mục {bin_folder}"
            error_msg += f"\n   Hoặc: vào thư mục {asset_folder}"
        
        error_msg += "\n\n3️⃣ Hoặc copy vào cạnh file EXE BoTube.exe"
        
        QMessageBox.critical(
            None, 
            "Thiếu thư viện quan trọng",
            error_msg
        )
        sys.exit(1)  # Thoát ngay lập tức
    
    # ==================================================
    # 🔥 STORAGE
    # ==================================================
    storage_root = storage_dir()
    output_folder = str(storage_root)

    # ==================================================
    # CORE
    # ==================================================
    subtitle_manager = SubtitleManager(storage_root=output_folder)
    media_library = MediaLibrary(
        db_path=str(storage_root / "library_cache.json"),
        subtitle_mgr=subtitle_manager,
    )
    
    # AI Controller nhận output_dir để truyền xuống worker
    ai_controller = AIController(output_dir=output_folder)

    # ==================================================
    # UI
    # ==================================================
    window = MainWindow(
        media_library=media_library,
        job_manager=ai_controller,
        subtitle_manager=subtitle_manager
    )

    # ==================================================
    # APP CONTROLLER
    # ==================================================
    app_controller = AppController(
        window=window,
        media_library=media_library,
        job_manager=ai_controller,
        subtitle_manager=subtitle_manager
    )

    # Gắn ngược controller cho UI
    window.set_app_controller(app_controller)
    instance_bridge.activation_requested.connect(
        lambda paths: window.open_external_paths(paths, bring_to_front=True)
    )

    window.show()
    if cli_media_paths:
        QTimer.singleShot(
            150,
            lambda paths=list(cli_media_paths): window.open_external_paths(paths, bring_to_front=False),
        )

    # ✅ 2. Chạy Event Loop
    sys.exit(app.exec())

if __name__ == "__main__":
    main()