import os
from paths import storage_dir
from core.atomic_json import read_json_utf8, write_json_atomic

# Đổi sang app_config.json theo ý bác
CONFIG_FILE = str(storage_dir() / "app_config.json")

class ConfigManager:
    @staticmethod
    def get_config():
        """Đọc toàn bộ cấu hình hiện có (UTF-8 an toàn)"""
        data = read_json_utf8(CONFIG_FILE, default={})
        return data if isinstance(data, dict) else {}

    @staticmethod
    def save_config(new_data):
        """
        CƠ CHẾ CHỐNG GHI ĐÈ & CHỐNG HỎNG FILE (ATOMIC UTF-8):
        Đọc dữ liệu cũ -> Trộn dữ liệu mới -> Ghi nguyên tử
        """
        try:
            current_data = ConfigManager.get_config()
            current_data.update(new_data)
            write_json_atomic(CONFIG_FILE, current_data, indent=4, ensure_ascii=False)
        except Exception as e:
            print(f"❌ Lỗi lưu config: {e}")

    # --- Các hàm tiện ích (Sử dụng cơ chế trộn) ---
    @staticmethod
    def save_last_folder(path):
        ConfigManager.save_config({'last_folder': path})

    @staticmethod
    def get_last_folder():
        data = ConfigManager.get_config()
        return data.get('last_folder', "")