import os
import time
import html
import json
import random

psutil = None  # Lazy-loaded on shutdown; kept as module attribute for isolated test mocks
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
                             QComboBox, QFrame, QPushButton, QGridLayout, 
                             QFileDialog, QStackedWidget, QMessageBox, QSizePolicy,QApplication,QLineEdit,QLabel)
from PySide6.QtCore import Qt, QTimer, QEvent, QPoint, QRect, QUrl, QObject, QFileSystemWatcher, QPropertyAnimation, QEasingCurve, QParallelAnimationGroup
from PySide6.QtMultimedia import QMediaDevices, QMediaPlayer, QAudioOutput
from PySide6.QtGui import QShortcut, QKeySequence, QIcon, QCursor
from PySide6.QtMultimediaWidgets import QVideoWidget
# Import UI components
from paths import storage_dir, get_icon_path
from ui.playback_bar import PlaybackBar
from ui.icons import button_icon, icon
from ui.design_system import apply_shell, ICON_BUTTON_STYLE
from ui.overlay_input_guard import OverlayInputGuard
from control.audio_effects import install_audio_effects
from control.volume_settings import install_volume_settings
from ui.media_card import MediaCard
from ui.subs_ui.subtitle_layer import SubtitleLayer
from ui.subtitle_effects import install_subtitle_effects, normalize_options
from ui.subtitle_studio import STUDIO_PROFILES
from ui.subs_ui.sub_panel import SettingsPanel
from subtitle.mode import SubtitleMode 
from ui.vol_panel import VolumePopup
from pipeline.utils import TempFileManager 
import shutil
# Import database components
from config import ConfigManager
from core.user_collections import (
    UserCollectionsStore,
    compute_play_count_threshold_sec,
    format_duration_mmss,
)
from ui.collection_menus import show_add_to_playlist_menu, show_media_context_menu

#Import pages for app
from ui.pages.mode_manager import HomePage, LibraryPage
from ui.library_grid_view import library_grid
from ui.pages.content_manager import ContentController
from ui.pages.for_you import ForYouPage
from ui.pages.playlists_page import PlaylistsPage
from ui.pages.history_page import HistoryPage
from ui.pages.download import DownloadPage
from ui.pages.settings import SettingsPage
from ui.pages.youtube_online_page import YouTubeOnlinePage
from ui.pages.dynamic_island import MiniPlayer
from ui.nav.sidebar import Sidebar
from ui.system_media_manager import SystemMediaManager
from ui.subs_ui.lyric_settings_dialog import SubtitleToolsDialog
from ui.update_dialog import install_app_update_controller

class InternalMediaPlayer(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)

        # 🎵 Audio
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.5)  # default 50%

        # 🎬 Player
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)

        # 🖼️ Video
        self.video_widget = QVideoWidget()
        self.player.setVideoOutput(self.video_widget)
    
    # (optional – tiện cho AppController)
    def play(self):
        self.player.play()

    def pause(self):
        self.player.pause()

    def stop(self):
        self.player.stop()
        
    def refresh_audio_output(self):
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            return
        print("🔊 Switching audio device:", device.description())
        volume = self.audio_output.volume()
        muted = self.audio_output.isMuted()
        self.audio_output.setDevice(device)
        self.audio_output.setVolume(volume)
        self.audio_output.setMuted(muted)
    
class MainWindow(QMainWindow):
    def __init__(self, subtitle_manager, job_manager, media_library, media_player=None):
        super().__init__()
        self.app_controller = None
        self._normal_geometry = None
        self._normal_window_state = None
        
        # --- Set App Icon ---
        # Use get_icon_path() to correctly locate icon in both Python and EXE modes
        icon_path = get_icon_path("app_icon.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
            print(f"✅ Icon loaded from: {icon_path}")
        else:
            print(f"⚠️ Icon not found at: {icon_path}")
        self.setWindowTitle("BoTube")

        # --- 0. CẤU HÌNH & DEPENDENCIES ---
        self.settings_file = str(storage_dir() / "setting.json")
        self.subtitle_manager = subtitle_manager
        self.job_manager = job_manager
        self.media_library = media_library
        self.vol_popup = VolumePopup(self)
        self.vol_popup.hide()
        self.is_global_shuffle = False
        self.refresh_paused = False
        # Tải cấu hình
        self.config = self.load_config()
                
        # --- 1. SETUP MEDIA PLAYER ---
        # (Làm trước để có video widget làm nền)
        if media_player is None:
            print("⚠️ MainWindow: Tự khởi tạo InternalMediaPlayer.")
            self.media_player = InternalMediaPlayer(self)
        else:
            self.media_player = media_player

        # Lấy Player gốc và Video Widget
        actual_player = getattr(self.media_player, 'player', self.media_player)
        
        if hasattr(self.media_player, 'video_widget'):
            self.video_display = self.media_player.video_widget
        else:
            print("⚠️ MainWindow: Video widget không tìm thấy, tạo fallback...")
            self.video_display = QVideoWidget()
            actual_player.setVideoOutput(self.video_display)

        # Audio Output
        self.audio_output = getattr(self.media_player, 'audio_output', None)

        # --- DYNAMIC ISLAND MINI PLAYER ---
        # 1. Tạo widget (Vẫn giữ self để app tự dọn rác khi đóng, nhưng sẽ ép nó tách ra ngoài)
        self.mini_player = MiniPlayer(self) 

        # 2. [THÊM MỚI] ÉP NÓ THÀNH CỬA SỔ ĐỘC LẬP & TRONG SUỐT TỪ TRONG TRỨNG NƯỚC
        self.mini_player.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.mini_player.setAttribute(Qt.WA_TranslucentBackground, True)
        self.mini_player.setAttribute(Qt.WA_NoSystemBackground, True)
        
        # Cố định luôn kích thước chuẩn ở đây để không bao giờ bị cắt bóng đổ
        self.mini_player.setFixedSize(428, 76) 

        # 3. Mặc định ẩn chờ ngày được gọi
        self.mini_player.hide()  
        self.is_mini_mode = False
        self.saved_geometry = None  # Lưu kích thước cửa sổ cũ khi chuyển đổi

        # --- 2. SETUP SUBTITLE LAYER ---
        
        # 1. Lấy chuỗi từ config (ví dụ: "jp_en_vi")
        saved_mode_str = self.config.get("mode")
        
        # 2. Convert từ String -> Enum (Dùng try/except cho an toàn)
        try:
            # SubtitleMode(giá_trị) sẽ tự tìm Enum tương ứng
            initial_mode = SubtitleMode(saved_mode_str)
        except (ValueError, TypeError):
            # Nếu config rỗng hoặc lưu bậy bạ -> Về mặc định EN_VI
            initial_mode = SubtitleMode.EN_VI
            print(f"⚠️ Mode '{saved_mode_str}' không hợp lệ, về mặc định EN_VI")

        print(f"🎯 Loaded Subtitle Mode: {initial_mode.value}")

        # Khởi tạo Layer (Chỉ 1 lần duy nhất)
        self.sub_layer = SubtitleLayer(initial_mode=initial_mode, parent=self)
        
        # Áp dụng giao diện đã lưu ngay lập tức (bao gồm viền/bóng)
        self.sub_layer.apply_style(
            font_size=self.config.get("font_size", 24),
            color=self.config.get("font_color", "#FFFF00"),
            bg_color=self.config.get("bg_color", "#000000"),
            bg_opacity=self.config.get("bg_opacity", 0.5),
            outline_enabled=self.config.get("outline_enabled", True),
            outline_width=self.config.get("outline_width", 4),
            outline_color=self.config.get("outline_color", "#000000"),
            shadow_enabled=self.config.get("shadow_enabled", True),
            shadow_alpha=self.config.get("shadow_alpha", 160),
        )
        # khóa vị trí nếu cần
        self.sub_layer.set_locked(self.config.get("lock_position", False))
        
        # Kết nối player timeline với sub layer qua Master Audio Clock
        self._sub_clock_timer = QTimer(self)
        self._sub_clock_timer.setInterval(25)
        self._sub_clock_timer.timeout.connect(self._tick_subtitle_clock)
        self.media_player.player.positionChanged.connect(self._on_player_position_for_sub)
        
        # --- 3. SETUP CONTROLS (PlaybackBar & AI Progress Strip) ---
        self.playback_bar = PlaybackBar(self)
        from ui.ai_progress_bar import AIProgressBar
        self.ai_progress_bar = AIProgressBar(self)
        self.ai_progress_bar.cancel_requested.connect(self._on_ai_cancel_clicked)
        self.ai_progress_bar.visibility_changed.connect(self._on_ai_bar_visibility_changed)

        # --- 4. SETUP SETTINGS PANEL ---
        self.subsettings_panel = SettingsPanel(self) # Đổi tên thống nhất là settings_panel
        self.subsettings_panel.sync_ui(self.config)  # Đẩy config vào giao diện Settings
        if hasattr(self, 'sub_layer'):
            self.sub_layer.set_fade_enabled(self.config.get("fade_enabled", True))
            self.sub_layer.set_phonetic_enabled(bool(self.config.get("phonetic_enabled", False)))
            self.sub_layer.set_word_karaoke_enabled(bool(self.config.get("word_karaoke_enabled", False)))
        # Kết nối: Khi kéo slider ở popup -> chỉnh âm lượng thật
        self.vol_popup.volumeChanged.connect(self.update_volume_from_popup)
        
        # --- 5. KẾT NỐI TÍN HIỆU (ĐÃ TỐI ƯU) ---
        
        # 1. Mode (Chỉ kết nối vào _update_mode vì hàm này đã gọi set_mode rồi)
        self.subsettings_panel.subtitle_mode_changed.connect(self._update_mode)

        # 2. Font Size (Chỉ kết nối vào _save_setting)
        # Hàm _save_setting của bác đã tự gọi apply_style rồi, nên không cần connect lẻ nữa
        self.subsettings_panel.font_size_changed.connect(self._save_font_size)

        # 3. Font Color
        self.subsettings_panel.font_color_changed.connect(self._save_font_color)

        # 4. Background Color
        self.subsettings_panel.bg_color_changed.connect(self._save_bg_color)

        # 5. Background Opacity
        self.subsettings_panel.bg_opacity_changed.connect(self._save_bg_opacity)

        # Các setting khác
        self.subsettings_panel.playback_speed_changed.connect(self.change_playback_speed)
        self.subsettings_panel.lock_position_changed.connect(self.sub_layer.set_locked)
        # lưu trạng thái khóa và vận hành layer
        self.subsettings_panel.lock_position_changed.connect(self._save_lock_position)
        # kiểu viền/bóng
        self.subsettings_panel.outline_changed.connect(self._on_outline_changed)
        self.subsettings_panel.shadow_changed.connect(self._on_shadow_changed)
        self.subsettings_panel.reset_requested.connect(self._reset_defaults)
        self.subsettings_panel.fade_effect_changed.connect(self.set_fade_enabled)
        self.subsettings_panel.phonetic_changed.connect(self.set_phonetic_enabled)
        self.subsettings_panel.word_karaoke_changed.connect(self.set_word_karaoke_enabled)
        self.subsettings_panel.studio_profile_requested.connect(self._apply_studio_subtitle_profile)
        install_subtitle_effects(self)
        # Nút mở settings
        self.playback_bar.btn_subseting.clicked.connect(self.toggle_subsettings_panel)
        self.playback_bar.subtitle_tools_clicked.connect(self.open_subtitle_tools_dialog)
  

        # --- 6. TRẠNG THÁI NỘI BỘ ---
        self.video_mode = None
        self.current_media_item = None
        self._pending_resume_seek_ms = None
        self._resume_settled_target_ms = 0
        self._resume_settled_until = 0.0
        self._resume_fallback_timer = QTimer(self)
        self._resume_fallback_timer.setSingleShot(True)
        self._resume_fallback_timer.timeout.connect(
            lambda: self._apply_pending_resume_seek(allow_loaded=True)
        )
        self._last_listen_media_id = None
        self._last_listen_pos_ms = 0
        self._session_listened_sec = 0.0
        self._session_play_counted = False
        self._hw_last_skip_mono = 0.0
        self._hw_last_toggle_mono = 0.0
        self._last_media_owner = "offline"
        self._track_switch_guard_until = 0.0
        self._in_track_switch = False
        self._navigating_playlist_skip = False
        self._pending_history_item = None
        self._pending_history_timer = QTimer(self)
        self._pending_history_timer.setSingleShot(True)
        self._pending_history_timer.setInterval(2500)
        self._pending_history_timer.timeout.connect(self._commit_pending_history)
        self._active_queue_playlist_id = None
        self.media_items = []      
        self.all_media_items = []
        self.grid_widgets = []     
        self.pending_items = []
        self.user_collections = UserCollectionsStore(
            store_path=storage_dir() / "user_collections.json",
            parent=self,
        )
        self.user_collections.favorites_changed.connect(self._sync_current_favorite_visual)
        self.user_collections.playlists_changed.connect(self._sync_active_playlist_header)

        # --- 7. UI LAYOUT & WINDOW ---
        self.setAcceptDrops(True)
        self._offline_playback_rate = 1.0
        self._offline_user_muted = False
        self._repeat_mode = "off"
        self._audio_only_subtitles_enabled = self.load_saved_audio_only_subtitles()
        self.init_ui() 
        self.setWindowTitle("BoTube")
        self.resize(1100, 750)
        self._restore_saved_window_state()
        self.apply_global_styles()
        self.setup_shortcuts()
        self._connect_signals() # Các signal nội bộ khác của App
        saved_rep = str(self.settings_page.settings.value("offline_repeat_mode", "off") or "off").strip().lower()
        self.set_repeat_mode(saved_rep if saved_rep in ("off", "all", "one") else "off", persist=False)
        from ui.i18n import register_language_listener
        register_language_listener(self._retranslate_offline_chrome)
        self._retranslate_offline_chrome()

        # --- 8. TIMERS & FILTERS ---
        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self.refresh_grid)

        self.mouse_hide_timer = QTimer(self)
        self.mouse_hide_timer.setSingleShot(True)
        self.mouse_hide_timer.timeout.connect(self.hide_controls)

        # Mouse Tracking
        self.setMouseTracking(True)
        self.central_widget.setMouseTracking(True)
        self.playback_bar.setMouseTracking(True)
        if self.video_display:
            self.video_display.setMouseTracking(True)
            self.video_display.installEventFilter(self)

        self.installEventFilter(self)
        if hasattr(self.playback_bar, 'video_mini_placeholder'):
            self.playback_bar.video_mini_placeholder.installEventFilter(self)
        
        self.playback_bar.video_clicked.connect(self.handle_panel_click)
        
        # --- 9. FINAL Z-ORDER (Sắp xếp lớp) ---
        self.update_video_location("mini")
        
        self.video_display.lower()       # Dưới cùng
        self.sub_layer.raise_()          # Đè lên video
        self.playback_bar.raise_()       # Đè lên sub (để click nút)
        self.subsettings_panel.raise_()     # Trên cùng

        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(lambda: self.update_video_location("mini"))
        self._startup_timer.start(0)

        self._sidebar_timer = QTimer(self)
        self._sidebar_timer.setSingleShot(True)
        self._sidebar_timer.timeout.connect(lambda: self.sidebar.setCurrentRow(0))
        self._sidebar_timer.start(100)
        self.update_controller = install_app_update_controller(self, settings=self.settings_page.settings)
        self.media_manager = SystemMediaManager(self)
        self.audio_devices = QMediaDevices()
        self.audio_effects = install_audio_effects(self)
        self._wire_youtube_online_audio_sync()
        self._volume_settings = install_volume_settings(self)
        from pathlib import Path as _Path
        from core.win_mixer_memory import WindowsMixerMemory, set_active_win_mixer_memory
        self._win_mixer_memory = WindowsMixerMemory(
            _Path(self.audio_effects.settings_path).with_name('win-mixer-volume.json')
        )
        set_active_win_mixer_memory(self._win_mixer_memory)
        self._win_mixer_retry_left = 0
        self._win_mixer_timer = QTimer(self)
        self._win_mixer_timer.setSingleShot(True)
        self._win_mixer_timer.timeout.connect(self._tick_win_mixer_restore)
        if hasattr(self, 'sub_layer') and hasattr(self.sub_layer, '_subtitle_effects'):
            self.sub_layer._subtitle_effects.bind_position_provider(self.authoritative_subtitle_position_ms)

        self._system_media_connected = False
        self.audio_devices.audioOutputsChanged.connect(
            self.on_audio_outputs_changed
        )
        if self.media_manager.enabled and not getattr(self, '_system_media_connected', False):
            self._system_media_connected = True
            self.media_manager.audio_received.connect(
                self.process_realtime_audio,
                Qt.ConnectionType.QueuedConnection,
            )
            self._connect_hardware_media_signals(reconnect=False)
        self.media_player.player.metaDataChanged.connect(
            self._on_video_metadata_ready
        )
        if hasattr(self.video_display, 'videoSink') and self.video_display.videoSink() is not None:
            self.video_display.videoSink().videoSizeChanged.connect(
                self._on_video_metadata_ready
            )

    def _connect_hardware_media_signals(self, reconnect: bool = False):
        """Wire SMTC hardware media keys with explicit QueuedConnection and safe slots."""
        manager = getattr(self, "media_manager", None)
        if manager is None or not getattr(manager, "enabled", False):
            return
        pairs = (
            ("media_play", self._hardware_play),
            ("media_pause", self._hardware_pause),
            ("media_next", self._hardware_next),
            ("media_prev", self._hardware_prev),
        )
        if reconnect and getattr(self, "_hw_media_connected_mgr", None) is manager:
            for sig_name, slot in pairs:
                sig = getattr(manager, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect(slot)
                    except (RuntimeError, TypeError):
                        pass
        for sig_name, slot in pairs:
            sig = getattr(manager, sig_name, None)
            if sig is not None:
                sig.connect(slot, Qt.ConnectionType.QueuedConnection)
        self._hw_media_connected_mgr = manager

    def _is_youtube_online_controlling_media(self) -> bool:
        yt = getattr(self, "youtube_online_page", None)
        if yt is None:
            return False
        if yt.is_playing_active():
            return True
        if not getattr(yt.player, "is_loaded", False):
            return False
        if getattr(yt, "_is_pill_mode", False) or getattr(yt, "_is_pip_mode", False):
            return True
        if hasattr(self, "content_stack") and self.content_stack.currentWidget() is yt:
            return True
        return getattr(self, "_last_media_owner", "offline") == "youtube"

    def _schedule_win_mixer_restore(self):
        mem = getattr(self, "_win_mixer_memory", None)
        tmr = getattr(self, "_win_mixer_timer", None)
        if mem is None or tmr is None or not mem.has_pending_restore():
            return
        # Bounded retry window (~2.5s total) — never poll Windows Core Audio COM continuously during playback.
        self._win_mixer_retry_left = 5
        if not tmr.isActive():
            tmr.start(250)

    def _tick_win_mixer_restore(self):
        mem = getattr(self, "_win_mixer_memory", None)
        tmr = getattr(self, "_win_mixer_timer", None)
        if mem is None:
            return
        mem.restore_if_reset(min_interval_sec=0.4)
        if mem.has_pending_restore() and self._win_mixer_retry_left > 0 and tmr is not None:
            self._win_mixer_retry_left -= 1
            tmr.start(500)

    def _on_playback_position_for_mixer(self, pos_ms: int, *_args):
        # Only probe during the brief bounded start window; 0 COM calls in steady-state playback!
        if int(pos_ms or 0) <= 0 or getattr(self, "_win_mixer_retry_left", 0) <= 0:
            return
        mem = getattr(self, "_win_mixer_memory", None)
        if mem is not None and mem.has_pending_restore():
            self._win_mixer_retry_left = max(0, int(self._win_mixer_retry_left) - 1)
            mem.restore_if_reset(min_interval_sec=0.5)

    def _on_offline_playback_state_for_mixer(self, state):
        mem = getattr(self, "_win_mixer_memory", None)
        if mem is None:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._schedule_win_mixer_restore()
        else:
            mem.snapshot_and_save()

    def _on_youtube_media_state_changed(self, title: str, artist: str, is_playing: bool):
        """Sync Windows SMTC metadata & play state for YouTube Online so Bluetooth/headset/media keys work."""
        if is_playing:
            self._last_media_owner = "youtube"
            self._schedule_win_mixer_restore()
        else:
            mem = getattr(self, "_win_mixer_memory", None)
            if mem is not None:
                mem.snapshot_and_save()
            if getattr(self, "_last_media_owner", "offline") != "youtube":
                return
        mgr = getattr(self, "media_manager", None)
        if mgr is not None and getattr(mgr, "enabled", False):
            try:
                clean_title = str(title or "").strip()
                clean_artist = str(artist or "YouTube").strip() or "YouTube"
                if clean_title:
                    mgr.update_meta(clean_title, clean_artist)
                mgr.set_status(bool(is_playing))
            except Exception:
                pass

    def _pause_offline_for_youtube_online(self):
        """Pause offline playback & release WASAPI Exclusive before YouTube Online opens audio."""
        self._last_media_owner = "youtube"
        player = getattr(getattr(self, "media_player", None), "player", None)
        if player is not None and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.pause()
        timer = getattr(self, "_sub_clock_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        fx = getattr(self, "audio_effects", None)
        if fx is not None:
            stream = getattr(fx, "stream", None)
            if stream is not None and hasattr(stream, "pause"):
                stream.pause()
        self.sync_mini_player_state()

    def _pause_youtube_online_if_playing(self):
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and hasattr(yt, "pause_if_playing"):
            yt.pause_if_playing()

    def _is_on_youtube_online_tab(self) -> bool:
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and getattr(yt, "_is_fullscreen_stage", False):
            return True
        return getattr(self, "content_stack", None) is not None and self.content_stack.currentIndex() == 7

    def _restore_clean_window_cursor(self):
        """Guarantee mouse cursor & window activation are 100% restored when leaving YouTube Online."""
        if hasattr(self, "mouse_hide_timer") and self.mouse_hide_timer.isActive():
            self.mouse_hide_timer.stop()
        self.unsetCursor()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        try:
            while QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        except Exception:
            pass
        self.raise_()
        self.activateWindow()

    def _open_sub_settings_for_youtube_online(self):
        """Open BoTube's existing Subtitle Appearance Studio panel while inside YouTube Online."""
        if hasattr(self, "toggle_subsettings_panel"):
            self.toggle_subsettings_panel()

    def _yt_before_exclusive(self):
        fx = getattr(self, "audio_effects", None)
        if fx is not None and hasattr(fx, "_pause_smtc_for_exclusive"):
            fx._pause_smtc_for_exclusive()

    def _yt_after_exclusive(self):
        fx = getattr(self, "audio_effects", None)
        if fx is not None and hasattr(fx, "_resume_smtc_after_exclusive"):
            fx._resume_smtc_after_exclusive()

    def _open_audio_panel_for_youtube_online(self, anchor_widget):
        """Open BoTube's existing Audio Studio panel anchored cleanly & synced with YouTube Hi-Fi status."""
        fx = getattr(self, "audio_effects", None)
        yt = getattr(self, "youtube_online_page", None)
        if fx is None or getattr(fx, "panel", None) is None:
            return
        if fx.panel.isVisible():
            fx.panel.hide()
            return
        if hasattr(self, "vol_popup"):
            self.vol_popup.hide()
        if hasattr(fx, "_update_signal_path"):
            fx._update_signal_path()
        self._yt_benchmark_armed = True
        if yt is not None and hasattr(yt, "sync_to_audio_panel"):
            yt.sync_to_audio_panel(fx.panel)
        fx.panel.open_at(anchor_widget)
        # When anchored near the top bar, flip popover neatly below & right-aligned with the button
        try:
            top_pt = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() // 2, 0))
            bot_right = anchor_widget.mapToGlobal(QPoint(anchor_widget.width(), anchor_widget.height()))
            scr = anchor_widget.screen().availableGeometry()
            if (top_pt.y() - fx.panel.height() - 10) < (scr.top() + 8):
                x = max(scr.left() + 8, min(bot_right.x() - fx.panel.width(), scr.right() - fx.panel.width() - 8))
                y = min(scr.bottom() - fx.panel.height() - 8, bot_right.y() + 6)
                fx.panel.move(x, max(scr.top() + 8, y))
        except Exception:
            pass

    def _on_open_benchmark_from_youtube(self):
        """Restore BoTube shell, release YouTube WASAPI Exclusive & measure active YouTube track in Benchmark Lab."""
        armed = bool(getattr(self, "_yt_benchmark_armed", False))
        yt = getattr(self, "youtube_online_page", None)
        yt_has_song = bool(yt is not None and getattr(yt, "_current_stream", None) is not None)
        if not (self._is_on_youtube_online_tab() or armed or (yt_has_song and yt.player.is_playing)):
            return
        self._yt_benchmark_armed = False
        fx = getattr(self, "audio_effects", None)
        if yt is not None:
            if getattr(yt, "_is_fullscreen_stage", False):
                yt.exit_fullscreen_stage()
            if getattr(yt, "_is_pill_mode", False) and hasattr(yt, "exit_pill_mode"):
                yt.exit_pill_mode()
            if hasattr(yt, "hide_floating_overlays"):
                yt.hide_floating_overlays()
            yt.pause_if_playing()
        if hasattr(self, "sidebar_container"):
            self.sidebar_container.show()
        if hasattr(self, "playback_bar"):
            self.playback_bar.setVisible(getattr(self, "_workspace_mode", "both") != "online")
        if hasattr(self, "grid_main_page") and self.grid_main_page.layout() is not None:
            self.grid_main_page.layout().setContentsMargins(20, 18, 20, 16)
        self._restore_clean_window_cursor()
        if yt is not None and yt_has_song and fx is not None and getattr(fx, "benchmark_page", None) is not None:
            if hasattr(yt, "prepare_benchmark_audio_for"):
                yt.prepare_benchmark_audio_for(fx.benchmark_page)

    def _wire_youtube_online_audio_sync(self):
        """Forward live Audio Studio profile & 10-band EQ changes to YouTube Online."""
        fx = getattr(self, "audio_effects", None)
        yt = getattr(self, "youtube_online_page", None)
        if fx is None or yt is None or getattr(fx, "panel", None) is None:
            return
        panel = fx.panel

        def _sync_audio_and_panel(*_args):
            yt.on_audio_profile_changed()
            if self._is_on_youtube_online_tab() and hasattr(yt, "sync_to_audio_panel"):
                QTimer.singleShot(160, lambda: yt.sync_to_audio_panel(panel))

        notify = lambda *_args: QTimer.singleShot(45, _sync_audio_and_panel)
        for sig_name in (
            "settings_changed",
            "level_changed",
            "output_device_changed",
            "dac_phase_changed",
            "recommended_requested",
        ):
            sig = getattr(panel, sig_name, None)
            if sig is not None:
                sig.connect(notify)
        if hasattr(panel, "open_benchmark_requested"):
            panel.open_benchmark_requested.connect(self._on_open_benchmark_from_youtube)
        if hasattr(fx, "on_benchmark_back"):
            def _ensure_shell_visible():
                if hasattr(self, "sidebar_container"):
                    self.sidebar_container.show()
                if hasattr(self, "playback_bar"):
                    self.playback_bar.setVisible(getattr(self, "_workspace_mode", "both") != "online")
                self._restore_clean_window_cursor()
            fx.on_benchmark_back(_ensure_shell_visible)
        if hasattr(yt, "player") and hasattr(yt.player, "audio_status_changed"):
            yt.player.audio_status_changed.connect(
                lambda _txt: yt.sync_to_audio_panel(panel) if self._is_on_youtube_online_tab() else None
            )

        def _hook_eq_dialog():
            dlg = getattr(fx, "eq_dialog", None)
            if dlg is not None and not getattr(dlg, "_yt_online_synced", False):
                dlg._yt_online_synced = True
                if hasattr(dlg, "eq_changed"):
                    dlg.eq_changed.connect(notify)

        if hasattr(panel, "open_eq_requested"):
            panel.open_eq_requested.connect(lambda: QTimer.singleShot(90, _hook_eq_dialog))

        # Sync ALL BoTube Subtitle Studio settings (mode, font, color, bg, outline, shadow, fade, phonetic, VFX) live!
        sub_panel = getattr(self, "subsettings_panel", None)
        if sub_panel is not None:
            notify_sub = lambda *_args: QTimer.singleShot(
                35,
                lambda: yt.apply_subtitle_style(dict(getattr(self, "config", {}) or {}))
                if not getattr(yt, "_shutting_down", False)
                else None,
            )
            for sname in (
                "subtitle_mode_changed",
                "font_size_changed",
                "font_color_changed",
                "bg_color_changed",
                "bg_opacity_changed",
                "outline_changed",
                "shadow_changed",
                "fade_effect_changed",
                "phonetic_changed",
                "word_karaoke_changed",
                "lock_position_changed",
                "studio_profile_requested",
                "reset_requested",
            ):
                sig = getattr(sub_panel, sname, None)
                if sig is not None:
                    sig.connect(notify_sub)
            fx_panel = getattr(sub_panel, "effects_panel", None)
            if fx_panel is not None and hasattr(fx_panel, "changed"):
                fx_panel.changed.connect(notify_sub)
        if hasattr(self, "settings_page") and hasattr(self.settings_page, "settings_changed"):
            self.settings_page.settings_changed.connect(lambda *_args: QTimer.singleShot(50, yt.refresh_ai_availability))
        yt.apply_subtitle_style(dict(getattr(self, "config", {}) or {}))
        QTimer.singleShot(0, lambda: self.apply_workspace_mode(navigate=True))

    @staticmethod
    def _window_state_file():
        from pathlib import Path as _Path
        return _Path(storage_dir()) / "window-state.json"

    def _restore_saved_window_state(self):
        """Restore last MainWindow size/position/maximized state safely within visible screen bounds."""
        self._pending_restore_maximized = False
        try:
            p = self._window_state_file()
            if not p.is_file():
                return
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            w = int(data.get("w") or 1100)
            h = int(data.get("h") or 750)
            x = data.get("x")
            y = data.get("y")
            maximized = bool(data.get("maximized", False))
            from PySide6.QtGui import QGuiApplication
            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                geo = scr.availableGeometry()
                if geo.width() >= 960 and geo.height() >= 640:
                    w = max(920, min(int(geo.width()), w))
                    h = max(620, min(int(geo.height()), h))
                    self.resize(w, h)
                    if isinstance(x, int) and isinstance(y, int):
                        cx = max(int(geo.left()), min(int(geo.right()) - w, x))
                        cy = max(int(geo.top()), min(int(geo.bottom()) - h, y))
                        self.move(cx, cy)
                else:
                    self.resize(max(920, w), max(620, h))
            else:
                self.resize(max(920, w), max(620, h))
            if maximized:
                self._pending_restore_maximized = True
                QTimer.singleShot(
                    0,
                    lambda: self.showMaximized()
                    if getattr(self, "_pending_restore_maximized", False)
                    and self.isVisible()
                    and not self.isFullScreen()
                    and not getattr(self, "is_mini_mode", False)
                    else None,
                )
        except Exception:
            pass

    def _save_window_state(self):
        """Persist MainWindow normal geometry & maximized state atomically across restarts."""
        try:
            yt = getattr(self, "youtube_online_page", None)
            if (
                self.isFullScreen()
                or getattr(self, "is_mini_mode", False)
                or (yt is not None and (getattr(yt, "_is_fullscreen_stage", False) or getattr(yt, "_is_pill_mode", False)))
            ):
                return
            is_max = bool(self.isMaximized())
            rect = self.normalGeometry() if is_max else self.geometry()
            if rect.width() < 400 or rect.height() < 300:
                return
            payload = {
                "x": int(rect.x()),
                "y": int(rect.y()),
                "w": int(rect.width()),
                "h": int(rect.height()),
                "maximized": is_max,
            }
            from core.subtitle_persistence import atomic_bytes
            atomic_bytes(self._window_state_file(), json.dumps(payload, indent=2).encode("utf-8"))
        except Exception:
            pass

    @staticmethod
    def _workspace_mode_file():
        from pathlib import Path as _Path
        return _Path(storage_dir()) / "workspace-mode.json"

    @classmethod
    def load_saved_workspace_mode(cls) -> str:
        """Load portable workspace mode ('both' | 'offline' | 'online') without polluting sandbox tests."""
        from pathlib import Path as _Path
        p = cls._workspace_mode_file()
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                val = str((raw.get("mode") if isinstance(raw, dict) else raw) or "both").strip().lower()
                if val in ("both", "offline", "online"):
                    return val
            except Exception:
                pass
        # Preserve a user's existing QSettings choice on real app storage (never leak into temp test sandboxes)
        try:
            import tempfile as _tf
            if not str(p.resolve()).lower().startswith(str(_Path(_tf.gettempdir()).resolve()).lower()):
                from PySide6.QtCore import QSettings as _QS
                val = str(_QS("MyStudio", "AI_Music_Player").value("app_workspace_mode", "both") or "both").strip().lower()
                if val in ("both", "offline", "online"):
                    return val
        except Exception:
            pass
        return "both"

    @classmethod
    def save_workspace_mode(cls, mode: str) -> str:
        m = str(mode or "both").strip().lower()
        if m not in ("both", "offline", "online"):
            m = "both"
        p = cls._workspace_mode_file()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"mode": m}, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass
        return m

    @staticmethod
    def _audio_only_subtitles_file():
        from pathlib import Path as _Path
        return _Path(storage_dir()) / "audio-subtitles-pref.json"

    @classmethod
    def load_saved_audio_only_subtitles(cls) -> bool:
        """Load portable preference for displaying floating subtitles on audio-only files (default: False)."""
        p = cls._audio_only_subtitles_file()
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                val = raw.get("enabled", False) if isinstance(raw, dict) else raw
                if isinstance(val, bool):
                    return val
                if isinstance(val, (int, float)):
                    return bool(val)
                return str(val or "").strip().lower() in ("1", "true", "yes", "on")
            except Exception:
                pass
        return False

    def is_audio_only_subtitles_enabled(self) -> bool:
        return bool(getattr(self, "_audio_only_subtitles_enabled", False))

    def set_audio_only_subtitles_enabled(self, enabled: bool, *, persist: bool = True) -> bool:
        flag = bool(enabled)
        self._audio_only_subtitles_enabled = flag
        if persist:
            p = self._audio_only_subtitles_file()
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                from core.subtitle_persistence import atomic_bytes
                atomic_bytes(p, json.dumps({"enabled": flag}, ensure_ascii=False, indent=2).encode("utf-8"))
            except Exception:
                pass
        self._sync_audio_hifi_stage()
        sub = getattr(self, "sub_layer", None)
        if sub is not None:
            guard = getattr(sub, "_presentation_guard", None)
            if flag:
                if guard is not None:
                    guard.schedule_refresh()
                sub.update_position(self.authoritative_subtitle_position_ms())
            else:
                item = getattr(self, "current_media_item", None)
                from ui.library_grid_view import _is_audio_media
                if item is not None and _is_audio_media(item):
                    sub._smart_hide(instant=True)
                if guard is not None:
                    guard.schedule_refresh()
            player = getattr(getattr(self, "media_player", None), "player", None)
            if player is not None:
                self._sync_subtitle_clock_state(player.playbackState())
        return flag

    def apply_workspace_mode(self, mode: str | None = None, *, navigate: bool = False) -> str:
        """Apply BoTube workspace mode: 'both' (default), 'offline' (classic BoTube), or 'online' (YouTube + Download + Settings)."""
        if mode is None:
            mode = self.load_saved_workspace_mode()
        m = str(mode or "both").strip().lower()
        if m not in ("both", "offline", "online"):
            m = "both"
        prev_mode = getattr(self, "_workspace_mode", "both")
        self._workspace_mode = m
        self._pending_offline_home_reveal = False

        online_allowed = {"youtube_online", "download", "settings"}
        if hasattr(self, "sidebar"):
            # Reorder YouTube to top (before Download & Settings) in pure Online mode; restore canonical order otherwise!
            yt_row_cur = self.sidebar.row_for_page("youtube_online") if hasattr(self.sidebar, "row_for_page") else -1
            if yt_row_cur >= 0:
                cur_key = self.sidebar.page_key_at(self.sidebar.currentRow())
                self.sidebar.blockSignals(True)
                try:
                    if m == "online" and yt_row_cur != 0:
                        yt_item = self.sidebar.takeItem(yt_row_cur)
                        self.sidebar.insertItem(0, yt_item)
                    elif m != "online":
                        set_row = self.sidebar.row_for_page("settings")
                        target_idx = max(0, set_row - 1) if set_row >= 0 else (self.sidebar.count() - 1)
                        if yt_row_cur != target_idx:
                            yt_item = self.sidebar.takeItem(yt_row_cur)
                            set_row2 = self.sidebar.row_for_page("settings")
                            ins_idx = set_row2 if set_row2 >= 0 else self.sidebar.count()
                            self.sidebar.insertItem(ins_idx, yt_item)
                    if cur_key:
                        new_cur = self.sidebar.row_for_page(cur_key)
                        if new_cur >= 0:
                            self.sidebar.setCurrentRow(new_cur)
                finally:
                    self.sidebar.blockSignals(False)

            for r in range(self.sidebar.count()):
                pkey = self.sidebar.page_key_at(r) if hasattr(self.sidebar, "page_key_at") else ""
                if m == "offline":
                    hide = (pkey == "youtube_online")
                elif m == "online":
                    hide = (pkey not in online_allowed)
                else:
                    hide = False
                self.sidebar.setRowHidden(r, hide)

        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and hasattr(yt, "set_workspace_mode"):
            yt.set_workspace_mode(m)

        cur_idx = self.content_stack.currentIndex() if hasattr(self, "content_stack") else 0
        if m == "offline":
            if cur_idx == 7:
                if yt is not None:
                    if getattr(yt, "_is_fullscreen_stage", False):
                        yt.exit_fullscreen_stage()
                    if getattr(yt, "_is_pill_mode", False) and hasattr(yt, "exit_pill_mode"):
                        yt.exit_pill_mode()
                    if hasattr(yt, "hide_floating_overlays"):
                        yt.hide_floating_overlays()
                    yt.pause_if_playing()
                home_row = self.sidebar.row_for_page("home") if hasattr(self, "sidebar") else 0
                if home_row >= 0:
                    self.sidebar.setCurrentRow(home_row)
                    self.handle_sidebar_click(self.sidebar.item(home_row))
            else:
                if prev_mode == "online" and cur_idx == 4:
                    self._pending_offline_home_reveal = True
                if hasattr(self, "sidebar_container"):
                    self.sidebar_container.show()
                if hasattr(self, "playback_bar") and not self.isFullScreen():
                    self.playback_bar.show()
                if hasattr(self, "top_toolbar_container"):
                    self.top_toolbar_container.setVisible(cur_idx in (0, 2))
        elif m == "online":
            if hasattr(self, "playback_bar"):
                self.playback_bar.hide()
            if hasattr(self, "top_toolbar_container"):
                self.top_toolbar_container.hide()
            # On startup or if currently sitting on a hidden offline tab, jump cleanly to YouTube Online
            cur_is_offline_tab = cur_idx in (0, 1, 2, 5, 6)
            if (navigate or cur_is_offline_tab) and hasattr(self, "sidebar"):
                yt_row = self.sidebar.row_for_page("youtube_online")
                if yt_row >= 0:
                    self.sidebar.setCurrentRow(yt_row)
                    self.handle_sidebar_click(self.sidebar.item(yt_row))
        else:
            # 'both': restore playback bar & shell if currently on a non-YouTube tab
            if cur_idx != 7:
                if hasattr(self, "sidebar_container"):
                    self.sidebar_container.show()
                if hasattr(self, "playback_bar") and not self.isFullScreen():
                    self.playback_bar.show()
                if hasattr(self, "top_toolbar_container"):
                    self.top_toolbar_container.setVisible(cur_idx in (0, 2))

        # If user started in Online-only mode (deferred offline scan) and now switches to Both/Offline, load their folders!
        if m != "online" and getattr(self, "_deferred_offline_folders", None):
            pending = list(self._deferred_offline_folders)
            self._deferred_offline_folders = []
            if len(pending) > 1:
                QTimer.singleShot(80, lambda f=pending: self.load_folders_content(f))
            elif len(pending) == 1:
                QTimer.singleShot(80, lambda f=pending[0]: self.load_folder_content(f))
        return m

    def _return_from_youtube_online(self):
        """Leave standalone YouTube Online workspace (or open minimal Online-only sidebar menu)."""
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and getattr(yt, "_is_fullscreen_stage", False):
            yt.exit_fullscreen_stage()
        self._restore_clean_window_cursor()
        if getattr(self, "_workspace_mode", "both") == "online":
            # Online-only mode: toggle the clean minimal sidebar (YouTube / Download / Settings)
            if hasattr(self, "sidebar_container"):
                vis = self.sidebar_container.isVisible()
                self.sidebar_container.setVisible(not vis)
                self._sync_sidebar_geometry()
            return
        if hasattr(self, "sidebar") and self.sidebar.count() > 0:
            self.sidebar.setCurrentRow(0)
            self.handle_sidebar_click(self.sidebar.item(0))
        QTimer.singleShot(60, self._restore_clean_window_cursor)

    def _queue_download_from_youtube_online(self, url: str, title: str):
        """1-click handoff from YouTube Online -> BoTube Studio Download page with sanitized Windows-safe filename."""
        from download_core.utils import sanitize_folder_name
        from ui.i18n import tr_pair

        clean_url = str(url or "").strip()
        if not clean_url or not hasattr(self, "download_page"):
            return
        raw_title = " ".join(str(title or "").splitlines()).strip()
        safe_title = sanitize_folder_name(raw_title) if raw_title else ""
        dp = self.download_page
        studio_view = getattr(dp, "studio_view", None)
        deferred = False
        if studio_view is not None and hasattr(studio_view, "enqueue_external_item"):
            _added, display_title, deferred = studio_view.enqueue_external_item(clean_url, raw_title)
        else:
            display_title = safe_title or clean_url
            cur_links = [l.strip() for l in dp.txt_links.toPlainText().splitlines() if l.strip()]
            cur_names = [n.strip() for n in dp.txt_names.toPlainText().splitlines()]
            while cur_names and not cur_names[-1]:
                cur_names.pop()
            if cur_links and len(cur_names) < len(cur_links):
                cur_names.extend([""] * (len(cur_links) - len(cur_names)))
            if not cur_links or cur_links[-1] != clean_url:
                cur_links.append(clean_url)
                if display_title or cur_names:
                    cur_names.append(display_title)
                dp.txt_links.setPlainText("\n".join(cur_links))
                dp.txt_names.setPlainText("\n".join(cur_names))
        dl_row = self.sidebar.row_for_page("download") if hasattr(self, "sidebar") else -1
        if dl_row >= 0:
            self.sidebar.setCurrentRow(dl_row)
            self.handle_sidebar_click(self.sidebar.item(dl_row))
        if hasattr(self, "_show_status"):
            if deferred:
                self._show_status(
                    tr_pair(
                        f"⏳ Đang có lượt tải chạy — đã xếp hàng chờ: {display_title}",
                        f"⏳ Download active — queued for next batch: {display_title}",
                    )
                )
            else:
                self._show_status(
                    tr_pair(
                        f"⬇ Đã chuyển sang Tải về: {display_title}",
                        f"⬇ Queued for Download: {display_title}",
                    )
                )

    def _hardware_toggle_play_pause(self):
        """Debounced Toggle-Play/Pause handler for direct HID/Bluetooth media toggle keys."""
        now = time.monotonic()
        if (now - float(getattr(self, "_hw_last_toggle_mono", 0.0) or 0.0)) < 0.28:
            return
        self._hw_last_toggle_mono = now
        if self._is_youtube_online_controlling_media():
            self.youtube_online_page.toggle_play_pause()
            return
        self.toggle_play_pause()

    def _hardware_play(self):
        """Idempotent Play-only handler for keyboard/headphone SMTC Play key."""
        if self._is_youtube_online_controlling_media():
            self.youtube_online_page.player.play()
            return
        pause_yt = getattr(self, "_pause_youtube_online_if_playing", None)
        if callable(pause_yt):
            pause_yt()
        if self._try_startup_resume():
            return
        if hasattr(self, "audio_effects") and self.audio_effects.set_pending_playback(True):
            self.sync_mini_player_state()
            return
        player = getattr(getattr(self, "media_player", None), "player", None)
        if player is not None and player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            player.play()
        self.sync_mini_player_state()

    def _hardware_pause(self):
        """Idempotent Pause-only handler for keyboard/headphone SMTC Pause key."""
        if self._is_youtube_online_controlling_media():
            self.youtube_online_page.pause_if_playing()
            return
        if hasattr(self, "audio_effects") and self.audio_effects.set_pending_playback(False):
            self.sync_mini_player_state()
            return
        player = getattr(getattr(self, "media_player", None), "player", None)
        if player is not None and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.pause()
        self.sync_mini_player_state()

    def _hardware_next(self):
        """Debounced Next-track handler for keyboard/headphone SMTC Next key."""
        if getattr(self, "_in_track_switch", False):
            return
        now = time.monotonic()
        if (now - float(getattr(self, "_hw_last_skip_mono", 0.0) or 0.0)) < 0.28:
            return
        self._hw_last_skip_mono = now
        if self._is_youtube_online_controlling_media():
            self.youtube_online_page.play_next()
            return
        self.play_next()

    def _hardware_prev(self):
        """Debounced Previous-track handler for keyboard/headphone SMTC Previous key."""
        if getattr(self, "_in_track_switch", False):
            return
        now = time.monotonic()
        if (now - float(getattr(self, "_hw_last_skip_mono", 0.0) or 0.0)) < 0.28:
            return
        self._hw_last_skip_mono = now
        if self._is_youtube_online_controlling_media():
            self.youtube_online_page.play_previous()
            return
        self.play_previous()

    def _save_font_size(self, value):
        self._save_setting("font_size", value)

    def _save_font_color(self, value):
        self._save_setting("font_color", value)

    def _save_bg_color(self, value):
        self._save_setting("bg_color", value)

    def _save_bg_opacity(self, value):
        self._save_setting("bg_opacity", value)

    def _save_lock_position(self, value):
        self._save_setting("lock_position", value)

    def _escape_shortcut(self):
        dl_page = getattr(self, "download_page", None)
        dl_menu = getattr(dl_page, "setting_menu", None) if dl_page is not None else None
        if dl_menu is not None and dl_menu.isVisible():
            dl_menu.hide()
            return
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and getattr(yt, "_is_fullscreen_stage", False):
            yt.exit_fullscreen_stage()
            return
        if self.isFullScreen():
            self.toggle_fullscreen()
                             
    def changeEvent(self, event):
        """
        Xử lý sự kiện thay đổi trạng thái cửa sổ (Alt+Tab, Minimize)
        """
        # 1. Gọi hàm gốc của Qt trước để cập nhật trạng thái isActiveWindow()
        super().changeEvent(event)

        if event.type() == QEvent.Type.WindowDeactivate:
            if not getattr(self, "_nav_pinned", False) and getattr(self, "_nav_expanded", False):
                self._stop_nav_hover_timers()
                self._set_nav_hover_expanded(False, animate=True)

        # Nếu chưa có sub_layer thì không làm gì cả
        if not hasattr(self, "sub_layer") or self.sub_layer is None:
            return
        guard = getattr(self.sub_layer, '_presentation_guard', None)
        if guard is not None and event.type() in (
                QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange):
            guard.schedule_refresh()
            return
        
        # --- CASE 1: XỬ LÝ ALT + TAB (Chuyển cửa sổ) ---
        if event.type() == QEvent.Type.ActivationChange:
            # Nếu App đang được dùng (Active)
            if self.isActiveWindow():
                # Chỉ hiện sub nếu trước đó nó đang có nội dung (check cache > 0)
                # Và đảm bảo không hiện khi đang ở chế độ 'mini' (nếu bạn muốn thế)
                if getattr(self.sub_layer, "_current_ms_cache", 0) > 0:
                    # Logic phụ: Nếu đang ở màn hình duyệt file (video ẩn) thì đừng hiện sub
                    if hasattr(self, 'video_container') and not self.video_container.isHidden():
                         self.sub_layer.show()
                    elif hasattr(self, 'video_mode') and self.video_mode == 'large':
                         self.sub_layer.show()

            # Nếu App bị Alt+Tab sang app khác (Inactive)
            else:
                self.sub_layer.hide()

        # --- CASE 2: XỬ LÝ MINIMIZE (Thu nhỏ xuống Taskbar) ---
        elif event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self.sub_layer.hide()
            elif self.isVisible() and not self.isMinimized():
                # Khôi phục lại khi mở lên
                if getattr(self.sub_layer, "_current_ms_cache", 0) > 0:
                    self.sub_layer.show()

    def closeEvent(self, event):
        """
        Xử lý đóng ứng dụng:
        1. Dừng Player.
        2. NGẮT NATIVE AUDIO ENGINE C++ (Bổ sung chuẩn Enterprise)
        3. Dừng AI Worker.
        4. Xóa Cache.
        5. GIẾT SẠCH TIẾN TRÌNH (Force Kill).
        """
        print("🔻 Đang thực hiện quy trình đóng ứng dụng...")
        
        try:
            if hasattr(self, "_config_save_timer") and self._config_save_timer.isActive():
                self._config_save_timer.stop()
                self.save_config()
            if hasattr(self, "_win_mixer_timer") and self._win_mixer_timer.isActive():
                self._win_mixer_timer.stop()
            if hasattr(self, "_win_mixer_memory") and self._win_mixer_memory is not None:
                self._win_mixer_memory.snapshot_and_save()
                from core.win_mixer_memory import set_active_win_mixer_memory
                set_active_win_mixer_memory(None)
            studio_view = getattr(getattr(self, "audio_effects", None), "settings_studio", None)
            if studio_view is not None and hasattr(studio_view, "shutdown"):
                studio_view.shutdown()
            if hasattr(self, "playback_bar") and hasattr(self.playback_bar, "cleanup"):
                self.playback_bar.cleanup()
            try:
                from ui.i18n import unregister_language_listener
                unregister_language_listener(self._retranslate_offline_chrome)
            except Exception:
                pass
            self._save_window_state()
            # --- BƯỚC 1: DỪNG PLAYER & CHỐT VỊ TRÍ NGHE GẦN NHẤT ---
            if hasattr(self, "_resume_fallback_timer") and self._resume_fallback_timer.isActive():
                self._resume_fallback_timer.stop()
            if hasattr(self, "_pending_history_timer") and self._pending_history_timer.isActive():
                self._pending_history_timer.stop()
            self._pending_history_item = None
            if hasattr(self, "media_player") and self.media_player:
                player = getattr(self.media_player, "player", self.media_player)
                if (
                    hasattr(self, "user_collections")
                    and getattr(self, "current_media_item", None) is not None
                    and getattr(self, "_pending_resume_seek_ms", None) is None
                ):
                    try:
                        pos_ms = int(player.position()) if hasattr(player, "position") else 0
                        if pos_ms >= 1000:
                            self.user_collections.update_last_played_position(pos_ms)
                    except Exception:
                        pass
                if hasattr(player, "stop"):
                    player.stop()
                    player.setSource(QUrl("")) # Nhả file ra

            if hasattr(self, "user_collections") and self.user_collections is not None:
                self.user_collections.shutdown()

            # --- 🔥 BƯỚC 1.5: GIẢI PHÓNG AUDIO ENGINE NATIVE C++ (MỚI) ---
            # Ngắt callback từ DLL C++ bắn về Python trước để tránh giật lag luồng hệ thống
            if hasattr(self, "media_manager") and self.media_manager:
                print("🔌 Đang hủy liên kết và giải phóng Native Audio Engine C++...")
                try:
                    self.media_manager.close()
                except Exception as e:
                    print(f"⚠️ Lỗi giải phóng Native Engine: {e}")

            if hasattr(self, "_startup_timer") and self._startup_timer:
                self._startup_timer.stop()
            if hasattr(self, "_sidebar_timer") and self._sidebar_timer:
                self._sidebar_timer.stop()
            if hasattr(self, "_nav_hover_open_timer") and self._nav_hover_open_timer:
                self._nav_hover_open_timer.stop()
            if hasattr(self, "_nav_hover_close_timer") and self._nav_hover_close_timer:
                self._nav_hover_close_timer.stop()
            if hasattr(self, "anim_group") and self.anim_group:
                self.anim_group.stop()
            if hasattr(self, "_sub_clock_timer") and self._sub_clock_timer:
                self._sub_clock_timer.stop()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar:
                self.ai_progress_bar.shutdown()
            for tmr_name in (
                "resize_timer",
                "mouse_hide_timer",
                "update_timer",
                "_pending_history_timer",
                "_resume_fallback_timer",
                "_seek_scrub_timer",
            ):
                tmr = getattr(self, tmr_name, None)
                if tmr is not None and hasattr(tmr, "stop"):
                    tmr.stop()
            self._pending_scrub_ms = None
            if hasattr(self, "mini_player") and self.mini_player is not None:
                try:
                    self.mini_player.hide()
                    self.mini_player.close()
                except Exception:
                    pass
            hidden_sub_dlg = getattr(self, "_hidden_subtitle_tools_dialog", None)
            if hidden_sub_dlg is not None:
                try:
                    if hasattr(hidden_sub_dlg, "_cancel_editor_workers"):
                        hidden_sub_dlg._cancel_editor_workers()
                    if hasattr(hidden_sub_dlg, "_disconnect_player_signals"):
                        hidden_sub_dlg._disconnect_player_signals()
                    hidden_sub_dlg.close()
                    hidden_sub_dlg.deleteLater()
                except Exception:
                    pass
                self._hidden_subtitle_tools_dialog = None

            if hasattr(self, '_folder_scan_queue'):
                self._folder_scan_queue.shutdown()
            if hasattr(self, 'audio_effects'):
                if hasattr(self, '_volume_settings'):
                    self._volume_settings.shutdown()
                self.audio_effects.shutdown()
            if hasattr(self, 'download_page'):
                self.download_page.shutdown_workers()
            if hasattr(self, 'youtube_online_page') and self.youtube_online_page is not None:
                self.youtube_online_page.shutdown()
            if hasattr(self, 'update_controller') and self.update_controller is not None:
                self.update_controller.shutdown()
            info_owner = getattr(QApplication.instance(), '_media_info_worker_owner', None)
            if info_owner is not None:
                info_owner.shutdown()
            subtitle_owner = getattr(QApplication.instance(), '_subtitle_worker_owner', None)
            if subtitle_owner is not None:
                subtitle_owner.shutdown()

            # --- BƯỚC 2: HỦY CÁC LUỒNG AI ĐANG CHẠY ---
            if hasattr(self, "job_manager") and self.job_manager:
                print("⛔ Đang gửi lệnh dừng tới các Worker...")
                if hasattr(self.job_manager, "abort_all_jobs"):
                    self.job_manager.abort_all_jobs()
                elif hasattr(self.job_manager, "terminate"): 
                    self.job_manager.terminate()
                    
            if hasattr(self, "app_controller") and self.app_controller:
                print("⛔ Đang dừng Thumbnail Scanner...")
                self.app_controller.stop_thumbnail_scan()
            
            # --- BƯỚC 3: DỌN DẸP FILE RÁC ---
            temp_path = TempFileManager.TEMP_DIR 
            if temp_path.exists():
                try:
                    shutil.rmtree(temp_path, ignore_errors=True)
                    print(f"✅ Đã dọn dẹp sạch sẽ: {temp_path}")
                except Exception as e:
                    print(f"⚠️ Không xóa được cache: {e}")

            # --- BƯỚC 4: GIẾT FFmpeg CÒN SÓT ---
            try:
                p_mod = psutil
                if p_mod is None:
                    import psutil as p_mod
                current_process = p_mod.Process()
                children = current_process.children(recursive=True)
                for child in children:
                    if "ffmpeg" in child.name().lower():
                        print(f"🔪 Đang diệt tiến trình con: {child.name()}")
                        child.terminate()
            except Exception:
                pass

        except Exception as e:
            print(f"❌ Lỗi trong quá trình đóng: {e}")

        finally:
            print("✅ Đóng ứng dụng theo luồng an toàn")
            event.accept()
            QApplication.instance().quit()

    def moveEvent(self, event):
        """Kéo cửa sổ chính -> Sub, AI capsule & Subtitle Studio panel trôi bám theo"""
        super().moveEvent(event)
        if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
            self.ai_progress_bar.sync_overlay_geometry(restack=False)
        if (
            hasattr(self, "foryou_page")
            and hasattr(self, "content_stack")
            and self.content_stack.currentWidget() == self.foryou_page
            and getattr(self, "video_mode", "normal") == "normal"
        ):
            self.foryou_page.video_container.update_layout_execution()
        elif hasattr(self, 'sub_layer') and self.sub_layer.isVisible():
            if not self.sub_layer._user_moved:
                self.sub_layer.center_at_bottom()
            else:
                self.sub_layer._ensure_within_bounds_global()
        if hasattr(self, 'subsettings_panel') and self.subsettings_panel.isVisible():
            self._position_subsettings_panel()
            
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_sync_sidebar_geometry"):
            self._sync_sidebar_geometry()
        if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
            self.ai_progress_bar.sync_overlay_geometry()
            
        # ==============================================================
        # PHẦN 1: XỬ LÝ VIDEO & SUBTITLE (CHẠY NGAY LẬP TỨC)
        # ==============================================================
        video = getattr(self, "video_display", None)
        audio_stage = getattr(self, "audio_hifi_stage", None)
        sub = getattr(self, "sub_layer", None)
        stage_visible = bool(
            (video and video.isVisible())
            or (getattr(self, "_audio_only_subtitles_enabled", False) and audio_stage and audio_stage.isVisible())
        )

        if stage_visible:
            # 1. Giữ SubtitleLayer gọn nhẹ đúng kích thước chữ/stage, căn vị trí nổi trên video/audio stage
            if sub:
                if getattr(sub, '_song_stage_size', None) is None:
                    sub.adjustSize()
                sub.recalc_position()
                sub.raise_()

            # 2. Đảm bảo UI controls luôn nằm trên cùng
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
                self.ai_progress_bar.sync_overlay_geometry()
            if hasattr(self, "playback_bar"):
                self.playback_bar.raise_()
            if hasattr(self, "subsettings_panel"):
                self.subsettings_panel.raise_()

            self.sync_subtitle_margin()

        else:
            # Nếu không hiện video hay audio stage thì ẩn sub đi
            if sub:
                sub.hide()

        if hasattr(self, "subsettings_panel") and self.subsettings_panel.isVisible():
            self._position_subsettings_panel()
            self.subsettings_panel.raise_()

        if hasattr(self, 'foryou_page') and self.content_stack.currentWidget() == self.foryou_page:
            if stage_visible and sub:
                if getattr(sub, '_song_stage_size', None) is None:
                    sub.adjustSize()
                sub.recalc_position()
                    
        # ==============================================================
        # PHẦN 2: XỬ LÝ GRID DANH SÁCH (CHẠY TRỄ / DEBOUNCE)
        # ==============================================================
        if hasattr(self, 'grid_widgets') and self.grid_widgets:
            # Tái sử dụng 1 QTimer(self) duy nhất để không tạo rác đối tượng khi kéo cửa sổ
            timer = getattr(self, 'resize_timer', None)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self.refresh_grid)
                self.resize_timer = timer
            timer.start(200)

    def update_song_display(self):
        """Cắt chữ thông minh dựa trên kích thước thực tế của vùng hiển thị"""
        # 1. Kiểm tra an toàn trước khi xử lý
        if not hasattr(self, "lbl_title") or not hasattr(self, "info_area"):
            return

        # 2. Lấy không gian thực tế mà label có thể chiếm dụng
        # Ta dùng width của info_area làm mốc chuẩn
        available_width = self.info_area.width() - 20 # Trừ 20px padding
        
        # Đảm bảo chiều rộng không bị âm (gây lỗi Qt)
        available_width = max(available_width, 50) 

        # 3. Thực hiện elide (cắt chữ có dấu ...)
        metrics_title = self.lbl_title.fontMetrics()
        elided_title = metrics_title.elidedText(
            self.current_title, Qt.TextElideMode.ElideRight, available_width
        )
        self.lbl_title.setText(elided_title)

        metrics_artist = self.lbl_artist.fontMetrics()
        elided_artist = metrics_artist.elidedText(
            self.current_artist, Qt.TextElideMode.ElideRight, available_width
        )
        self.lbl_artist.setText(elided_artist)

        # 4. Tooltip (Quan trọng!) 
        # Vì chữ bị cắt, nên set tooltip để người dùng di chuột vào vẫn đọc được hết
        self.lbl_title.setToolTip(self.current_title)
        self.lbl_artist.setToolTip(self.current_artist)
    
    # --- UI INIT ---
    def init_ui(self):
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.root_layout = QVBoxLayout(self.central_widget)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(0)

        # Vùng chứa chính (Browser + Video Large)
        self.main_area = QWidget()
        self.main_area_layout = QGridLayout(self.main_area)
        self.main_area_layout.setContentsMargins(0, 0, 0, 0)
        
        # --- SETUP BROWSER (Sidebar + Vùng nội dung) ---
        self.browser_widget = QWidget()
        self.browser_layout = QHBoxLayout(self.browser_widget)
        self.browser_layout.setContentsMargins(0, 0, 0, 0)
        
        # ===============================================================
        # 1. SETUP SIDEBAR CONTAINER (Cột Trái: mặc định thu gọn 70px, rê chuột mở đè 160px, bấm ☰ để ghim)
        # ===============================================================
        self._nav_pinned = False
        self._nav_expanded = False
        self._nav_hover_suppressed = False
        self._nav_sync_slot_with_anim = False
        self._nav_show_cursor_pos = None

        self._nav_hover_open_timer = QTimer(self)
        self._nav_hover_open_timer.setSingleShot(True)
        self._nav_hover_open_timer.timeout.connect(self._on_nav_hover_open_timeout)

        self._nav_hover_close_timer = QTimer(self)
        self._nav_hover_close_timer.setSingleShot(True)
        self._nav_hover_close_timer.timeout.connect(self._on_nav_hover_close_timeout)

        # Khung đệm 70px cố định trong browser_layout giúp hover-expand 160px trượt đè lên trang không đẩy lưới/video
        self._sidebar_rail_slot = QWidget(self.browser_widget)
        self._sidebar_rail_slot.setFixedWidth(70)
        self._sidebar_rail_slot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.sidebar_container = QWidget(self.browser_widget)
        self.sidebar_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.sidebar_container.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.sidebar_container.setFixedWidth(70)
        self.sidebar_container.setObjectName("navigationRail")
        self.sidebar_container.setProperty("overlayExpanded", False)

        self.sidebar_layout = QVBoxLayout(self.sidebar_container)
        self.sidebar_layout.setContentsMargins(0, 10, 0, 0)
        self.sidebar_layout.setSpacing(5)

        # A. Nút 3 gạch (Menu / Ghim thanh bên)
        self.btn_menu = QPushButton()
        self.btn_menu.setObjectName("navMenuPinBtn")
        self.btn_menu.setFixedSize(36, 36)
        self.btn_menu.setCursor(Qt.PointingHandCursor)
        self.btn_menu.setProperty("pinned", False)
        self.btn_menu.setToolTip("")
        self.btn_menu.setStyleSheet(ICON_BUTTON_STYLE)
        button_icon(self.btn_menu, "menu", "Ghim mở cố định thanh bên", set_tooltip=False)
        # KẾT NỐI ANIMATION TẠI ĐÂY
        self.btn_menu.clicked.connect(self.toggle_nav_animation)

        # B. Sidebar Custom (Load từ file sidebar.py)
        self.sidebar = Sidebar()
        self.sidebar.add_menu_items([
            "🏠 Trang chủ",
            "🎶 For You",
            "📚 Thư viện",
            "❤️ Bộ sưu tập",
            "🕒 Lịch sử",
            "💾 Download",
            "🌐 YouTube",
            "⚙️ Tùy chỉnh",
        ])
        self.sidebar.set_mini_mode()

        # Vùng brand có chiều cao cố định 48px để các icon menu giữ nguyên trục Y khi hover mở/thu (không nhảy nút dưới con trỏ)
        self._brand_slot = QWidget(self.sidebar_container)
        self._brand_slot.setFixedHeight(48)
        brand_slot_lay = QVBoxLayout(self._brand_slot)
        brand_slot_lay.setContentsMargins(0, 0, 0, 0)
        brand_slot_lay.setSpacing(0)

        self.brand_label = QLabel("BoTube")
        self.brand_label.setMinimumWidth(0)
        self.brand_label.setStyleSheet("color: #EDF3FA; font-size: 23px; font-weight: 700; padding: 0 18px;")
        self.brand_label.hide()

        self._brand_divider = QFrame()
        self._brand_divider.setFixedSize(26, 2)
        self._brand_divider.setStyleSheet("background: #243244; border: none; border-radius: 1px;")

        brand_slot_lay.addStretch(1)
        brand_slot_lay.addWidget(self.brand_label)
        brand_slot_lay.addWidget(self._brand_divider, alignment=Qt.AlignmentFlag.AlignHCenter)
        brand_slot_lay.addStretch(1)

        # Add vào Container
        self.sidebar_layout.addWidget(self.btn_menu, alignment=Qt.AlignHCenter)
        self.sidebar_layout.addWidget(self._brand_slot)
        self.sidebar_layout.addWidget(self.sidebar)
        
        # 2. Content Stack (Giữ nguyên index 0..4 để tương thích tuyệt đối, thêm 5: Bộ sưu tập & 6: Lịch sử)
        self.content_stack = QStackedWidget()
        self.home_page = HomePage()
        self.foryou_page = ForYouPage()
        self.library_page = LibraryPage()
        self.download_page = DownloadPage()
        self.download_page.download_started_signal.connect(self.pause_refresh)
        self.download_page.manual_refresh_signal.connect(self.resume_refresh)
        self.settings_page = SettingsPage()
        self.collections_page = PlaylistsPage(
            store=self.user_collections,
            media_library=self.media_library,
            all_items_provider=lambda: list(self.all_media_items),
            notify_callback=self._show_status,
        )
        self.history_page = HistoryPage(
            store=self.user_collections,
            media_library=self.media_library,
            notify_callback=self._show_status,
        )
        self.youtube_online_page = YouTubeOnlinePage(
            profile_provider=lambda: getattr(getattr(self, "audio_effects", None), "profile", None),
            audio_panel_opener=self._open_audio_panel_for_youtube_online,
            sub_settings_opener=self._open_sub_settings_for_youtube_online,
            sub_style_provider=lambda: dict(getattr(self, "config", {}) or {}),
            on_before_exclusive=self._yt_before_exclusive,
            on_after_exclusive=self._yt_after_exclusive,
        )
        self.youtube_online_page.playback_starting.connect(self._pause_offline_for_youtube_online)
        self.youtube_online_page.media_state_changed.connect(self._on_youtube_media_state_changed)
        if hasattr(self.youtube_online_page, "player") and hasattr(self.youtube_online_page.player, "position_changed"):
            self.youtube_online_page.player.position_changed.connect(self._on_playback_position_for_mixer)
        self.youtube_online_page.download_requested.connect(self._queue_download_from_youtube_online)
        self.youtube_online_page.back_to_botube_requested.connect(self._return_from_youtube_online)
        self.youtube_online_page.status_message.connect(self._show_status)
        self.content_stack.addWidget(self.home_page)           # Index 0
        self.content_stack.addWidget(self.foryou_page)         # Index 1
        self.content_stack.addWidget(self.library_page)        # Index 2
        self.content_stack.addWidget(self.download_page)       # Index 3
        self.content_stack.addWidget(self.settings_page)       # Index 4
        self.content_stack.addWidget(self.collections_page)    # Index 5
        self.content_stack.addWidget(self.history_page)        # Index 6
        self.content_stack.addWidget(self.youtube_online_page) # Index 7

        # 3. Tạo Vỏ bọc (Toolbar + Stack)
        self.content_ctrl = ContentController(self)
        self.init_grid_page() 
        
        # Ráp khung đệm Sidebar và Vỏ bọc vào Browser; đặt sidebar_container nổi đè bên trái để hover không đẩy lưới
        self.browser_layout.addWidget(self._sidebar_rail_slot)
        self.browser_layout.addWidget(self.grid_main_page, 1)
        self.browser_widget.installEventFilter(self)
        self.sidebar_container.installEventFilter(self)
        self.sidebar_container.raise_()
        self._sync_sidebar_geometry()
        self.foryou_page.playlist_item_clicked.connect(self.on_playlist_item_clicked)
        self.collections_page.play_requested.connect(self._play_from_collection)
        self.collections_page.folders_scan_requested.connect(self.load_folders_content)
        self.history_page.play_requested.connect(self._play_from_collection)
        self.history_page.resume_requested.connect(self._resume_last_played)
        # --- SETUP VIDEO LARGE ---
        self.video_container = QFrame()
        self.video_container.setStyleSheet("background-color: black;")
        self.video_main_layout = QGridLayout(self.video_container)
        self.video_main_layout.setContentsMargins(0, 0, 0, 0)
        self.video_container.hide() 
        if self.video_display:
            self.video_main_layout.addWidget(self.video_display, 0, 0)

        from ui.audio_hifi_stage import AudioHiFiStage
        self.audio_hifi_stage = AudioHiFiStage(self.video_container)
        self.audio_hifi_stage.hide()
        self.audio_hifi_stage.clicked.connect(self._toggle_stage_controls)
        self.audio_hifi_stage.double_clicked.connect(self.toggle_fullscreen)
        self.audio_hifi_stage.installEventFilter(self)
        self.video_main_layout.addWidget(self.audio_hifi_stage, 0, 0)

        # Đè Browser và Video Large lên nhau
        self.main_area_layout.addWidget(self.browser_widget, 0, 0)
        self.main_area_layout.addWidget(self.video_container, 0, 0)

        # Thêm Main Area & Playback Bar vào Root; thanh tiến trình AI gắn dạng lớp nổi trượt sát mép trên PlaybackBar (0px đẩy khung)
        self.root_layout.addWidget(self.main_area)
        self.root_layout.addWidget(self.playback_bar)
        self.ai_progress_bar.attach_overlay_anchor(self.central_widget, self.playback_bar)

        self._overlay_input_guard = OverlayInputGuard(self, self.sub_layer, (
            self.playback_bar, self.ai_progress_bar, self.sidebar_container, self.vol_popup,
            self.subsettings_panel, self.playback_bar.info_popup,
        ))

        # --- KẾT NỐI TÍN HIỆU ---
        self.sidebar.itemClicked.connect(self.handle_sidebar_click)

    #(thanh điều phối ở trên: mở thư mục và tìm kiếm ,...)
    def init_grid_page(self):
        # Tạo widget đại diện cho toàn bộ vùng bên phải
        self.grid_main_page = QWidget()
        layout = QVBoxLayout(self.grid_main_page)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(18)

        # --- 1. TẠO VỎ BỌC CHO TOOLBAR ---
        self.top_toolbar_container = QWidget() # Đây là cái "công tắc" để ẩn/hiện
        toolbar_layout = QHBoxLayout(self.top_toolbar_container)
        toolbar_layout.setContentsMargins(0, 0, 10, 0)
        
        # A. Nút Mở Thư Mục
        self.btn_folder = QPushButton("Mở thư mục video")
        button_icon(self.btn_folder, "folder-open", "Mở thư mục video", icon_only=False)
        self.btn_folder.setFixedSize(200, 40)
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_folder.clicked.connect(self.choose_folder)
        
        # B. Thanh Tìm Kiếm + Bộ lọc & Sắp xếp Thư viện gọn gàng
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Tìm kiếm video...")
        self.search_input.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search_input.setMinimumWidth(160)
        self.search_input.setMaximumWidth(280)
        self.search_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search_input.setFixedHeight(40)
        self.search_input.textChanged.connect(self.filter_grid)

        _combo_qss = (
            "QComboBox { background: #151C26; color: #DCE6F2; border: 1px solid rgba(255,255,255,0.12); "
            "border-radius: 10px; padding: 4px 10px; font-size: 12px; font-weight: 600; }"
            "QComboBox:hover { border-color: rgba(119,224,190,0.48); color: #FFFFFF; }"
            "QComboBox::drop-down { border: none; width: 20px; }"
            "QComboBox QAbstractItemView { background: #141923; color: #EDF3FA; "
            "selection-background-color: rgba(119,224,190,0.22); border: 1px solid rgba(255,255,255,0.14); }"
        )
        from ui.wheel_guard import install_wheel_guard
        self.combo_lib_type = QComboBox()
        self.combo_lib_type.setObjectName("libTypeFilterCombo")
        self.combo_lib_type.setFixedHeight(38)
        self.combo_lib_type.setMinimumWidth(96)
        self.combo_lib_type.setStyleSheet(_combo_qss)
        self.combo_lib_type.addItem("Tất cả", "all")
        self.combo_lib_type.addItem("Video", "video")
        self.combo_lib_type.addItem("Âm thanh", "audio")
        install_wheel_guard(self.combo_lib_type)
        self.combo_lib_type.currentIndexChanged.connect(self._on_library_view_filter_changed)

        self.combo_lib_sort = QComboBox()
        self.combo_lib_sort.setObjectName("libSortCombo")
        self.combo_lib_sort.setFixedHeight(38)
        self.combo_lib_sort.setMinimumWidth(122)
        self.combo_lib_sort.setStyleSheet(_combo_qss)
        self.combo_lib_sort.addItem("Mặc định", "default")
        self.combo_lib_sort.addItem("Tên A–Z", "name_asc")
        self.combo_lib_sort.addItem("Mới thêm", "newest")
        self.combo_lib_sort.addItem("Thời lượng", "duration_desc")
        install_wheel_guard(self.combo_lib_sort)
        self.combo_lib_sort.currentIndexChanged.connect(self._on_library_view_filter_changed)

        toolbar_layout.addWidget(self.btn_folder)
        toolbar_layout.addStretch()
        toolbar_layout.addWidget(self.combo_lib_type)
        toolbar_layout.addWidget(self.combo_lib_sort)
        toolbar_layout.addWidget(self.search_input)

        # --- 2. RÁP VÀO LAYOUT ---
        layout.addWidget(self.top_toolbar_container)
        layout.addWidget(self.content_stack)
        
    # --- SIGNALS & SLOTS ---
    def _connect_signals(self):
        player = self.media_player.player
        player.playbackStateChanged.connect(self.update_ui_state)
        player.playbackStateChanged.connect(self._sync_subtitle_clock_state)
        player.playbackStateChanged.connect(self._on_offline_playback_state_for_mixer)
        player.positionChanged.connect(self.on_position_changed)
        player.durationChanged.connect(self.update_slider_range)
        player.mediaStatusChanged.connect(self.handle_media_status_wrapper)
        #player.mediaStatusChanged.connect(self.handle_media_status)
        
        self.playback_bar.btn_vol.clicked.connect(self.show_volume_popup)
        self.playback_bar.btn_play.clicked.connect(self.toggle_play_pause)
        self.playback_bar.btn_next.clicked.connect(self.play_next)
        self.playback_bar.btn_prev.clicked.connect(self.play_previous)
        self.playback_bar.btn_fs.clicked.connect(self.toggle_fullscreen)
        self.playback_bar.reload_clicked.connect(self.action_reload_current_video)
        self.foryou_page.shuffle_req_signal.connect(self.toggle_global_shuffle)
        self.foryou_page.repeat_toggled.connect(self._on_foryou_repeat_toggled)
        self.playback_bar.shuffle_clicked.connect(self.toggle_global_shuffle)
        self.playback_bar.repeat_cycle_requested.connect(self.cycle_repeat_mode)
        self.playback_bar.favorite_toggled.connect(self.toggle_current_favorite)
        self.playback_bar.add_to_playlist_clicked.connect(self.open_current_add_to_playlist_menu)
        player.durationChanged.connect(self._apply_pending_resume_seek)
        player.playbackStateChanged.connect(self._apply_pending_resume_seek)
        player.seekableChanged.connect(self._apply_pending_resume_seek)
        
        # 1. Khi đang kéo -> Cập nhật video liên tục
        self.playback_bar.time_slider.sliderMoved.connect(self.on_seek_move)
        # 2. Khi thả chuột -> Chốt vị trí (Fix lỗi đôi khi bị giật lại)
        self.playback_bar.time_slider.sliderReleased.connect(self.on_seek_release)
        
        if hasattr(self, 'mini_player'):
            self.mini_player.play_req.connect(self.toggle_play_pause)
            self.mini_player.next_req.connect(self.play_next)
            self.mini_player.prev_req.connect(self.play_previous)
            self.mini_player.restore_req.connect(self.switch_to_normal_mode)
            self.mini_player.focus_changed.connect(self.on_mini_player_focus_changed)
        # dynamic island button on playback bar
        if hasattr(self.playback_bar, 'dynamic_island_clicked'):
            self.playback_bar.dynamic_island_clicked.connect(self.switch_to_mini_mode)
            
    # --- CÁC HÀM PLAYER LOGIC ---
    # Bù trễ thị giác mắt người + nhịp mở fade/VFX chuẩn app nhạc thương mại:
    # - Đọc câu bình thường: +120ms (cân bằng giữa 85ms và 165ms; cộng 50ms lead ASR = ~170ms vừa khít nhịp hát)
    # - Word Karaoke từng chữ: +85ms (bám sát miệng ca sĩ theo từng âm tiết)
    SUBTITLE_PERCEPTUAL_LEAD_MS = 120
    SUBTITLE_KARAOKE_LEAD_MS = 85

    def authoritative_subtitle_position_ms(self) -> int:
        """Return the real audible playback clock (+120ms normal / +85ms word-karaoke visual lead while playing)."""
        pb = getattr(self, 'playback_bar', None)
        slider = getattr(pb, 'time_slider', None) if pb is not None else None
        if slider is not None and slider.isSliderDown():
            return int(slider.value())
        player = getattr(getattr(self, 'media_player', None), 'player', None)
        fx = getattr(self, 'audio_effects', None)
        raw_ms = None
        stream_playing = False
        if fx is not None:
            seek_timer = getattr(fx, '_seek_timer', None)
            if seek_timer is not None and seek_timer.isActive():
                return int(player.position()) if player is not None else 0
            stream = getattr(fx, 'stream', None)
            use_stream = getattr(fx, '_use_stream_engine', None)
            if stream is not None and callable(use_stream) and use_stream():
                if stream.is_active():
                    raw_ms = int(stream.position_ms())
                    stream_playing = True
                else:
                    st = stream.status_info()
                    if st.get('active') and not st.get('paused'):
                        raw_ms = int(stream.position_ms())
                        stream_playing = True
        if raw_ms is None:
            raw_ms = int(player.position()) if player is not None else 0

        qt_playing = bool(player is not None and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        if stream_playing or qt_playing:
            custom_lead = getattr(self, '_subtitle_perceptual_lead_ms', None)
            if custom_lead is not None:
                lead = int(custom_lead)
            else:
                sub_layer = getattr(self, 'sub_layer', None)
                karaoke_on = bool(sub_layer is not None and getattr(sub_layer, 'word_karaoke_enabled', False))
                lead = self.SUBTITLE_KARAOKE_LEAD_MS if karaoke_on else self.SUBTITLE_PERCEPTUAL_LEAD_MS
            if lead > 0:
                rate = 1.0
                if player is not None:
                    try:
                        rate = max(0.5, min(2.0, float(player.playbackRate())))
                    except Exception:
                        rate = 1.0
                advanced = raw_ms + int(round(lead * rate))
                dur = int(player.duration()) if player is not None else 0
                return min(dur, advanced) if dur > 0 else advanced
        return raw_ms

    def _on_player_position_for_sub(self, pos_ms: int):
        sub = getattr(self, 'sub_layer', None)
        if sub is None:
            return
        player = getattr(getattr(self, 'media_player', None), 'player', None)
        if player is not None and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            timer = getattr(self, '_sub_clock_timer', None)
            if sub.enable_render and sub.mode != SubtitleMode.OFF and sub.subtitles:
                if timer is not None and not timer.isActive():
                    timer.start()
                sub.update_position(self.authoritative_subtitle_position_ms())
            else:
                if timer is not None and timer.isActive():
                    timer.stop()
                sub._current_ms_cache = int(pos_ms)
        else:
            sub.update_position(int(pos_ms))

    def _sync_subtitle_clock_state(self, state):
        timer = getattr(self, '_sub_clock_timer', None)
        if timer is None:
            return
        sub = getattr(self, 'sub_layer', None)
        has_active_subs = bool(
            sub is not None and sub.enable_render and sub.mode != SubtitleMode.OFF and sub.subtitles
        )
        if state == QMediaPlayer.PlaybackState.PlayingState and has_active_subs:
            if not timer.isActive():
                timer.start()
        else:
            if timer.isActive():
                timer.stop()

    def _rearm_subtitle_clock(self):
        player = getattr(getattr(self, 'media_player', None), 'player', None)
        if player is not None:
            self._sync_subtitle_clock_state(player.playbackState())

    def _tick_subtitle_clock(self):
        sub = getattr(self, 'sub_layer', None)
        if sub is None or not sub.enable_render or sub.mode == SubtitleMode.OFF or not sub.subtitles:
            timer = getattr(self, '_sub_clock_timer', None)
            if timer is not None and timer.isActive():
                timer.stop()
            return
        player = getattr(getattr(self, 'media_player', None), 'player', None)
        if player is None or player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            timer = getattr(self, '_sub_clock_timer', None)
            if timer is not None and timer.isActive():
                timer.stop()
            return
        sub.update_position(self.authoritative_subtitle_position_ms())

    def _on_ai_cancel_clicked(self):
        ctrl = getattr(self, 'app_controller', None)
        if ctrl is not None and hasattr(ctrl, 'cancel_current_job'):
            ctrl.cancel_current_job(show_notice=True)

    def _on_ai_bar_visibility_changed(self, _visible: bool):
        if hasattr(self, 'sync_subtitle_margin'):
            QTimer.singleShot(0, self, self.sync_subtitle_margin)

    def handle_media_status(self, status):
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._apply_pending_resume_seek()
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if getattr(self, "_in_track_switch", False):
                return
            if time.monotonic() < float(getattr(self, "_track_switch_guard_until", 0.0) or 0.0):
                return
            player = getattr(getattr(self, "media_player", None), "player", None)
            if player is not None and player.playbackState() == QMediaPlayer.PlaybackState.PausedState:
                return
            rep = str(getattr(self, "_repeat_mode", "off") or "off")
            if rep == "one" and getattr(self, "current_media_item", None) is not None:
                self._replay_current_media_item()
                return
            if rep == "off" and getattr(self, "active_playlist", None):
                try:
                    cur = getattr(self, "current_media_item", None)
                    cur_id = getattr(cur, "id", None)
                    cur_idx = next(
                        (i for i, it in enumerate(self.active_playlist) if it is cur or (cur_id and getattr(it, "id", None) == cur_id)),
                        -1,
                    )
                    if cur_idx >= 0 and cur_idx + 1 >= len(self.active_playlist):
                        if player is not None:
                            player.setPosition(0)
                            player.pause()
                        self.update_ui_state(QMediaPlayer.PlaybackState.PausedState)
                        self.sync_mini_player_state()
                        return
                except Exception:
                    pass
            self.play_next()

    def set_repeat_mode(self, mode: str, *, persist: bool = True):
        m = str(mode or "off").strip().lower()
        if m not in ("off", "all", "one"):
            m = "off"
        self._repeat_mode = m
        if hasattr(self, "playback_bar") and hasattr(self.playback_bar, "set_repeat_visual"):
            self.playback_bar.set_repeat_visual(m)
        if hasattr(self, "foryou_page") and hasattr(self.foryou_page, "set_repeat_mode_visual"):
            self.foryou_page.set_repeat_mode_visual(m)
        if persist and hasattr(self, "settings_page") and hasattr(self.settings_page, "settings"):
            try:
                self.settings_page.settings.setValue("offline_repeat_mode", m)
            except Exception:
                pass

    def cycle_repeat_mode(self):
        order = ("off", "all", "one")
        cur = str(getattr(self, "_repeat_mode", "off") or "off")
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "all"
        self.set_repeat_mode(nxt, persist=True)
        from ui.i18n import tr_pair
        labels = {
            "off": tr_pair("🔁 Lặp lại: Tắt", "🔁 Repeat: Off"),
            "all": tr_pair("🔁 Lặp danh sách phát", "🔁 Repeat: Playlist"),
            "one": tr_pair("🔂 Lặp lại 1 bài hiện tại", "🔂 Repeat: One Track"),
        }
        self._show_status(labels.get(nxt, ""))

    def _on_foryou_repeat_toggled(self, _enabled: bool):
        self.cycle_repeat_mode()

    def _replay_current_media_item(self):
        player = getattr(getattr(self, "media_player", None), "player", None)
        if player is None:
            return
        self._last_listen_pos_ms = 0
        player.setPosition(0)
        player.play()
        fx = getattr(self, "audio_effects", None)
        if fx is not None and hasattr(fx, "sync_resume_position"):
            try:
                fx.sync_resume_position(0)
            except Exception:
                pass
        self.sync_mini_player_state()

    def toggle_offline_mute(self):
        out = getattr(self, "audio_output", None)
        if out is None:
            return
        muted = not bool(out.isMuted())
        self._offline_user_muted = muted
        out.setMuted(muted)
        vol = 0.0 if muted else (self.audio_effects.volume() if hasattr(self, "audio_effects") else out.volume())
        if hasattr(self, "playback_bar"):
            self.playback_bar.update_volume_icon(vol)
        from ui.i18n import tr_pair
        self._show_status(
            tr_pair("🔇 Đã tắt tiếng", "🔇 Muted")
            if muted
            else tr_pair(f"🔊 Đã bật tiếng ({int(round(vol * 100))}%)", f"🔊 Unmuted ({int(round(vol * 100))}%)")
        )

    def _spacebar_toggle_play_pause(self):
        if self._is_text_input_focused():
            return
        self.toggle_play_pause()

    def _retranslate_offline_chrome(self, lang: str | None = None):
        from ui.i18n import get_language, tr_pair
        lg = get_language() if lang is None else lang
        if hasattr(self, "combo_lib_type"):
            self.combo_lib_type.setItemText(0, tr_pair("Tất cả", "All", lg))
            self.combo_lib_type.setItemText(1, tr_pair("Video", "Video", lg))
            self.combo_lib_type.setItemText(2, tr_pair("Âm thanh", "Audio", lg))
            self.combo_lib_type.setToolTip(tr_pair("Lọc nhanh theo định dạng", "Filter by media type", lg))
        if hasattr(self, "combo_lib_sort"):
            self.combo_lib_sort.setItemText(0, tr_pair("Mặc định", "Default", lg))
            self.combo_lib_sort.setItemText(1, tr_pair("Tên A–Z", "Name A–Z", lg))
            self.combo_lib_sort.setItemText(2, tr_pair("Mới thêm", "Newest", lg))
            self.combo_lib_sort.setItemText(3, tr_pair("Thời lượng", "Duration", lg))
            self.combo_lib_sort.setToolTip(tr_pair("Sắp xếp thư viện", "Sort library", lg))
        if hasattr(self, "playback_bar") and hasattr(self.playback_bar, "retranslate_ui"):
            self.playback_bar.retranslate_ui(lg)
        if hasattr(self, "foryou_page") and hasattr(self.foryou_page, "set_repeat_mode_visual"):
            self.foryou_page.set_repeat_mode_visual(getattr(self, "_repeat_mode", "off"), lg)
        if hasattr(self, "audio_hifi_stage") and hasattr(self.audio_hifi_stage, "retranslate_ui"):
            self.audio_hifi_stage.retranslate_ui(lg)
        if hasattr(self, "ai_progress_bar") and hasattr(self.ai_progress_bar, "retranslate_ui"):
            self.ai_progress_bar.retranslate_ui(lg)
        if hasattr(self, "audio_effects"):
            if hasattr(self.audio_effects, "_update_button"):
                self.audio_effects._update_button()
            if hasattr(self.audio_effects, "_update_signal_path"):
                self.audio_effects._update_signal_path()
        if hasattr(self, "_update_nav_pin_visual"):
            self._update_nav_pin_visual(lg)
        lib_page = getattr(self, "library_page", None)
        lib_virtual = getattr(lib_page, "_library_grid_view", None) if lib_page is not None else None
        if lib_virtual is not None and hasattr(lib_virtual, "retranslate_ui"):
            lib_virtual.retranslate_ui(lg)
        home_page = getattr(self, "home_page", None)
        if home_page is not None and hasattr(home_page, "grid_container"):
            for card in home_page.grid_container.findChildren(MediaCard):
                if hasattr(card, "retranslate_ui"):
                    card.retranslate_ui(lg)

    def _apply_home_grid_view(self, query_text: str | None = None):
        """Unified Home QGridLayout search + media-type filter + sort + resize reflow + empty state."""
        current_page = self.content_stack.currentWidget() if hasattr(self, "content_stack") else None
        lib_page = getattr(self, "library_page", None)
        if current_page is None or current_page is lib_page or not hasattr(current_page, "grid_layout"):
            return
        from ui.library_grid_view import _is_audio_media
        layout = current_page.grid_layout
        mtype = str(self.combo_lib_type.currentData() or "all") if hasattr(self, "combo_lib_type") else "all"
        smode = str(self.combo_lib_sort.currentData() or "default") if hasattr(self, "combo_lib_sort") else "default"
        q = (self.search_input.text() if query_text is None and hasattr(self, "search_input") else (query_text or "")).lower().strip()

        base_cards = []
        for c in getattr(self, "_home_cards_order", []):
            try:
                if c is not None and c.parent() is current_page.grid_container:
                    base_cards.append(c)
            except RuntimeError:
                pass
        if not base_cards:
            for i in range(layout.count()):
                w = layout.itemAt(i).widget()
                if w is not None and (hasattr(w, "media_item") or hasattr(w, "metadata")):
                    base_cards.append(w)
            self._home_cards_order = list(base_cards)

        matched = []
        for card in base_cards:
            it = getattr(card, "media_item", None) or getattr(card, "metadata", None)
            if it is None:
                continue
            is_aud = _is_audio_media(it)
            type_ok = (mtype == "all") or (mtype == "audio" and is_aud) or (mtype == "video" and not is_aud)
            title = str(getattr(it, "title", "") or "").lower()
            artist = str(getattr(it, "artist", "") or "").lower()
            title_ok = (not q) or (q in title) or (q in artist)
            if type_ok and title_ok:
                card.show()
                matched.append(card)
            else:
                card.hide()

        if smode == "name_asc":
            matched.sort(key=lambda c: str(getattr(getattr(c, "media_item", None) or getattr(c, "metadata", None), "title", "") or "").lower())
        elif smode == "newest":
            matched.sort(key=lambda c: float(getattr(getattr(c, "media_item", None) or getattr(c, "metadata", None), "mtime", 0.0) or 0.0), reverse=True)
        elif smode == "duration_desc":
            matched.sort(key=lambda c: float(getattr(getattr(c, "media_item", None) or getattr(c, "metadata", None), "duration", 0.0) or 0.0), reverse=True)

        empty_lbl = getattr(current_page, "_home_empty_label", None)
        if not matched:
            try:
                alive = empty_lbl is not None and empty_lbl.parent() is current_page.grid_container
            except RuntimeError:
                alive = False
            if not alive:
                empty_lbl = QLabel(current_page.grid_container)
                empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                empty_lbl.setWordWrap(True)
                empty_lbl.setStyleSheet("QLabel { color: #8FA2B7; font-size: 14px; font-weight: 500; background: transparent; border: none; padding: 28px; }")
                current_page._home_empty_label = empty_lbl
            from ui.i18n import tr_pair
            if base_cards and (q or mtype != "all"):
                empty_lbl.setText(tr_pair("Không tìm thấy bài hát/video phù hợp với bộ lọc hiện tại.", "No matching media files found for the current filter."))
            else:
                empty_lbl.setText(tr_pair("Chưa có tệp media nào — bấm “Mở thư mục” phía trên để bắt đầu.", "No media files yet — click “Open Folder” above to get started."))
            layout.addWidget(empty_lbl, 0, 0)
            empty_lbl.show()
            return
        if empty_lbl is not None:
            try:
                if empty_lbl.isVisible():
                    empty_lbl.hide()
            except RuntimeError:
                current_page._home_empty_label = None

        current_page.grid_container.setUpdatesEnabled(False)
        try:
            v_width = current_page.scroll_area.viewport().width()
            if v_width < 100:
                v_width = max(320, self.width() - 250)
            cols = max(1, v_width // 230)
            current_page._last_cols = cols
            for c_idx in range(layout.columnCount()):
                layout.setColumnStretch(c_idx, 0)
            for idx, card in enumerate(matched):
                r, c = divmod(idx, cols)
                layout.addWidget(card, r, c)
            for c_idx in range(cols):
                layout.setColumnStretch(c_idx, 1)
        finally:
            current_page.grid_container.setUpdatesEnabled(True)

    def _on_library_view_filter_changed(self, *_args):
        mtype = str(self.combo_lib_type.currentData() or "all") if hasattr(self, "combo_lib_type") else "all"
        smode = str(self.combo_lib_sort.currentData() or "default") if hasattr(self, "combo_lib_sort") else "default"
        lib_page = getattr(self, "library_page", None)
        virtual = getattr(lib_page, "_library_grid_view", None) if lib_page is not None else None
        if virtual is not None:
            virtual.set_view_filters(sort_mode=smode, media_type=mtype)
        self._apply_home_grid_view()

    def dragEnterEvent(self, event):
        if self._is_on_youtube_online_tab():
            event.ignore()
            return
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            from core.media_library import SUPPORTED_EXTS
            for url in mime.urls():
                if url.isLocalFile():
                    local = url.toLocalFile()
                    if os.path.isdir(local) or os.path.splitext(local)[1].lower() in SUPPORTED_EXTS:
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event):
        if self._is_on_youtube_online_tab():
            event.ignore()
            return
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        local_paths = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
        if self.open_external_paths(local_paths, bring_to_front=False, source="drop"):
            event.acceptProposedAction()
        else:
            event.ignore()

    def _bring_to_front_from_ipc(self):
        """Restore and focus BoTube cleanly when activated by a second instance."""
        if getattr(self, "is_mini_mode", False) and hasattr(self, "switch_to_normal_mode"):
            try:
                self.switch_to_normal_mode()
            except Exception:
                pass
        if self.isMinimized():
            if getattr(self, "_pre_fs_was_maximized", False):
                self.showMaximized()
            else:
                self.showNormal()
        elif not self.isVisible():
            self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def open_external_paths(self, paths: list[str], *, bring_to_front: bool = False, source: str = "open") -> bool:
        """Open dropped or CLI/IPC-forwarded folders or supported media files."""
        if bring_to_front:
            self._bring_to_front_from_ipc()

        from pathlib import Path as _Path
        from core.media_library import MediaMetadata, SUPPORTED_EXTS

        folders: list[str] = []
        media_files: list[str] = []
        for raw in paths or []:
            local = str(raw or "").strip()
            if not local:
                continue
            if os.path.isdir(local):
                folders.append(local)
            elif os.path.isfile(local) and os.path.splitext(local)[1].lower() in SUPPORTED_EXTS:
                media_files.append(local)

        if not folders and not media_files:
            return False

        # If currently on YouTube Online tab and user opens a local file/folder via Explorer/IPC, leave YouTube tab cleanly
        if self._is_on_youtube_online_tab():
            try:
                home_row = self.sidebar.row_for_page("home") if hasattr(self, "sidebar") else 0
                if home_row >= 0 and self.sidebar.item(home_row) is not None:
                    self.sidebar.setCurrentRow(home_row)
                    self.handle_sidebar_click(self.sidebar.item(home_row))
            except Exception:
                pass

        if folders:
            first_dir = folders[0]
            ConfigManager.save_last_folder(first_dir)
            if hasattr(self, "user_collections"):
                for fdir in folders:
                    self.user_collections.add_folder(fdir)
                all_folders = self.user_collections.get_folders()
                self.load_folders_content(all_folders if len(all_folders) > 1 else [first_dir])
            else:
                self.load_folder_content(first_dir)
            from ui.i18n import tr_pair
            self._show_status(tr_pair(f"📂 Đã nạp thư mục: {_Path(first_dir).name}", f"📂 Loaded folder: {_Path(first_dir).name}"))
            return True

        items_by_path = {
            os.path.normcase(os.path.abspath(getattr(it, "path", "") or "")): it
            for it in getattr(getattr(self, "media_library", None), "items", {}).values()
        }
        opened_items: list[MediaMetadata] = []
        for fpath in media_files:
            norm = os.path.normcase(os.path.abspath(fpath))
            existing = items_by_path.get(norm)
            if existing is not None:
                opened_items.append(existing)
            else:
                p = _Path(fpath)
                try:
                    mtime = p.stat().st_mtime
                except OSError:
                    mtime = time.time()
                opened_items.append(
                    MediaMetadata(
                        id=f"ext_{abs(hash(norm))}",
                        path=str(p),
                        title=p.stem,
                        artist="Local Media",
                        thumbnail=None,
                        duration=0.0,
                        mtime=mtime,
                    )
                )
        if not opened_items:
            return False

        if len(opened_items) > 1:
            self.active_playlist = list(opened_items)
        self.on_media_clicked(opened_items[0], update_playlist=False)
        from ui.i18n import tr_pair
        if source == "drop":
            self._show_status(
                tr_pair(f"▶ Đang phát file kéo thả: {opened_items[0].title}", f"▶ Playing dropped file: {opened_items[0].title}")
            )
        else:
            self._show_status(
                tr_pair(f"▶ Đang phát: {opened_items[0].title}", f"▶ Now playing: {opened_items[0].title}")
            )
        return True

    @staticmethod
    def _is_text_input_focused() -> bool:
        """Return True when focus is inside a text/number input (incl. subclasses) where hotkeys must not steal keys."""
        fw = QApplication.focusWidget()
        if fw is None:
            return False
        from PySide6.QtWidgets import QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox
        if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox)):
            return True
        if isinstance(fw, QComboBox) and fw.isEditable():
            return True
        return False

    def keyPressEvent(self, event):
        if (
            not self._is_text_input_focused()
            and QApplication.activeModalWidget() is None
        ):
            if self._is_on_youtube_online_tab():
                yt = getattr(self, "youtube_online_page", None)
                if yt is not None and hasattr(yt, "handle_shortcut_key"):
                    if yt.handle_shortcut_key(event.key(), event.modifiers()):
                        event.accept()
                        return
            else:
                blocked_mods = (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.AltModifier
                    | Qt.KeyboardModifier.MetaModifier
                )
                if not (event.modifiers() & blocked_mods):
                    key = event.key()
                    if key == Qt.Key.Key_K:
                        self.toggle_play_pause()
                        event.accept()
                        return
                    if key == Qt.Key.Key_J:
                        self.seek_relative(-10000)
                        event.accept()
                        return
                    if key == Qt.Key.Key_L:
                        self.seek_relative(10000)
                        event.accept()
                        return
                    if key == Qt.Key.Key_M:
                        self.toggle_offline_mute()
                        event.accept()
                        return
                    if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
                        player = getattr(getattr(self, "media_player", None), "player", None)
                        dur = int(player.duration()) if player is not None else 0
                        if dur > 0:
                            digit = int(key - Qt.Key.Key_0)
                            target_ms = int(round(dur * (digit / 10.0)))
                            self._last_listen_pos_ms = target_ms
                            player.setPosition(target_ms)
                            fx = getattr(self, "audio_effects", None)
                            if fx is not None and hasattr(fx, "_seek_requested"):
                                fx._seek_requested(target_ms)
                            if hasattr(self, "sub_layer") and self.sub_layer is not None and self._is_subtitle_stage_visible():
                                self.sub_layer.update_position(target_ms)
                            event.accept()
                            return
        super().keyPressEvent(event)

    def toggle_play_pause(self):
        if self._is_on_youtube_online_tab():
            if self._is_text_input_focused():
                return
            yt = getattr(self, "youtube_online_page", None)
            if yt is not None:
                yt.toggle_play_pause()
            return
        pause_yt = getattr(self, "_pause_youtube_online_if_playing", None)
        if callable(pause_yt):
            pause_yt()
        if self._try_startup_resume():
            return
        if self.audio_effects.toggle_pending_start():
            self.sync_mini_player_state()
            return
        if self.media_player.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.player.pause()
        else:
            self.media_player.player.play()
        self.sync_mini_player_state()
    
    def on_mini_player_focus_changed(self, has_focus):
        """Handle spacebar & phonetic shortcut enable/disable khi MiniPlayer focus thay đổi"""
        if hasattr(self, 'spacebar_shortcut'):
            self.spacebar_shortcut.setEnabled(not has_focus)
        if hasattr(self, 'phonetic_shortcut'):
            self.phonetic_shortcut.setEnabled(not has_focus)

    def update_ui_state(self, state):
        is_playing = (state == QMediaPlayer.PlaybackState.PlayingState)
        self.playback_bar.update_play_state(is_playing)
        # đồng bộ mini player mọi khi trạng thái phát thay đổi
        self.sync_mini_player_state()
        if not is_playing:
            cstore = getattr(self, "user_collections", None)
            if cstore is not None and hasattr(cstore, "flush_if_dirty"):
                cstore.flush_if_dirty(sync=False)
        if (
            is_playing
            and getattr(self, "_pending_history_item", None) is not None
            and hasattr(self, "_pending_history_timer")
            and not self._pending_history_timer.isActive()
        ):
            self._pending_history_timer.start(2500)
        if (
            not getattr(self, "_in_track_switch", False)
            and hasattr(self, 'media_manager')
            and getattr(self.media_manager, 'enabled', False)
        ):
            if is_playing:
                prev_owner = getattr(self, "_last_media_owner", "offline")
                self._last_media_owner = "offline"
                if prev_owner == "youtube" and getattr(self, "current_media_item", None) is not None:
                    cur_item = self.current_media_item
                    self.media_manager.update_meta(
                        getattr(cur_item, "title", ""),
                        getattr(cur_item, "artist", "Unknown Artist"),
                    )
                self.media_manager.set_status(True)
            elif getattr(self, "_last_media_owner", "offline") != "youtube":
                self.media_manager.set_status(False)
            
    def on_position_changed(self, position):
        pos_int = int(position or 0)
        self._on_playback_position_for_mixer(pos_int)
        pending_resume = getattr(self, "_pending_resume_seek_ms", None)
        if pending_resume is not None and int(pending_resume) > 1000 and pos_int < 1500:
            return
        settled_until = float(getattr(self, "_resume_settled_until", 0.0) or 0.0)
        settled_target = int(getattr(self, "_resume_settled_target_ms", 0) or 0)
        if settled_target > 1500 and time.monotonic() < settled_until:
            if pos_int < 1500:
                return
            self._resume_settled_until = 0.0

        if not self.playback_bar.time_slider.isSliderDown():
            self.playback_bar.update_position(pos_int, self.format_time(pos_int))
        cur = getattr(self, "current_media_item", None)
        if (
            hasattr(self, "user_collections")
            and cur is not None
            and pending_resume is None
            and pos_int > 0
        ):
            self.user_collections.update_last_played_position(pos_int)
            player = getattr(getattr(self, "media_player", None), "player", None)
            is_playing = bool(
                player is not None
                and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            )
            if is_playing and not self.playback_bar.time_slider.isSliderDown():
                cur_id = getattr(cur, "id", None)
                prev_pos_ms = int(self._last_listen_pos_ms)
                if cur_id == self._last_listen_media_id:
                    # Phát lặp lại cùng 1 bài từ cuối về đầu -> mở phiên đếm lượt mới
                    if prev_pos_ms > 15000 and pos_int < 2500:
                        self._session_listened_sec = 0.0
                        self._session_play_counted = False
                    delta_sec = (pos_int - prev_pos_ms) / 1000.0
                    if 0.0 < delta_sec <= 5.0:
                        self._session_listened_sec += delta_sec
                        if self._session_play_counted:
                            self.user_collections.add_listen_seconds(cur_id, delta_sec)
                        else:
                            p_dur_sec = (int(player.duration() or 0) / 1000.0) if player is not None else 0.0
                            m_dur_sec = float(getattr(cur, "duration", 0.0) or 0.0)
                            eff_dur_sec = p_dur_sec if p_dur_sec > 0.0 else m_dur_sec
                            threshold_sec = compute_play_count_threshold_sec(eff_dur_sec)
                            qualified = (
                                self._session_listened_sec >= 240.0
                                if eff_dur_sec > 480.0
                                else self._session_listened_sec > threshold_sec
                            )
                            if qualified:
                                self._session_play_counted = True
                                if m_dur_sec <= 0.0 and eff_dur_sec > 0.0:
                                    cur.duration = eff_dur_sec
                                self.user_collections.record_play_stat(
                                    cur,
                                    initial_listen_sec=self._session_listened_sec,
                                )
                self._last_listen_media_id = cur_id
                self._last_listen_pos_ms = pos_int

    def update_slider_range(self, duration):
        if duration > 0:
            self.playback_bar.update_duration(duration, self.format_time(duration))

    def show_volume_popup(self):
        btn = self.playback_bar.btn_vol
        
        # 1. Lấy tọa độ toàn cục (Global)
        btn_pos = btn.mapToGlobal(QPoint(0, 0)) # Vị trí nút
        win_pos = self.mapToGlobal(QPoint(0, 0)) # Vị trí cửa sổ App
        
        # 2. Lấy kích thước
        popup_w = self.vol_popup.sizeHint().width()
        popup_h = self.vol_popup.sizeHint().height()
        btn_w = btn.width()
        
        # 3. Tính X ban đầu (Cố gắng căn giữa nút loa)
        x = btn_pos.x() + (btn_w // 2) - (popup_w // 2)
        
        # --- XỬ LÝ CHỐNG TRÀN MÉP PHẢI ---
        
        # Tính tọa độ mép phải của cửa sổ App
        app_right_edge = win_pos.x() + self.width()
        
        # Nếu mép phải của Popup (x + chiều rộng popup) > Mép phải App
        if (x + popup_w) > app_right_edge:
            # Dịch x lùi lại sao cho mép phải popup trùng với mép phải App
            # (-15px padding để nó cách viền ra một chút cho đẹp)
            x = app_right_edge - popup_w - 15
            
        # ---------------------------------
        
        # 4. Tính Y (Nằm trên nút loa)
        y = btn_pos.y() - popup_h - 15
        
        # 5. Cập nhật giá trị và hiển thị
        current_vol = int(round(self.audio_effects.volume() * 100))
        self.vol_popup.set_value(current_vol)
        
        self.vol_popup.move(x, y)
        self.vol_popup.show()

    def update_volume_from_popup(self, value):
        """Hàm nhận giá trị từ popup để chỉnh âm thanh"""
        float_vol = value / 100.0
        if float_vol > 0.0 and (getattr(self, "_offline_user_muted", False) or (self.audio_output and self.audio_output.isMuted())):
            self._offline_user_muted = False
            if self.audio_output is not None:
                self.audio_output.setMuted(False)
        self.audio_effects.set_volume(float_vol)
        
        # Update icon loa ở thanh bar chính (Mute/Unmute icon)
        self.playback_bar.update_volume_icon(float_vol)

    def _is_arrow_hotkey_blocked(self) -> bool:
        if self._is_text_input_focused() or QApplication.activePopupWidget() is not None:
            return True
        fw = QApplication.focusWidget()
        if fw is None:
            return False
        from PySide6.QtWidgets import QAbstractSlider
        pb = getattr(self, "playback_bar", None)
        time_slider = getattr(pb, "time_slider", None) if pb is not None else None
        yt = getattr(self, "youtube_online_page", None)
        yt_seek_slider = getattr(yt, "seek_slider", None) if yt is not None else None
        if isinstance(fw, QComboBox):
            return True
        if isinstance(fw, QAbstractSlider) and fw not in (time_slider, yt_seek_slider):
            return True
        return False

    def adjust_volume(self, delta):
        """Xử lý khi bấm phím tắt Tăng/Giảm âm lượng"""
        if self._is_arrow_hotkey_blocked():
            return
        if self._is_on_youtube_online_tab():
            yt = getattr(self, "youtube_online_page", None)
            if yt is not None and hasattr(yt, "adjust_volume"):
                yt.adjust_volume(delta)
            return
        if not self.audio_output:
            return
        current_vol = self.audio_effects.volume()
        new_vol = max(0.0, min(1.0, current_vol + delta))
        if new_vol > 0.0 and (getattr(self, "_offline_user_muted", False) or self.audio_output.isMuted()):
            self._offline_user_muted = False
            self.audio_output.setMuted(False)
        self.audio_effects.set_volume(new_vol)
        self.vol_popup.set_value(int(round(new_vol * 100)))
        self.playback_bar.update_volume_icon(new_vol)

    def seek_relative(self, ms):
        if self._is_arrow_hotkey_blocked():
            return
        if self._is_on_youtube_online_tab():
            yt = getattr(self, "youtube_online_page", None)
            if yt is not None and hasattr(yt, "seek_relative"):
                yt.seek_relative(ms)
            return
        player = self.media_player.player
        if player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            dur = int(player.duration() or 0)
            new_pos = max(0, player.position() + ms)
            if dur > 0:
                new_pos = min(dur, new_pos)
            self._last_listen_pos_ms = new_pos
            player.setPosition(new_pos)
            if hasattr(self, "playback_bar") and self.playback_bar is not None:
                self.playback_bar.update_position(new_pos, self.format_time(new_pos))
            fx = getattr(self, "audio_effects", None)
            if fx is not None and hasattr(fx, "_seek_requested"):
                fx._seek_requested(new_pos)
            if hasattr(self, "sub_layer") and self.sub_layer is not None and self._is_subtitle_stage_visible():
                self.sub_layer.update_position(new_pos)

    def _is_subtitle_stage_visible(self) -> bool:
        if getattr(self, "is_mini_mode", False) or getattr(self, "video_mode", None) == "mini":
            return False
        video = getattr(self, "video_display", None)
        if video is not None and video.isVisible():
            return True
        audio_stage = getattr(self, "audio_hifi_stage", None)
        if getattr(self, "_audio_only_subtitles_enabled", False) and audio_stage is not None and audio_stage.isVisible():
            return True
        return False

    def handle_sidebar_change(self, index):
        if index in [0, 1]: 
            self.update_video_location("mini")

    def format_time(self, ms):
        s = ms // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def setup_shortcuts(self):
        self.spacebar_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self.spacebar_shortcut.activated.connect(self._spacebar_toggle_play_pause)
        
        QShortcut(QKeySequence(Qt.Key.Key_F), self).activated.connect(self.toggle_fullscreen)
        self.phonetic_shortcut = QShortcut(QKeySequence(Qt.Key.Key_R), self)
        self.phonetic_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self.phonetic_shortcut.activated.connect(self.toggle_phonetic_shortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(self._escape_shortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(lambda: self.seek_relative(10000))
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(lambda: self.seek_relative(-10000))
        QShortcut(QKeySequence(Qt.Key.Key_Up), self).activated.connect(lambda: self.adjust_volume(0.05))
        QShortcut(QKeySequence(Qt.Key.Key_Down), self).activated.connect(lambda: self.adjust_volume(-0.05))

        # Direct HID hardware / headset / Bluetooth media key fallbacks (ApplicationShortcut so Pill/PiP/all views work)
        for key_code, handler in (
            (Qt.Key.Key_MediaTogglePlayPause, self._hardware_toggle_play_pause),
            (Qt.Key.Key_MediaPlay, self._hardware_play),
            (Qt.Key.Key_MediaPause, self._hardware_pause),
            (Qt.Key.Key_MediaNext, self._hardware_next),
            (Qt.Key.Key_MediaPrevious, self._hardware_prev),
        ):
            sc = QShortcut(QKeySequence(key_code), self)
            sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
            sc.activated.connect(handler)

    # --- GRID & LOADING LOGIC (Giữ nguyên + Mở rộng Đa thư mục) ---
    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục video")
        if not folder: return

        # Lưu Config & đồng bộ danh sách nguồn đa thư mục
        from config import ConfigManager
        ConfigManager.save_last_folder(folder)
        if hasattr(self, "user_collections"):
            added = self.user_collections.add_folder(folder)
            folders = self.user_collections.get_folders()
            if len(folders) > 1:
                if added:
                    self._show_status(
                        f"📂 Đã thêm nguồn thư mục (đang gộp {len(folders)} thư mục — quản lý tại Bộ sưu tập)"
                    )
                self.load_folders_content(folders)
                return

        # Load folder (Chỉ truyền folder, không cần use_cache)
        self.load_folder_content(folder)

    def load_next_batch(self):
        """Load từng nhóm 12 video - Phiên bản tối ưu tính toán"""
        # 1. Kiểm tra nếu hết hàng
        if not self.pending_items:
            # Load xong hết thì bật lại UI cho chắc chắn
            self.scroll_area.setUpdatesEnabled(True)
            return

        # 2. Chuẩn bị batch
        batch_size = 12
        items_to_load = self.pending_items[:batch_size]
        self.pending_items = self.pending_items[batch_size:]

        # 🔥 Tắt vẽ UI (Quan trọng: Tắt trên scroll_area hiệu quả hơn container con)
        self.scroll_area.setUpdatesEnabled(False) 

        # --- TỐI ƯU: TÍNH TOÁN GRID MỘT LẦN DUY NHẤT ---
        # Thay vì gọi add_card_to_grid (tính đi tính lại), ta tính thủ công ở đây
        viewport_width = self.scroll_area.viewport().width()
        min_card_width = 230
        cols = max(1, viewport_width // min_card_width)
        
        # Lấy vị trí bắt đầu của batch này
        start_index = self.grid_layout.count()

        playing_id = getattr(getattr(self, 'current_media_item', None), 'id', None) or getattr(self, '_playing_media_id', None)
        for i, item in enumerate(items_to_load):
            # A. Tạo Card
            card = MediaCard(item)
            if playing_id and item.id == playing_id:
                card.set_active(True)
            card.clicked.connect(self.on_media_clicked)
            card.clicked.connect(lambda i=item: self.sync_to_foryou(i))
            # B. Lưu quản lý
            self.grid_widgets.append(card)
            
            if not hasattr(self, 'card_map'):
                self.card_map = {}
            self.card_map[item.id] = card
            
            # C. Tính vị trí nhanh (Không cần hàm divmod lặp lại logic width)
            # Vị trí thực = (Vị trí bắt đầu batch + thứ tự i)
            real_index = start_index + i
            row, col = divmod(real_index, cols)
            
            # D. Thêm vào layout
            self.grid_layout.addWidget(card, row, col)

            # E. Request Thumbnail
            if item.thumbnail and os.path.exists(item.thumbnail):
                card.update_thumbnail(item.thumbnail)
        
        # --- TỐI ƯU: SET STRETCH MỘT LẦN CUỐI CÙNG ---
        # Đảm bảo các cột dãn đều nhau
        for c in range(cols):
            self.grid_layout.setColumnStretch(c, 1)

        # 🔥 Bật lại UI -> Grid hiện ra nguyên khối (không bị chớp từng cái)
        self.scroll_area.setUpdatesEnabled(True)

        # Đệ quy: Nếu còn hàng thì nghỉ 10ms rồi load tiếp; khi xong áp bộ lọc/sắp xếp Home nếu đang bật
        if self.pending_items:
            QTimer.singleShot(10, self, self.load_next_batch)
        else:
            self._home_cards_order = list(self.grid_widgets)
            has_filter = (
                (hasattr(self, "search_input") and bool(self.search_input.text().strip()))
                or (hasattr(self, "combo_lib_type") and str(self.combo_lib_type.currentData() or "all") != "all")
                or (hasattr(self, "combo_lib_sort") and str(self.combo_lib_sort.currentData() or "default") != "default")
            )
            if has_filter:
                self._apply_home_grid_view()
            
    def refresh_grid(self):
        """Tự động xếp lại card khi kích thước cửa sổ thay đổi"""
        # 1. Xác định trang mục tiêu
        current_page = self.content_stack.currentWidget()
        virtual = getattr(current_page, '_library_grid_view', None)
        if virtual is not None:
            virtual.schedule()
            return
        
        # Kiểm tra an toàn: trang phải tồn tại và có grid_container
        if not current_page or not hasattr(current_page, 'grid_container'):
            return
        if not self.isVisible(): 
            return
        
        layout = current_page.grid_layout
        if layout.count() == 0: 
            return

        # 2. Nếu đang tìm kiếm hoặc bật lọc/sắp xếp, dùng hàm thống nhất để reflow đúng các card đang hiện
        has_home_filter = (
            (hasattr(self, 'search_input') and bool(self.search_input.text().strip()))
            or (hasattr(self, 'combo_lib_type') and str(self.combo_lib_type.currentData() or 'all') != 'all')
            or (hasattr(self, 'combo_lib_sort') and str(self.combo_lib_sort.currentData() or 'default') != 'default')
        )
        if has_home_filter:
            self._apply_home_grid_view()
            return

        # 3. Logic xếp lại bình thường khi không search
        v_width = current_page.scroll_area.viewport().width()
        # Fallback nếu viewport chưa kịp render (trả về 0 hoặc < 100)
        if v_width < 100: 
            v_width = self.width() - 250 
        
        cols = max(1, v_width // 230)
        
        # Tối ưu: Nếu số cột không đổi thì thoát sớm cho nhẹ máy
        current_last_cols = getattr(current_page, '_last_cols', 0)
        if current_last_cols == cols:
            return
        current_page._last_cols = cols

        # Tắt vẽ để tránh giật lag khi xếp lại số lượng lớn card
        current_page.grid_container.setUpdatesEnabled(False)
        
        try:
            # Thu thập tất cả card hiện có trong layout
            all_widgets = []
            for i in range(layout.count()):
                w = layout.itemAt(i).widget()
                if w: 
                    all_widgets.append(w)

            # Xóa các tỉ lệ cột cũ
            for c in range(layout.columnCount()):
                layout.setColumnStretch(c, 0)

            # Xếp lại từng card vào vị trí mới (row, col)
            for i, widget in enumerate(all_widgets):
                row, col = divmod(i, cols)
                layout.addWidget(widget, row, col)
                    
            # Thiết lập tỉ lệ giãn đều cho các cột mới
            for c in range(cols):
                layout.setColumnStretch(c, 1)
                
        finally:
            # Quan trọng: Luôn bật lại vẽ dù có lỗi xảy ra hay không
            current_page.grid_container.setUpdatesEnabled(True)
    
    def load_library(self):
        # 1. Load dữ liệu từ ổ cứng/quét folder
        self.app_controller.scan_folder(...) 
        
        # 2. Tạo Card và hiển thị lên Grid
        self.populate_grid() 
        self.refresh_grid()
        
        # 3. 🔥 KÍCH HOẠT QUÉT THUMBNAIL NGẦM
        # Chỉ bắt đầu chạy nặng sau khi UI đã hiện lên (để app khởi động nhanh)
        self.app_controller.start_thumbnail_scan()
    
    def apply_global_styles(self):
        apply_shell(self)

    def play_next(self):
        """Phát bài tiếp theo dựa trên Playlist đã chốt"""
        self._navigate_active_playlist(1)

    def play_previous(self):
        """Phát bài trước đó dựa trên Playlist đã chốt"""
        self._navigate_active_playlist(-1)

    def _navigate_active_playlist(self, direction):
        """Hàm dùng chung để điều hướng trong Playlist ngầm"""
        if not hasattr(self, 'active_playlist') or not self.active_playlist:
            print("⚠️ Không có playlist để điều hướng")
            return

        try:
            # Tìm index dựa trên object media_item hiện tại (fallback theo id nếu metadata được cập nhật thumbnail/duration)
            try:
                current_idx = self.active_playlist.index(self.current_media_item)
            except ValueError:
                cur_id = getattr(self.current_media_item, "id", None)
                current_idx = next(
                    (i for i, item in enumerate(self.active_playlist) if getattr(item, "id", None) == cur_id),
                    -1,
                )
                if current_idx < 0:
                    raise ValueError("Current item not found in active_playlist")
            
            # Tính toán index mới
            new_idx = current_idx + direction
            
            # Kiểm tra biên
            prev_skip = bool(getattr(self, "_navigating_playlist_skip", False))
            self._navigating_playlist_skip = True
            try:
                if 0 <= new_idx < len(self.active_playlist):
                    next_item = self.active_playlist[new_idx]
                    self.on_media_clicked(next_item, update_playlist=False)
                else:
                    # Nếu lùi quá bài đầu hoặc tiến quá bài cuối
                    if direction > 0: # Hết list thì quay lại bài đầu (Repeat All)
                        self.on_media_clicked(self.active_playlist[0], update_playlist=False)
                    else: # Lùi quá bài đầu thì về bài cuối
                        self.on_media_clicked(self.active_playlist[-1], update_playlist=False)
            finally:
                self._navigating_playlist_skip = prev_skip
                    
        except (ValueError, AttributeError) as e:
            print(f"❌ Lỗi điều hướng: {e}")
            # Dự phòng: Phát bài đầu tiên nếu không tìm thấy vị trí hiện tại
            prev_skip = bool(getattr(self, "_navigating_playlist_skip", False))
            self._navigating_playlist_skip = True
            try:
                self.on_media_clicked(self.active_playlist[0], update_playlist=False)
            finally:
                self._navigating_playlist_skip = prev_skip

    def switch_to_player_page(self):
        """Click vào video: Điều hướng thông minh dựa trên Tab hiện tại"""
        if getattr(self, "current_media_item", None) is None and self._try_startup_resume():
            return
        if not hasattr(self, 'media_player') or self.media_player.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            return

        # 1. Nếu đang ở chế độ Large (To) -> THU NHỎ VỀ
        if not self.video_container.isHidden():
            # --- [LOGIC QUAN TRỌNG: ĐƯỜNG VỀ NHÀ] ---
            # Kiểm tra xem đang ở tab nào?
            current_index = self.content_stack.currentIndex()
            
            if current_index == 1: # Giả sử 1 là Tab For You
                # Về chế độ Normal (tràn màn hình)
                self.manage_video_state("normal")
            else:
                # Về chế độ Mini (góc dưới)
                self.manage_video_state("mini")

        # 2. Nếu đang ở chế độ Mini hoặc Normal (Ẩn Large) -> PHÓNG TO
        else:
            self.manage_video_state("large")

    def handle_panel_click(self):
        """Xử lý khi click vào panel dưới đáy"""
        # Luôn cho phép thoát chế độ Large (tránh kẹt màn đen) kể cả khi media đang dừng
        current_index = self.content_stack.currentIndex()
        is_foryou = (current_index == 1)
        if hasattr(self, "video_container") and not self.video_container.isHidden():
            if not self.isFullScreen():
                self.manage_video_state("normal" if is_foryou else "mini")
                print(f"Returning to {'For You' if is_foryou else 'Mini'} Mode")
            return

        if getattr(self, "current_media_item", None) is None and self._try_startup_resume():
            return
        # Nếu media chưa chạy thì bỏ qua khi định phóng to
        if not hasattr(self, 'media_player') or self.media_player.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            return

        # 2. Nếu đang ở Mini -> Phóng to
        self.manage_video_state("large")
        print("Switching to Large Mode")
            
    def eventFilter(self, watched, event):
        # -1. Đồng bộ chiều cao/vị trí và hover tự mở đè cho thanh dọc bên trái (áp dụng mọi tab, kể cả Online-only sidebar)
        if watched is getattr(self, "browser_widget", None):
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
                self._sync_sidebar_geometry()
        elif watched is getattr(self, "sidebar_container", None):
            etype = event.type()
            if etype == QEvent.Type.Enter:
                if hasattr(self, "_nav_hover_close_timer"):
                    self._nav_hover_close_timer.stop()
                cur_pos = QCursor.pos()
                if getattr(self, "_nav_show_cursor_pos", None) == cur_pos:
                    # Bỏ qua Enter giả khi cửa sổ vừa hiện ngay dưới vị trí chuột đứng yên
                    pass
                else:
                    self._nav_show_cursor_pos = None
                    if (
                        not getattr(self, "_nav_pinned", False)
                        and not getattr(self, "_nav_hover_suppressed", False)
                        and not getattr(self, "_nav_expanded", False)
                    ):
                        if hasattr(self, "_nav_hover_open_timer"):
                            self._nav_hover_open_timer.start(80)
            elif etype == QEvent.Type.HoverMove:
                show_pos = getattr(self, "_nav_show_cursor_pos", None)
                if show_pos is not None and QCursor.pos() != show_pos:
                    self._nav_show_cursor_pos = None
                    if (
                        not getattr(self, "_nav_pinned", False)
                        and not getattr(self, "_nav_hover_suppressed", False)
                        and not getattr(self, "_nav_expanded", False)
                    ):
                        if hasattr(self, "_nav_hover_open_timer") and not self._nav_hover_open_timer.isActive():
                            self._nav_hover_open_timer.start(80)
            elif etype == QEvent.Type.Leave:
                self._nav_hover_suppressed = False
                self._nav_show_cursor_pos = None
                if hasattr(self, "_nav_hover_open_timer"):
                    self._nav_hover_open_timer.stop()
                if not getattr(self, "_nav_pinned", False) and getattr(self, "_nav_expanded", False):
                    if hasattr(self, "_nav_hover_close_timer"):
                        self._nav_hover_close_timer.start(180)
            elif etype == QEvent.Type.Show:
                self._nav_show_cursor_pos = QCursor.pos()
                slot = getattr(self, "_sidebar_rail_slot", None)
                if slot is not None:
                    slot.setVisible(True)
                self._sync_sidebar_geometry()
                self.sidebar_container.raise_()
            elif etype == QEvent.Type.Hide:
                self._nav_show_cursor_pos = None
                if self.sidebar_container.isHidden():
                    slot = getattr(self, "_sidebar_rail_slot", None)
                    if slot is not None:
                        slot.setVisible(False)
                    self._stop_nav_hover_timers()
                    if not getattr(self, "_nav_pinned", False) and getattr(self, "_nav_expanded", False):
                        self._set_nav_hover_expanded(False, animate=False)

        # 0. Tuyệt đối không cho luồng Fullscreen Offline (playback_bar / BlankCursor) can thiệp tab YouTube Online
        if self._is_on_youtube_online_tab():
            return super().eventFilter(watched, event)

        # 1. Kiểm tra an toàn: Đảm bảo các widget quan trọng đã tồn tại
        if not hasattr(self, 'video_display') or not hasattr(self, 'playback_bar'):
            return super().eventFilter(watched, event)

        # 2. Định nghĩa các vùng tương tác
        is_mini_panel = (watched == self.playback_bar.video_mini_placeholder)
        is_video_click = (watched == self.video_display)

        # --- XỬ LÝ DOUBLE CLICK ---
        if event.type() == QEvent.Type.MouseButtonDblClick and is_video_click:
            if hasattr(self, 'toggle_fullscreen'):
                self.toggle_fullscreen()
            return True # Đã xử lý xong, không cho truyền tiếp (chặn zoom mặc định nếu có)

        # --- XỬ LÝ MOUSE MOVE ---
        if event.type() == QEvent.Type.MouseMove:
            if self.isFullScreen():
                self.show_controls()
                if hasattr(self, 'mouse_hide_timer'):
                    self.mouse_hide_timer.start(3000)
            return False # Luôn trả về False để UI bên dưới vẫn nhận được tọa độ chuột

        # --- XỬ LÝ CLICK TRÁI ---
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.LeftButton:
            # Case 1: Click vào khung mini ở góc
            if is_mini_panel:
                if self.isFullScreen(): return True
                
                if hasattr(self, 'video_container'):
                    # Logic toggle: Nếu đang ẩn hoặc đang ở mini thì chuyển đổi
                    mode = "large" if self.video_container.isHidden() else "mini"
                    self.update_video_location(mode)
                return True

            # Case 2: Click vào màn hình video chính
            if is_video_click:
                if hasattr(self, 'video_container') and not self.video_container.isHidden():
                    # Toggle ẩn/hiện thanh điều khiển
                    if self.playback_bar.isVisible():
                        self.hide_controls()
                    else:
                        self.show_controls()
                    return True
            
        # --- CUỐI CÙNG: TRẢ VỀ CHO HỆ THỐNG ---
        # Quan trọng: Không return False tùy tiện, hãy để super() lo phần còn lại
        return super().eventFilter(watched, event)

    def _commit_pending_history(self):
        """Record a skipped-to track into Watch History only after actual playback dwell."""
        item = getattr(self, "_pending_history_item", None)
        if item is None or not hasattr(self, "user_collections"):
            self._pending_history_item = None
            return
        cur = getattr(self, "current_media_item", None)
        if cur is None or getattr(cur, "id", None) != getattr(item, "id", None):
            self._pending_history_item = None
            return
        player = getattr(getattr(self, "media_player", None), "player", None)
        fx = getattr(self, "audio_effects", None)
        stream_active = bool(fx is not None and hasattr(fx, "stream") and fx.stream.is_active())
        is_playing = bool(
            stream_active
            or (
                player is not None
                and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            )
        )
        if not is_playing:
            # Keep pending until the user actually resumes playback on this track.
            return
        self._pending_history_item = None
        self.user_collections.record_history(item)

    def on_media_clicked(self, media_item, force_gen=False, update_playlist=True, resume_position_ms=0):
        """Xử lý khi click vào một bài hát / video"""
        if media_item is None:
            return
        pause_yt = getattr(self, "_pause_youtube_online_if_playing", None)
        if callable(pause_yt):
            pause_yt()

        video_path = str(getattr(media_item, "path", "") or "")
        file_exists = bool(video_path and os.path.isfile(video_path))
        has_active_media = getattr(self, "current_media_item", None) is not None

        # Nếu đang có bài phát hợp lệ mà user bấm vào mục đã bị xóa file gốc,
        # thoát sớm để không làm gián đoạn hàng đợi, current_media_item hay job AI hiện tại.
        if not file_exists and has_active_media:
            print(f"❌ File không tồn tại hoặc path lỗi: {video_path}")
            if hasattr(self, "_show_status"):
                self._show_status(f"⚠️ Không tìm thấy file gốc: {getattr(media_item, 'title', 'Video')}")
            return

        # Chụp ảnh toàn bộ danh sách từ giao diện đang hiển thị
        if update_playlist:
            current_page = self.content_stack.currentWidget()
            self.active_playlist = [] # Reset playlist
            
            # TRƯỜNG HỢP 1: Trang For You (Dùng danh sách lazy load)
            if hasattr(self, 'foryou_page') and current_page == self.foryou_page:
                self.active_playlist = self.foryou_page.get_playback_playlist()
                print(f"📋 Playlist ForYou: Đã chốt {len(self.active_playlist)} bài.")

            # TRƯỜNG HỢP 1.5: Trang Bộ sưu tập (Playlist/Yêu thích) hoặc Lịch sử
            elif current_page in (
                getattr(self, 'collections_page', None),
                getattr(self, 'history_page', None),
            ):
                self.active_playlist = current_page.get_playback_playlist()
                if hasattr(self, '_set_foryou_queue_playlist'):
                    if current_page is getattr(self, 'collections_page', None) and hasattr(current_page, 'current_custom_playlist_header'):
                        pid, pname = current_page.current_custom_playlist_header()
                        self._set_foryou_queue_playlist(pid, pname)
                    else:
                        self._set_foryou_queue_playlist(None, "")
                print(f"📋 Playlist Collection/History: Đã chốt {len(self.active_playlist)} bài.")

            # TRƯỜNG HỢP 2: Các trang cũ (Dùng Grid Layout như Home/Library)
            elif current_page and hasattr(current_page, 'grid_layout'):
                if hasattr(self, '_set_foryou_queue_playlist'):
                    self._set_foryou_queue_playlist(None, "")
                layout = current_page.grid_layout
                virtual = getattr(current_page, '_library_grid_view', None)
                if virtual is not None:
                    self.active_playlist = virtual.get_playback_playlist()
                else:
                    for i in range(layout.count()):
                        widget = layout.itemAt(i).widget()
                        if widget and hasattr(widget, 'media_item'):
                            self.active_playlist.append(widget.media_item)
                print(f"📋 Playlist Library: Đã chốt {len(self.active_playlist)} bài.")

            # Sau khi chốt playlist, nếu For You đang mở thì đồng bộ giao diện bên phải luôn
            if file_exists and self.active_playlist and hasattr(self, 'foryou_page'):
                    # sync For You page only when necessary
                if not self.foryou_page.master_data:
                    # first time loading playlist, we need to tell page where to start
                    self.foryou_page.current_playing_id = media_item.id
                    self.foryou_page.load_playlist(self.active_playlist)
                else:
                    # playlist already shown – just highlight the new track
                    self.foryou_page.mark_playing_item(media_item.id)

        # =============================
        # 1. KIỂM TRA PATH TRƯỚC KHI ĐỔI BÀI / HỦY JOB AI
        # =============================
        if not file_exists:
            print(f"❌ File không tồn tại hoặc path lỗi: {video_path}")
            if hasattr(self, "_show_status"):
                self._show_status(f"⚠️ Không tìm thấy file gốc: {getattr(media_item, 'title', 'Video')}")
            return

        # Lưu bài đang phát để hàm play_next biết đường mà tìm
        self.current_media_item = media_item
        self._track_switch_guard_until = time.monotonic() + 0.65
        defer_history = bool(getattr(self, "_navigating_playlist_skip", False))

        # Hủy timer lịch sử đang chờ của bài trước (nếu vừa bấm Next/Prev lướt qua)
        if hasattr(self, "_pending_history_timer") and self._pending_history_timer.isActive():
            self._pending_history_timer.stop()
        self._pending_history_item = None

        # 0. HỦY JOB CŨ (AI, subtitle...)
        if getattr(self, "app_controller", None):
            self.app_controller.cancel_current_job()

        print(f"▶️ Bắt đầu phát: {media_item.title} - {getattr(media_item, 'artist', '')} (Force: {force_gen})")
        resume_target_ms = max(0, int(resume_position_ms or 0))
        if hasattr(self, "_resume_fallback_timer") and self._resume_fallback_timer.isActive():
            self._resume_fallback_timer.stop()
        self._resume_settled_target_ms = 0
        self._resume_settled_until = 0.0
        self._pending_resume_seek_ms = resume_target_ms if resume_target_ms > 1000 else None

        # =============================
        # 1.5. GHI NHẬN LỊCH SỬ XEM & PHIÊN GẦN NHẤT + KHỞI TẠO BỘ ĐẾM >50% LƯỢT NGHE
        # =============================
        self._last_listen_media_id = media_item.id
        self._last_listen_pos_ms = resume_target_ms if resume_target_ms > 1000 else 0
        self._session_listened_sec = 0.0
        self._session_play_counted = False
        if hasattr(self, "user_collections"):
            if defer_history:
                # Lướt qua bằng Next / Previous / phím cứng: chỉ ghi vào lịch sử
                # sau khi thực sự dừng lại nghe >= 2.5 giây để tránh rác lịch sử.
                self._pending_history_item = media_item
                if hasattr(self, "_pending_history_timer"):
                    self._pending_history_timer.start(2500)
            else:
                self.user_collections.record_history(media_item)
            self.user_collections.record_last_played_track(
                media_item,
                position_ms=resume_target_ms if resume_target_ms > 1000 else 0,
            )
            self._sync_current_favorite_visual()
        if hasattr(self, "collections_page"):
            self.collections_page.set_playing_media_id(media_item.id)
        if hasattr(self, "history_page"):
            self.history_page.set_playing_media_id(media_item.id)
        if hasattr(self, "_sync_playing_card_highlights"):
            self._sync_playing_card_highlights(media_item.id)

        # =============================
        # 2. CẬP NHẬT GIAO DIỆN (TITLE + ARTIST)
        # =============================
        artist_name = getattr(media_item, "artist", "Unknown Artist")
        if hasattr(self, "playback_bar") and hasattr(self.playback_bar, 'set_media_info'):
            self.playback_bar.set_media_info(media_item.title, artist_name, item_data=self.current_media_item)
            if resume_target_ms > 1000:
                est_dur_ms = int(round(float(getattr(media_item, "duration", 0.0) or 0.0) * 1000))
                if est_dur_ms > resume_target_ms:
                    self.playback_bar.update_duration(est_dur_ms, self.format_time(est_dur_ms))
                self.playback_bar.update_position(resume_target_ms, self.format_time(resume_target_ms))

        # 🎯 ĐẨY TRỰC TIẾP TÊN BÀI HÁT VÀ CA SĨ LÊN POPUP WINDOWS
        self._last_media_owner = "offline"
        if hasattr(self, 'media_manager') and self.media_manager.enabled:
            self.media_manager.update_meta(media_item.title, artist_name)
            self.media_manager.set_status(True)
        self._sync_audio_hifi_stage()

        # =============================
        # 3. RESET PLAYER (CHỈ PLAYER)
        # =============================
        player = self.media_player.player
        prev_in_switch = bool(getattr(self, "_in_track_switch", False))
        self._in_track_switch = True
        try:
            self.audio_effects.play_source(QUrl.fromLocalFile(video_path))
        finally:
            self._in_track_switch = prev_in_switch

        # Preserve explicit offline mute & playback speed across tracks
        if hasattr(self, "audio_output") and self.audio_output:
            self.audio_output.setMuted(bool(getattr(self, "_offline_user_muted", False)))
        saved_rate = float(getattr(self, "_offline_playback_rate", 1.0) or 1.0)
        if abs(saved_rate - 1.0) >= 0.01:
            try:
                self.media_player.player.setPlaybackRate(saved_rate)
            except Exception:
                pass

        # =============================
        # 4. RESET SUBTITLE
        # =============================
        if hasattr(self, "sub_layer"):
            self.sub_layer.subtitles = []       # Xóa dữ liệu sub cũ
            self.sub_layer._start_times = []    # Xóa mốc thời gian
            self.sub_layer._prefix_max_end = []
            self.sub_layer._cue_word_timings = {}
            self.sub_layer.phonetic_top_group = None
            self.sub_layer.setText("")          # Xóa text trên màn hình
            self.sub_layer.adjustSize()
            self.sub_layer.hide()               # Ẩn tạm thời

        # =============================
        # 5. GIAO QUYỀN CHO AppController (LOGIC AI/SUB)
        # =============================
        # Chỉ gọi 1 lần duy nhất ở đây
        if getattr(self, "app_controller", None):
            self.app_controller.on_media_item_clicked(media_item, force_gen=force_gen)
        QTimer.singleShot(100, self.sync_subtitle_margin)
        
        # =============================
        # 6. SYNC VỚI FOR YOU PAGE (Highlight bài đang phát)
        # =============================
        if hasattr(self, 'foryou_page'):
            # 1. Cập nhật thông tin text (Title/Artist)
            self.foryou_page.title_label.setText(media_item.title)
            self.foryou_page.artist_label.setText(getattr(media_item, "artist", "Unknown"))
            
            # 2. CẬP NHẬT PLAYLIST (CHỈ KHI CẦN THIẾT)
            if update_playlist and hasattr(self, 'active_playlist') and current_page != self.foryou_page:
                # Kiểm tra nếu danh sách hiện tại khác danh sách mới (so cả độ dài lẫn danh sách ID)
                old_ids = [getattr(x, 'id', None) for x in (self.foryou_page.original_data or [])]
                new_ids = [getattr(x, 'id', None) for x in self.active_playlist]
                if not old_ids or old_ids != new_ids:
                    self.foryou_page.load_playlist(self.active_playlist)
                else:
                    # Nếu danh sách giống nhau rồi thì KHÔNG gọi load_playlist nữa
                    # Chỉ cập nhật ID đang phát để mark_playing_item chạy đúng
                    self.foryou_page.current_playing_id = media_item.id

            # 3. HIGHLIGHT (Quan trọng nhất: chỉ vẽ lại CSS, không vẽ lại Widget)
            self.foryou_page.mark_playing_item(media_item.id)
            
            # 4. RESET VIDEO STAGE
            self.foryou_page.video_container.video_width = 1920
            self.foryou_page.video_container.video_height = 1080
            self.foryou_page.video_container.update_layout() # Dùng hàm update_layout có timer cho mượt
        # ngay sau khi bài mới được kích hoạt, cập nhật mini player
        self.sync_mini_player_state()
    
    def _on_video_metadata_ready(self, *_args):
        """Hàm callback khi video load xong metadata hoặc kích thước khung hình thực tế"""
        if not hasattr(self, 'foryou_page'): return
        
        # 1. Lấy resolution từ Player
        # Lưu ý: PySide6 trả về QSize
        sink = self.media_player.player.videoSink()
        video_size = sink.videoSize() if sink is not None else None
        if (video_size is None or not video_size.isValid()) and hasattr(self.video_display, 'videoSink'):
            vsink = self.video_display.videoSink()
            video_size = vsink.videoSize() if vsink is not None else None
        
        if video_size is not None and video_size.isValid():
            w = video_size.width()
            h = video_size.height()
            if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
                video_stage = self.foryou_page.video_container
                if video_stage.video_width != w or video_stage.video_height != h:
                    print(f"📏 Video Size Detected: {w}x{h}")
                    video_stage.video_width = w
                    video_stage.video_height = h
                video_stage.update_layout()
                    
    # DÙNG CHO NÚT RELOAD / CONTEXT MENU
    def force_reload_subtitle(self, media_item):
        """
        Hàm này gắn vào nút 'Tạo lại Subtitle'.
        Nó kích hoạt quy trình cũ NHƯNG ép buộc AI chạy lại.
        """
        if not media_item: return
        print(f"♻️ Yêu cầu Reload Subtitle cho: {media_item.title}")
        
        # Gọi hàm chính với cờ force_gen = True
        self.on_media_clicked(media_item, force_gen=True)
     
    # Hàm trung gian để lấy video đang phát hiện tại và reload
    def action_reload_current_video(self):
        if hasattr(self, "app_controller") and self.app_controller.current_media_item:
            # Lấy item đang phát từ Controller và ép chạy lại
            self.force_reload_subtitle(self.app_controller.current_media_item)
        else:
            print("⚠️ Không có video nào đang phát để reload!")
        
    def _show_status(self, message):
        """Hiển thị thông báo gom 1 dòng duy nhất tại thanh đáy ai_progress_bar"""
        bar = getattr(self, "ai_progress_bar", None)
        if bar is not None:
            if not bar._running and bar._state in ("idle", "notice"):
                bar.show_notice(message, hide_delay_ms=3500)
        elif self.statusBar():
            self.statusBar().showMessage(message, 5000)
        print(f"📢 STATUS: {message}")
        
    def toggle_fullscreen(self):
        if self._is_text_input_focused():
            return
        if self._is_on_youtube_online_tab():
            yt = getattr(self, "youtube_online_page", None)
            if yt is not None:
                yt._toggle_fullscreen_stage()
            return
        if self.isFullScreen():
            # Thoát fullscreen — khôi phục đúng trạng thái Maximized và video_mode trước khi vào fullscreen
            if getattr(self, "_pre_fs_was_maximized", False):
                self.showMaximized()
            else:
                self.showNormal()
            restore_mode = getattr(self, "_pre_fs_video_mode", None)
            if restore_mode not in ("mini", "normal", "large"):
                restore_mode = "large"
            if restore_mode == "normal":
                self.manage_video_state("normal")
            else:
                self.update_video_location(restore_mode)
            self.playback_bar.show()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar._state != "idle":
                self.ai_progress_bar.reveal_overlay(animate=True)
            self.setCursor(Qt.ArrowCursor)
            self.playback_bar.update_fullscreen_icon(False)
            self.mouse_hide_timer.stop()
        else:
            # Vào fullscreen
            self._pre_fs_was_maximized = bool(self.isMaximized())
            self._pre_fs_video_mode = getattr(self, "video_mode", "mini")
            if not getattr(self, "_nav_pinned", False) and getattr(self, "_nav_expanded", False):
                self._stop_nav_hover_timers()
                self._set_nav_hover_expanded(False, animate=False)
            self.update_video_location("large")
            self.showFullScreen()
            self.playback_bar.show()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
                self.ai_progress_bar.sync_overlay_geometry()
            self.setCursor(Qt.ArrowCursor)
            self.playback_bar.update_fullscreen_icon(True)
            self.mouse_hide_timer.start(3000)
        QTimer.singleShot(100, self.sync_subtitle_margin)
    
    def show_controls(self):
        if self._is_on_youtube_online_tab():
            if hasattr(self, "mouse_hide_timer"):
                self.mouse_hide_timer.stop()
            if hasattr(self, "playback_bar"):
                self.playback_bar.hide()
            self.unsetCursor()
            return
        if self.playback_bar.isHidden():
            self.playback_bar.show()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar._state != "idle":
                self.ai_progress_bar.resume_with_controls(animate=True)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            
            # [SỬA] Gọi hàm đồng bộ thay vì set cứng
            self.sync_subtitle_margin()
        elif hasattr(self, "ai_progress_bar") and self.ai_progress_bar._hidden_by_controls and self.ai_progress_bar._state != "idle":
            self.ai_progress_bar.resume_with_controls(animate=True)
            self.sync_subtitle_margin()

    def hide_controls(self):
        """Ẩn thanh điều khiển và chuột"""
        if self._is_on_youtube_online_tab():
            if hasattr(self, "mouse_hide_timer"):
                self.mouse_hide_timer.stop()
            if hasattr(self, "playback_bar"):
                self.playback_bar.hide()
            self.unsetCursor()
            return
        if self.playback_bar.underMouse():
            return
        if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible() and self.ai_progress_bar.underMouse():
            return
        if any(popup.isVisible() for popup in (
            self.vol_popup, self.subsettings_panel, self.playback_bar.info_popup,
        )) or (hasattr(self, 'audio_effects') and self.audio_effects.panel.isVisible()) or self.playback_bar.time_slider.isSliderDown():
            return
        if any(button.isDown() for button in self.playback_bar.findChildren(QPushButton)):
            return

        # Suspend floating AI capsule BEFORE hiding playback_bar to avoid 1-frame jump to bottom edge
        if hasattr(self, "ai_progress_bar"):
            self.ai_progress_bar.suspend_for_controls_hide()
        self.playback_bar.hide()
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.mouse_hide_timer.stop() 
        
        # [SỬA] Gọi hàm đồng bộ thay vì set cứng
        self.sync_subtitle_margin()
    
    def sync_subtitle_margin(self):
        if not hasattr(self, 'sub_layer') or not self.sub_layer:
            return

        current_index = self.content_stack.currentIndex()
        is_foryou_page = (current_index == 1)
        # Lấy mode hiện tại: 'normal', 'large', hoặc 'fullscreen'
        v_mode = getattr(self, 'video_mode', 'normal')

        # --- SỬA LẠI ĐIỀU KIỆN CHẶN ---
        # CHỈ chặn khi: Đang ở tab For You VÀ Video đang ở mode Normal (nằm trong khung nhỏ)
        if is_foryou_page and v_mode == 'normal':
            if hasattr(self.sub_layer, 'set_bottom_margin'):
                self.sub_layer.set_bottom_margin(4)
            return

        # --- CÁC TRƯỜNG HỢP CÒN LẠI (Home, Library, hoặc For You nhưng mode Large/Full) ---
        if self.playback_bar.isVisible():
            # Neo sát ngay phía trên thanh PlaybackBar (110px client-area) + chừa chỗ nếu lớp nổi AI (30px) đang hiện
            bar = getattr(self, 'ai_progress_bar', None)
            ai_active = (
                bar.is_effectively_visible()
                if (bar is not None and hasattr(bar, 'is_effectively_visible'))
                else bool(bar is not None and bar.isVisible())
            )
            extra_ai = bar.height() if ai_active else 0
            target_margin = 114 + extra_ai
        else:
            # Chế độ Fullscreen / ẩn thanh điều khiển: hạ sát mép dưới chuẩn rạp chiếu
            target_margin = 10

        if hasattr(self.sub_layer, 'set_bottom_margin'):
            self.sub_layer.set_bottom_margin(target_margin)
        
        if hasattr(self.sub_layer, 'update_after_resize'):
            self.sub_layer.update_after_resize()
        
    # tua (coalesce rapid mouse-drag seeks to ~35ms while keeping instant subtitle preview)
    def _flush_scrub_seek(self):
        pending = getattr(self, "_pending_scrub_ms", None)
        self._pending_scrub_ms = None
        if pending is not None:
            self.media_player.player.setPosition(int(pending))

    def on_seek_move(self, position):
        pos = int(position)
        pb = getattr(self, "playback_bar", None)
        slider = getattr(pb, "time_slider", None) if pb is not None else None
        if slider is not None and slider.isSliderDown():
            self._pending_scrub_ms = pos
            timer = getattr(self, "_seek_scrub_timer", None)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(35)
                timer.timeout.connect(self._flush_scrub_seek)
                self._seek_scrub_timer = timer
            if not timer.isActive():
                timer.start()
        else:
            self.media_player.player.setPosition(pos)

        if self._is_subtitle_stage_visible():
            if pos != self.sub_layer._current_ms_cache:
                self.sub_layer.update_position(pos)

    def on_seek_release(self):
        """Hàm này gọi khi người dùng THẢ chuột ra khỏi thanh trượt"""
        timer = getattr(self, "_seek_scrub_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        self._pending_scrub_ms = None
        position = self.playback_bar.time_slider.value()
        self._last_listen_pos_ms = int(position)
        self.media_player.player.setPosition(position)
        
    def change_playback_speed(self, speed):
        """Xử lý thay đổi tốc độ phát Offline (đồng bộ cả QMediaPlayer & 64-bit AudioStreamEngine)."""
        rate = max(0.25, min(4.0, float(speed or 1.0)))
        self._offline_playback_rate = rate
        self.media_player.player.setPlaybackRate(rate)
        if hasattr(self, "playback_bar") and hasattr(self.playback_bar, "set_speed_visual"):
            self.playback_bar.set_speed_visual(rate)
        from ui.i18n import tr_pair
        self._show_status(tr_pair(f"⏩ Tốc độ phát: {rate:g}x", f"⏩ Playback speed: {rate:g}x"))
        
    def _toggle_stage_controls(self):
        if hasattr(self, "video_container") and not self.video_container.isHidden():
            if self.playback_bar.isVisible():
                self.hide_controls()
            else:
                self.show_controls()
        elif getattr(self, "video_mode", "mini") == "normal":
            self.toggle_play_pause()

    def _on_audio_signal_path_updated(self, src_text: str, dsp_text: str, out_text: str, detail_tip: str = ""):
        self._last_audio_signal_path = (src_text, dsp_text, out_text, detail_tip)
        stage = getattr(self, "audio_hifi_stage", None)
        if stage is not None:
            stage.set_signal_path(src_text, dsp_text, out_text, detail_tip)

    def _sync_audio_hifi_stage(self):
        stage = getattr(self, "audio_hifi_stage", None)
        if stage is None:
            return
        item = getattr(self, "current_media_item", None)
        from ui.library_grid_view import _is_audio_media
        from ui.audio_hifi_stage import resolve_audio_cover_path

        is_audio = item is not None and _is_audio_media(item)
        cover_path = resolve_audio_cover_path(item) if is_audio else None
        file_path = getattr(item, "path", "") or "" if item is not None else ""

        mode = getattr(self, "video_mode", "mini")
        in_large = (
            mode == "large"
            and hasattr(self, "video_container")
            and not self.video_container.isHidden()
        )
        fy = getattr(self, "foryou_page", None)
        fy_stage = getattr(fy, "video_container", None) if fy is not None else None
        in_foryou = (
            mode == "normal"
            and fy is not None
            and fy_stage is not None
            and getattr(self, "content_stack", None) is not None
            and self.content_stack.currentWidget() == fy
            and (not hasattr(self, "video_container") or self.video_container.isHidden())
        )

        # Always keep bottom-left mini preview in sync (album art for audio, live video for video)
        if hasattr(self, "playback_bar") and hasattr(self.playback_bar, "set_mini_audio_art"):
            self.playback_bar.set_mini_audio_art(
                bool(is_audio and mode == "mini"),
                cover_path=cover_path,
                file_path=file_path,
            )

        if is_audio and (in_large or in_foryou):
            stage.set_track(
                title=getattr(item, "title", "") or "",
                artist=getattr(item, "artist", "") or "",
                file_path=file_path,
                cover_path=cover_path,
            )
            cached_sig = getattr(self, "_last_audio_signal_path", None)
            if cached_sig:
                stage.set_signal_path(*cached_sig)

            if in_large:
                if fy_stage is not None and getattr(fy_stage, "audio_stage", None) is stage:
                    fy_stage.set_audio_stage(None)
                if stage.parentWidget() is not self.video_container:
                    stage.setParent(self.video_container)
                    self.video_main_layout.addWidget(stage, 0, 0)
                stage.set_compact_rounded(0)
                if getattr(self, "video_display", None) is not None:
                    self.video_display.hide()
                stage.show()
                stage.raise_()
            else:
                # Mounted inside For You's rounded 16:9 VideoStage
                if stage.parentWidget() is not fy_stage:
                    stage.setParent(fy_stage)
                stage.set_compact_rounded(12)
                if getattr(self, "video_display", None) is not None:
                    self.video_display.hide()
                stage.show()
                stage.raise_()
                fy_stage.set_audio_stage(stage)

            sub = getattr(self, "sub_layer", None)
            if sub is not None:
                if getattr(self, "_audio_only_subtitles_enabled", False):
                    sub.enable_render = True
                    if in_large:
                        self.sync_subtitle_margin()
                    self._rearm_subtitle_clock()
                    sub.update_position(self.authoritative_subtitle_position_ms())
                    if sub.isVisible():
                        sub.raise_()
                elif sub.isVisible():
                    sub._smart_hide(instant=True)
        else:
            if fy_stage is not None and getattr(fy_stage, "audio_stage", None) is stage:
                fy_stage.set_audio_stage(None)
            if not stage.isHidden():
                stage.hide()
            if stage.parentWidget() is not self.video_container and hasattr(self, "video_container"):
                stage.setParent(self.video_container)
                self.video_main_layout.addWidget(stage, 0, 0)
            if not is_audio and getattr(self, "video_display", None) is not None:
                if in_large or in_foryou:
                    self.video_display.show()
                    self.video_display.raise_()
                if in_foryou and fy_stage is not None:
                    fy_stage.update_layout_execution()
                sub = getattr(self, "sub_layer", None)
                if sub is not None and sub.isVisible():
                    sub.raise_()

    def update_card_thumbnail(self, media_id, thumb_path):
        cur = getattr(self, "current_media_item", None)
        if cur is not None and getattr(cur, "id", None) == media_id:
            try:
                cur.thumbnail = thumb_path
            except Exception:
                pass
            stage = getattr(self, "audio_hifi_stage", None)
            if stage is not None and stage.isVisible():
                stage.set_cover_art(thumb_path)
            from ui.library_grid_view import _is_audio_media
            if _is_audio_media(cur) and hasattr(self, "playback_bar") and hasattr(self.playback_bar, "set_mini_audio_art"):
                self.playback_bar.set_mini_audio_art(
                    getattr(self, "video_mode", "mini") == "mini",
                    cover_path=thumb_path,
                    file_path=getattr(cur, "path", "") or "",
                )
            if hasattr(self, "sync_mini_player_state"):
                self.sync_mini_player_state()
        if hasattr(self, "user_collections"):
            self.user_collections.refresh_media_thumbnail(media_id, thumb_path)
        for page_attr in ("collections_page", "history_page", "foryou_page"):
            page = getattr(self, page_attr, None)
            if page is not None and hasattr(page, "refresh_thumbnail"):
                page.refresh_thumbnail(media_id, thumb_path)
        lib_page = getattr(self, "library_page", None)
        lib_virtual = getattr(lib_page, "_library_grid_view", None) if lib_page is not None else None
        if lib_virtual is not None and hasattr(lib_virtual, "refresh_thumbnail"):
            lib_virtual.refresh_thumbnail(media_id, thumb_path)
        # 1. Tìm card trong kho (Dictionary) - Siêu nhanh O(1)
        if hasattr(self, 'card_map') and media_id in self.card_map:
            target_card = self.card_map[media_id]
            try:
                if target_card and (lib_virtual is None or target_card not in lib_virtual.cards):
                    target_card.update_thumbnail(thumb_path)
            except RuntimeError:
                pass # Card đã bị xóa
            return

        # 2. Fallback (Dự phòng nếu chưa dùng map)
        for card in self.grid_widgets:
            item = getattr(card, 'media_item', None)
            if item and item.id == media_id:
                card.update_thumbnail(thumb_path)
                break

    def _position_subsettings_panel(self):
        """Neo bảng Subtitle Studio bám dính sát mép phải cửa sổ chính, không tràn khỏi màn hình."""
        scr = self.screen() or QApplication.primaryScreen()
        screen = scr.availableGeometry() if scr is not None else QRect(0, 0, 1280, 800)
        win_tl = self.mapToGlobal(QPoint(0, 0))
        win_w = self.width()
        win_h = self.height()
        win_right = win_tl.x() + win_w
        win_bottom = win_tl.y() + win_h

        panel_w = min(920, max(520, min(screen.width() - 24, win_w - 16)))
        panel_h = min(556, max(240, screen.height() - 24))
        self.subsettings_panel.setFixedWidth(panel_w)
        self.subsettings_panel.setFixedHeight(panel_h)

        # Dính sát mép phải cửa sổ app (chừa 4px để giữ trọn viền bo góc)
        x = win_right - panel_w - 4
        bar_h = self.playback_bar.height() if (hasattr(self, 'playback_bar') and self.playback_bar.isVisible()) else 0
        if bar_h > 0:
            y = win_bottom - bar_h - panel_h - 6
        else:
            y = win_bottom - panel_h - 10
        y = max(win_tl.y() + 8, y)

        x = max(screen.left() + 8, min(x, screen.right() - panel_w - 4))
        y = max(screen.top() + 8, min(y, screen.bottom() - panel_h - 8))
        self.subsettings_panel.move(int(x), int(y))

    def toggle_subsettings_panel(self):
        """Bật tắt bảng Subtitle Studio luôn nằm dính sát mép phải cửa sổ chính."""
        if self.subsettings_panel.isVisible():
            self.subsettings_panel.hide()
            return

        self._position_subsettings_panel()
        self.subsettings_panel.show()
        self.subsettings_panel.raise_()
        self.subsettings_panel.activateWindow()
        if self._is_on_youtube_online_tab():
            yt = getattr(self, "youtube_online_page", None)
            if yt is not None and not getattr(yt, "_shutting_down", False):
                QTimer.singleShot(30, yt.sync_floating_overlays)
    
    def set_app_controller(self, controller):
        # 1. Gắn Controller & Signal
        self.app_controller = controller
        if self.app_controller:
            self.app_controller.thumbnail_ready.connect(self.update_card_thumbnail)

        # 2. 🔥 KHỞI ĐỘNG THÔNG MINH (PHIÊN BẢN MỚI)
        # Không cần CacheManager, chỉ cần biết đường dẫn cũ là đủ
        from config import ConfigManager # Import ConfigManager
        
        last_folder = ConfigManager.get_last_folder()
        folders = (
            self.user_collections.sync_legacy_last_folder(last_folder)
            if hasattr(self, "user_collections")
            else ([last_folder] if last_folder else [])
        )
        self._restore_passive_last_played_ui()

        if self.load_saved_workspace_mode() == "online":
            # In pure Online mode, skip heavy offline disk/thumbnail scanning on startup and stay on YouTube Online!
            self._deferred_offline_folders = list(folders)
            return

        if len(folders) > 1:
            print(f"🔄 Khôi phục đa thư mục ({len(folders)} nguồn): {folders}")
            QTimer.singleShot(100, lambda f=list(folders): self.load_folders_content(f))
        elif len(folders) == 1:
            print(f"🔄 Khôi phục phiên làm việc: {folders[0]}")
            # Dùng QTimer delay 100ms để giao diện hiện lên xong mới load nhạc
            QTimer.singleShot(100, lambda f=folders[0]: self.load_folder_content(f))
        else:
            print("🆕 Chưa có thư mục cũ, chờ người dùng chọn.")

    def _update_mode(self, mode):
        self.sub_layer.set_mode(mode)
        self.config["mode"] = mode.value
        self.save_config()
        self._rearm_subtitle_clock()
        if mode != SubtitleMode.OFF and self.sub_layer.enable_render and self.sub_layer.subtitles:
            self.sub_layer.update_position(self.authoritative_subtitle_position_ms())

    def _schedule_config_save(self, delay_ms: int = 160):
        timer = getattr(self, "_config_save_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.save_config)
            self._config_save_timer = timer
        timer.start(max(0, int(delay_ms)))

    def _on_outline_changed(self, enabled, width, color):
        self.config["outline_enabled"] = enabled
        self.config["outline_width"] = width
        self.config["outline_color"] = color
        self.sub_layer.apply_style(
            outline_enabled=enabled,
            outline_width=width,
            outline_color=color,
        )
        self._schedule_config_save()

    def _on_shadow_changed(self, enabled, alpha):
        self.config["shadow_enabled"] = enabled
        self.config["shadow_alpha"] = alpha
        self.sub_layer.apply_style(
            shadow_enabled=enabled,
            shadow_alpha=alpha,
        )
        self._schedule_config_save()

    def _save_setting(self, key, value):
        # 1. Lưu vào biến config
        self.config[key] = value
        # 2. Cập nhật Layer ngay lập tức hoặc xử lý đặc biệt
        if key == "font_size":
            self.sub_layer.apply_style(font_size=value)
        elif key == "font_color":
            self.sub_layer.apply_style(color=value)
        elif key == "bg_color":
            self.sub_layer.apply_style(bg_color=value)
        elif key == "bg_opacity":
            self.sub_layer.apply_style(bg_opacity=value)
        elif key in ("outline_enabled", "outline_width", "outline_color"):
            self.sub_layer.apply_style(**{key: value})
        elif key in ("shadow_enabled", "shadow_alpha"):
            self.sub_layer.apply_style(**{key: value})
        elif key == "fade_enabled":
            self.sub_layer.set_fade_enabled(value)
        elif key == "phonetic_enabled":
            self.sub_layer.set_phonetic_enabled(bool(value))
        elif key == "word_karaoke_enabled":
            self.sub_layer.set_word_karaoke_enabled(bool(value))
        elif key == "lock_position":
            pass
        
        # 3. Ghi ra file (debounce nhẹ cho slider kéo liên tục, ghi ngay cho nút rời rạc)
        if key in ("font_size", "bg_opacity", "outline_width", "shadow_alpha"):
            self._schedule_config_save()
        else:
            self.save_config()

    def set_fade_enabled(self, enabled: bool):
        # 1. Gọi trực tiếp vào sub_layer
        if hasattr(self, 'sub_layer'):
            self.sub_layer.set_fade_enabled(enabled)
        
        # 2. Lưu vào config và ghi ra file settings.json
        self._save_setting("fade_enabled", enabled)

    def set_phonetic_enabled(self, enabled: bool):
        flag = bool(enabled)
        if hasattr(self, 'sub_layer'):
            self.sub_layer.set_phonetic_enabled(flag)
        self._save_setting("phonetic_enabled", flag)

    def set_word_karaoke_enabled(self, enabled: bool):
        import copy as _copy
        flag = bool(enabled)
        if flag:
            # Snapshot normal watching style once so turning Karaoke OFF restores exact user settings
            if "_pre_karaoke_style" not in self.config:
                self.config["_pre_karaoke_style"] = {
                    "font_size": int(self.config.get("font_size", getattr(self.sub_layer, "current_font_size", 24))),
                    "font_color": str(self.config.get("font_color", getattr(self.sub_layer, "current_color", "#FFFF00"))),
                    "bg_color": str(self.config.get("bg_color", getattr(self.sub_layer, "current_bg_color", "#000000"))),
                    "bg_opacity": float(self.config.get("bg_opacity", getattr(self.sub_layer, "current_bg_opacity", 0.5))),
                    "outline_enabled": bool(self.config.get("outline_enabled", getattr(self.sub_layer, "use_outline", True))),
                    "outline_width": int(self.config.get("outline_width", getattr(self.sub_layer, "outline_width", 4))),
                    "outline_color": str(self.config.get("outline_color", getattr(self.sub_layer, "outline_color", "#000000"))),
                    "shadow_enabled": bool(self.config.get("shadow_enabled", getattr(self.sub_layer, "use_shadow", True))),
                    "shadow_alpha": int(self.config.get("shadow_alpha", getattr(self.sub_layer, "shadow_alpha", 160))),
                    "fade_enabled": bool(self.config.get("fade_enabled", getattr(self.sub_layer, "use_fade_effect", True))),
                    "phonetic_enabled": bool(self.config.get("phonetic_enabled", getattr(self.sub_layer, "phonetic_enabled", False))),
                    "subtitle_effects": _copy.deepcopy(self.config.get("subtitle_effects")),
                }
            base_snap = self.config["_pre_karaoke_style"]
            karaoke_size = min(56, max(int(base_snap.get("font_size", 24)) + 8, 32))
            cur_fx = normalize_options(self.config.get("subtitle_effects"))
            if not cur_fx.get("enabled") or cur_fx.get("trail") == "none":
                spec = STUDIO_PROFILES["amll_silk_pro"]
                fx_opts = normalize_options(dict(spec["subtitle_effects"], color="fire_gold"))
                self.config["font_color"] = "#FEF08A"
                self.config["bg_color"] = spec["bg_color"]
                self.config["bg_opacity"] = 0.0
                self.config["outline_enabled"] = True
                self.config["outline_width"] = 3
                self.config["outline_color"] = "#090D16"
                self.config["shadow_enabled"] = True
                self.config["shadow_alpha"] = 205
                self.config["fade_enabled"] = True
                self.config["subtitle_effects"] = fx_opts
            self.config["font_size"] = karaoke_size
            self.config["word_karaoke_enabled"] = True
            self.config["phonetic_enabled"] = True
            self.save_config()

            if hasattr(self, "sub_layer"):
                self.sub_layer.set_phonetic_enabled(True)
                self.sub_layer.set_word_karaoke_enabled(True)
                self.sub_layer.apply_style(
                    font_size=self.config["font_size"],
                    color=self.config.get("font_color", "#FEF08A"),
                    bg_color=self.config.get("bg_color", "#0B1120"),
                    bg_opacity=self.config.get("bg_opacity", 0.0),
                    outline_enabled=self.config.get("outline_enabled", True),
                    outline_width=self.config.get("outline_width", 3),
                    outline_color=self.config.get("outline_color", "#090D16"),
                    shadow_enabled=self.config.get("shadow_enabled", True),
                    shadow_alpha=self.config.get("shadow_alpha", 205),
                    fade_enabled=self.config.get("fade_enabled", True),
                )
                self.sub_layer._subtitle_effects.configure(self.config.get("subtitle_effects"))
                self.sub_layer.update_position(self.sub_layer._current_ms_cache)
                self.sub_layer.update()
            if hasattr(self, "subsettings_panel"):
                self.subsettings_panel.sync_ui(self.config)
                if self.subsettings_panel.isVisible():
                    self.subsettings_panel.effects_panel.play_preview()
            if hasattr(self, "_show_status"):
                self._show_status(f"🎤 Chế độ Karaoke: Bật (cỡ chữ {karaoke_size}px · hiệu ứng ★ Đề xuất)")
        else:
            prev = self.config.pop("_pre_karaoke_style", None)
            restored_phonetic = bool(self.config.get("phonetic_enabled", False))
            if isinstance(prev, dict):
                for k in (
                    "font_size", "font_color", "bg_color", "bg_opacity",
                    "outline_enabled", "outline_width", "outline_color",
                    "shadow_enabled", "shadow_alpha", "fade_enabled",
                ):
                    if k in prev:
                        self.config[k] = prev[k]
                if "phonetic_enabled" in prev:
                    restored_phonetic = bool(prev["phonetic_enabled"])
                    self.config["phonetic_enabled"] = restored_phonetic
                if prev.get("subtitle_effects") is None:
                    self.config.pop("subtitle_effects", None)
                else:
                    self.config["subtitle_effects"] = prev["subtitle_effects"]
            self.config["word_karaoke_enabled"] = False
            self.save_config()

            if hasattr(self, "sub_layer"):
                self.sub_layer.set_phonetic_enabled(restored_phonetic)
                self.sub_layer.set_word_karaoke_enabled(False)
                self.sub_layer.apply_style(
                    font_size=self.config.get("font_size", 24),
                    color=self.config.get("font_color", "#FFFF00"),
                    bg_color=self.config.get("bg_color", "#000000"),
                    bg_opacity=self.config.get("bg_opacity", 0.5),
                    outline_enabled=self.config.get("outline_enabled", True),
                    outline_width=self.config.get("outline_width", 4),
                    outline_color=self.config.get("outline_color", "#000000"),
                    shadow_enabled=self.config.get("shadow_enabled", True),
                    shadow_alpha=self.config.get("shadow_alpha", 160),
                    fade_enabled=self.config.get("fade_enabled", True),
                )
                self.sub_layer._subtitle_effects.configure(self.config.get("subtitle_effects"))
                self.sub_layer.update_position(self.sub_layer._current_ms_cache)
                self.sub_layer.update()
            if hasattr(self, "subsettings_panel"):
                self.subsettings_panel.sync_ui(self.config)
            if hasattr(self, "_show_status"):
                self._show_status("🎤 Chế độ Karaoke: Tắt (đã khôi phục phụ đề thường)")

    def toggle_phonetic_shortcut(self):
        # Chặn tuyệt đối khi thu nhỏ xuống Taskbar, Dynamic Island MiniPlayer, hoặc chế độ video góc nhỏ (mini)
        if self.isMinimized() or not self.isVisible() or not self.isActiveWindow():
            return
        if getattr(self, "is_mini_mode", False):
            return
        if getattr(self, "video_mode", "mini") == "mini":
            return
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return
        if self._is_text_input_focused():
            return
        cur = bool(getattr(getattr(self, "sub_layer", None), "phonetic_enabled", False))
        new_flag = not cur
        self.set_phonetic_enabled(new_flag)
        panel = getattr(self, "subsettings_panel", None)
        if panel is not None and hasattr(panel, "chk_phonetic"):
            panel.chk_phonetic.blockSignals(True)
            panel.chk_phonetic.setChecked(new_flag)
            panel.chk_phonetic.blockSignals(False)
        if hasattr(self, "_show_status"):
            state_txt = "Bật" if new_flag else "Tắt"
            self._show_status(f"🔤 Phiên âm trên cùng (Romaji / Pinyin): {state_txt}")
        
    def _apply_studio_subtitle_profile(self, profile_key: str):
        """Áp dụng trọn bộ cấu hình Studio Editor một chạm với cỡ chữ đồng nhất."""
        spec = STUDIO_PROFILES.get(profile_key)
        if not spec:
            return
        effects_opts = normalize_options(spec.get('subtitle_effects'))
        self.config["font_color"] = spec["font_color"]
        self.config["bg_color"] = spec["bg_color"]
        self.config["bg_opacity"] = spec["bg_opacity"]
        self.config["outline_enabled"] = spec["outline_enabled"]
        self.config["outline_width"] = spec["outline_width"]
        self.config["outline_color"] = spec["outline_color"]
        self.config["shadow_enabled"] = spec["shadow_enabled"]
        self.config["shadow_alpha"] = spec["shadow_alpha"]
        self.config["fade_enabled"] = spec["fade_enabled"]
        self.config.pop("subtitle_hierarchy", None)
        self.config["subtitle_effects"] = effects_opts
        self.save_config()

        self.sub_layer.apply_style(
            color=spec["font_color"],
            bg_color=spec["bg_color"],
            bg_opacity=spec["bg_opacity"],
            outline_enabled=spec["outline_enabled"],
            outline_width=spec["outline_width"],
            outline_color=spec["outline_color"],
            shadow_enabled=spec["shadow_enabled"],
            shadow_alpha=spec["shadow_alpha"],
            fade_enabled=spec["fade_enabled"],
        )
        self.sub_layer._subtitle_effects.configure(effects_opts)
        self.sub_layer.update_position(self.sub_layer._current_ms_cache)
        self.subsettings_panel.sync_ui(self.config)
        self.subsettings_panel.effects_panel.play_preview()

    def _reset_defaults(self):
        # Reset về mặc định
        defaults = {
            "mode": "en_vi",
            "font_size": 24,
            "font_color": "#FFFF00",
            "bg_color": "#000000",
            "bg_opacity": 0.5,
            # Viền & bóng
            "outline_enabled": True,
            "outline_width": 4,
            "outline_color": "#000000",
            "shadow_enabled": True,
            "shadow_alpha": 160,
            # Khóa vị trí
            "lock_position": False,
            "fade_enabled": True
        }
        self.config = defaults
        self.save_config()

        # Update Layer
        self.sub_layer.set_mode(SubtitleMode.EN_VI)
        self.sub_layer.apply_style(
            font_size=defaults["font_size"],
            color=defaults["font_color"],
            bg_color=defaults["bg_color"],
            bg_opacity=defaults["bg_opacity"],
            outline_enabled=defaults["outline_enabled"],
            outline_width=defaults["outline_width"],
            outline_color=defaults["outline_color"],
            shadow_enabled=defaults["shadow_enabled"],
            shadow_alpha=defaults["shadow_alpha"],
        )
        self.sub_layer.set_locked(defaults["lock_position"])
        self.sub_layer.set_fade_enabled(defaults["fade_enabled"])
        self.sub_layer.set_phonetic_enabled(False)
        self.sub_layer.set_word_karaoke_enabled(False)
        self._rearm_subtitle_clock()
        # Đồng bộ lại panel
        self.subsettings_panel.sync_ui(self.config)

    def load_config(self):
        data = self.load_full_config()
        appearance = data.get('appearance', data)  # flat appearance or backward compat
        return appearance if isinstance(appearance, dict) else {}

    def load_full_config(self):
        from core.atomic_json import read_json_utf8
        data = read_json_utf8(self.settings_file, default={})
        return data if isinstance(data, dict) else {}

    def save_config(self):
        from core.atomic_json import write_json_atomic
        full_data = self.load_full_config()
        full_data['appearance'] = self.config
        write_json_atomic(self.settings_file, full_data, indent=4, ensure_ascii=False)
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and not getattr(yt, "_shutting_down", False) and hasattr(yt, "apply_subtitle_style"):
            yt.apply_subtitle_style(dict(getattr(self, "config", {}) or {}))
            
    def update_media_grid(self, media_items):
        if not media_items:
            self.clear_grid()
            return

        # Sắp xếp
        media_items.sort(key=lambda x: x.mtime or 0, reverse=True)

        # 2. Lấy trang đang hiện (không gọi QApplication.processEvents để tránh lỗi tái nhập)
        current_page = self.content_stack.currentWidget()
        
        if hasattr(current_page, 'grid_layout'):
            # Trỏ tham chiếu
            self.grid_layout = current_page.grid_layout
            self.scroll_area = current_page.scroll_area
            
            # 3. Dọn dẹp grid hiện tại
            self.clear_grid() 

            # 4. Gán danh sách chờ
            self.media_items = media_items
            if current_page is self.library_page:
                self.pending_items = []
                library_grid(self, current_page).load(media_items)
                return
            self.pending_items = media_items.copy() # Quan trọng: phải gán ở đây

            # 5. Bắt đầu nạp
            self.load_next_batch()
        else:
            print("⚠️ Không tìm thấy Grid Layout!")
    
    def clear_grid(self):
        """Xóa sạch Grid một cách êm ái và an toàn"""
        virtual = getattr(getattr(self, 'library_page', None), '_library_grid_view', None)
        if virtual is not None and getattr(self, 'grid_layout', None) is virtual.layout:
            self.pending_items = []
            virtual.clear()
            if hasattr(self, 'search_input'):
                self.search_input.clear()
            self.scroll_area.verticalScrollBar().setValue(0)
            return
        
        # 1. Ngắt mạch nạp dữ liệu cũ (QUAN TRỌNG NHẤT)
        # Để hàm load_next_batch đang chạy dở sẽ tự dừng lại
        if not hasattr(self, 'scroll_area') or self.scroll_area is None:
            return
        self.pending_items = [] 
        
        # 2. Tắt vẽ
        self.scroll_area.setUpdatesEnabled(False)
        
        # 3. Xóa widget trong layout
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        
        # 4. Dọn dẹp danh sách quản lý
        self.grid_widgets.clear()
        self._home_cards_order = []
        if hasattr(self, 'home_page') and hasattr(self.home_page, '_home_empty_label'):
            self.home_page._home_empty_label = None
        if hasattr(self, 'card_map'):
            self.card_map.clear()
            
        # 5. Reset UI phụ trợ
        if hasattr(self, 'search_input'):
            self.search_input.clear() # Xóa chữ tìm kiếm cũ

        # 6. Đưa thanh cuộn về đỉnh (để thư mục mới bắt đầu từ trên cùng)
        self.scroll_area.verticalScrollBar().setValue(0)
        
        # 7. Bật lại vẽ (để nhỡ thư mục mới rỗng thì giao diện vẫn cập nhật trạng thái trắng)
        self.scroll_area.setUpdatesEnabled(True)
        self.card_map = {} 
        self.grid_widgets = [] # List cũ vẫn giữ để fallback
    
    def add_card_to_grid(self, card_widget):
        """
        Tính toán vị trí (row, col) cho card mới và thêm vào layout.
        """
        # 1. Tính số cột dựa trên chiều rộng hiện tại của trang đang mở
        viewport_width = self.scroll_area.viewport().width()
        min_card_width = 230 
        cols = max(1, viewport_width // min_card_width)
        
        # 2. Đảm bảo tất cả các cột tiềm năng đều có stretch bằng nhau (chỉ cần chạy 1 lần hoặc chạy lại nếu cols đổi)
        for c in range(cols):
            self.grid_layout.setColumnStretch(c, 1)
        
        # 3. Tính vị trí dựa trên tổng số item hiện có trong grid của trang đó
        index = self.grid_layout.count()
        row, col = divmod(index, cols)
        
        self.grid_layout.addWidget(card_widget, row, col)
        
        # 🔥 QUAN TRỌNG: Đảm bảo cột này cũng được co giãn
        self.grid_layout.setColumnStretch(col, 1)
        
    def load_folders_content(self, folders):
        """Quét gộp nhiều thư mục nguồn song song trên luồng ngầm, khử trùng lặp theo media_id."""
        if self.refresh_paused:
            return
        valid_folders = [str(p) for p in (folders or []) if p and os.path.isdir(str(p))]
        if not valid_folders:
            self.clear_grid()
            if hasattr(self, "watcher"):
                watched = self.watcher.directories()
                if watched:
                    self.watcher.removePaths(watched)
            self.current_watched_folder = ""
            self._folder_scan_completed([])
            return

        if len(valid_folders) == 1:
            self.load_folder_content(valid_folders[0])
            return

        self.clear_grid()
        if not hasattr(self, "watcher"):
            self.watcher = QFileSystemWatcher()
            self.watcher.directoryChanged.connect(self.on_folder_changed)
        old_dirs = self.watcher.directories()
        if old_dirs:
            self.watcher.removePaths(old_dirs)
        self.watcher.addPaths(valid_folders)
        self.current_watched_folder = valid_folders[0]

        if not hasattr(self, "_folder_scan_queue"):
            from control.library_scan import LibraryScanQueue
            self._folder_scan_queue = LibraryScanQueue(self.media_library, self)
            self._folder_scan_queue.completed.connect(self._folder_scan_completed)
            self._folder_scan_queue.failed.connect(self._folder_scan_failed)
        self._folder_scan_queue.request(list(valid_folders))

    #lưu vị trí foulder chưa mp4,... cũ
    def load_folder_content(self, folder_path):
        """
        Load nội dung thư mục. 
        """
        if self.refresh_paused:
            return
        if not folder_path: return
        
        # --- BƯỚC 1: DỌN DẸP SẠCH SẼ TRƯỚC TIÊN ---
        # Phải gọi cái này đầu tiên để ngắt mọi tiến trình cũ
        self.clear_grid() 
        
        # 0. Cập nhật UI đường dẫn
        if hasattr(self, 'input_le'):
            self.input_le.setText(folder_path)

        # 1. SETUP WATCHER (xóa sạch toàn bộ đường dẫn cũ tránh rò rỉ multi-folder)
        if not hasattr(self, 'watcher'):
            self.watcher = QFileSystemWatcher()
            self.watcher.directoryChanged.connect(self.on_folder_changed)

        old_dirs = self.watcher.directories()
        if old_dirs:
            self.watcher.removePaths(old_dirs)
        self.watcher.addPath(folder_path)
        self.current_watched_folder = folder_path

        # 2. GỌI MEDIA LIBRARY (Scan file mới)
        if not hasattr(self, '_folder_scan_queue'):
            from control.library_scan import LibraryScanQueue
            self._folder_scan_queue = LibraryScanQueue(self.media_library, self)
            self._folder_scan_queue.completed.connect(self._folder_scan_completed)
            self._folder_scan_queue.failed.connect(self._folder_scan_failed)
        self._folder_scan_queue.request(folder_path)

    def _folder_scan_failed(self, message):
        print(f"Lỗi scan: {message}")
        self._folder_scan_completed([])

    def _folder_scan_completed(self, scanned_items):
        if self.refresh_paused:
            return
        had_prior_items = bool(getattr(self, 'all_media_items', None))
        self.all_media_items = scanned_items
        self.media_items = scanned_items
        if not scanned_items and hasattr(self, 'foryou_page'):
            self.foryou_page.load_playlist([])
        
        # 3. SAU KHI SCAN XONG:
        if self.all_media_items:
            # 1. Sắp xếp trước để trang For You nhận danh sách đúng thứ tự mới nhất
            self.all_media_items.sort(key=lambda x: x.mtime if x.mtime else 0, reverse=True)
            
            # 2. ĐẨY DỮ LIỆU SANG FOR YOU TẠI ĐÂY (Vị trí mới)
            if hasattr(self, 'foryou_page'): 
                print("🚀 Đang đẩy dữ liệu vào trang For You...")
                self._set_foryou_queue_playlist(None, "")
                self.foryou_page.load_playlist(self.all_media_items)
            else:
                print("⚠️ Vẫn không tìm thấy biến self.foryou_page")

            # 3. Cập nhật dữ liệu cho Controller và vẽ Grid chính
            # Nếu người dùng đang mở Bộ sưu tập (5) hoặc Lịch sử (6) (VD: vừa thêm/quét lại thư mục),
            # giữ nguyên tab hiện tại để không giật màn hình về Trang chủ.
            cur_stack_idx = self.content_stack.currentIndex() if hasattr(self, 'content_stack') else 0
            if cur_stack_idx == 7 or getattr(self, "_workspace_mode", "both") == "online":
                # Never hijack the screen away from YouTube Online or hide the user's navigation!
                if hasattr(self, 'content_ctrl'):
                    self.content_ctrl.all_items = self.all_media_items
            elif cur_stack_idx in (5, 6):
                if hasattr(self, 'content_ctrl'):
                    self.content_ctrl.all_items = self.all_media_items
                if cur_stack_idx == 5 and hasattr(self, 'collections_page'):
                    self.collections_page.refresh_all()
                    self.collections_page.refresh_folders_ui()
                elif cur_stack_idx == 6 and hasattr(self, 'history_page'):
                    self.history_page.refresh_view()
            elif cur_stack_idx in (1, 2, 3) or (
                cur_stack_idx == 4 and not getattr(self, "_pending_offline_home_reveal", False)
            ):
                # Keep user on For You / Library / Download / Settings instead of hijacking back to Home on background scans.
                if hasattr(self, 'content_ctrl'):
                    self.content_ctrl.all_items = self.all_media_items
                if cur_stack_idx == 2 and hasattr(self, 'library_page'):
                    library_grid(self, self.library_page).load(self.all_media_items)
            else:
                self._pending_offline_home_reveal = False
                self.content_ctrl.set_new_data(self.all_media_items)
                self.sidebar.setCurrentRow(0)
                if hasattr(self, "sidebar_container"):
                    self.sidebar_container.show()
                if hasattr(self, "top_toolbar_container"):
                    self.top_toolbar_container.show()
                if hasattr(self, "playback_bar") and not self.isFullScreen():
                    self.playback_bar.show()

        # Nạp dữ liệu vào hàng chờ (SAU KHI ĐÃ CLEAR GRID)
        #self.pending_items = self.media_items.copy()
        
        # Bắt đầu bắn
        #self.load_next_batch()
        
        # 🔥 QUAN TRỌNG: KÍCH HOẠT QUÉT THUMBNAIL NGẦM 🔥
        # Sau khi UI bắt đầu load, ta ra lệnh cho Worker chạy ngầm
        if self.app_controller:
            print(f"🚀 Bắt đầu quét thumbnail cho {len(self.media_items)} file...")
            self.app_controller.start_thumbnail_scan()
        
    def on_folder_changed(self, path):
        """Xử lý khi file trong thư mục bị thay đổi"""
        if self.refresh_paused:
            return
        print(f"🔄 Phát hiện thay đổi file tại: {path}")
        
        # Dùng QTimer(self) duy nhất để debounce tránh rò rỉ đối tượng khi copy nhiều file
        self._watched_changed_path = path
        timer = getattr(self, 'update_timer', None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)

            def _reload():
                folders = self.user_collections.get_folders() if hasattr(self, "user_collections") else []
                if len(folders) > 1:
                    self.load_folders_content(folders)
                else:
                    self.load_folder_content(getattr(self, '_watched_changed_path', path))

            timer.timeout.connect(_reload)
            self.update_timer = timer
        timer.start(1500)
    
    #Logic tìm kiếm 
    def filter_grid(self, text):
        """Lọc video và xếp lại Grid dựa trên trang hiện tại"""
        current_page = self.content_stack.currentWidget()
        if not current_page:
            return
        virtual = getattr(current_page, '_library_grid_view', None)
        if virtual is not None:
            virtual.filter(text)
            return
        self._apply_home_grid_view(query_text=text)
     
    #vị trí
    def update_video_location(self, mode="mini"):
        self.playback_bar.mini_video_dock.bind(self.video_display)
        if mode == "mini":
            self.playback_bar.mini_video_dock.prepare_media()
        # 1. Chặn update trùng lặp (nhưng luôn đồng bộ Hi-Fi Audio Stage nếu đổi giữa nhạc & video)
        if hasattr(self, "video_mode") and self.video_mode == mode:
            current = self.content_stack.currentWidget()
            is_foryou = (hasattr(self, 'foryou_page') and current == self.foryou_page)

            if is_foryou and self.video_display.parent() == self.foryou_page.video_container:
                self._sync_audio_hifi_stage()
                return
            if not is_foryou and self.video_display.parent() == self.playback_bar.video_mini_placeholder:
                self._sync_audio_hifi_stage()
                return

        self.video_mode = mode

        try:
            sub = getattr(self, 'sub_layer', None)

            # =====================================================
            # 1. CHẾ ĐỘ LARGE (RẠP HÁT/ FULLSCREEN)
            # =====================================================
            if mode == "large":
                self.browser_widget.hide()
                self.video_container.show()
                self.playback_bar.set_mini_video_visible(False)

                # Setup Video
                self.video_display.setParent(self.video_container)
                self.video_main_layout.addWidget(self.video_display, 0, 0)
                self.video_display.setMinimumSize(0, 0)
                self.video_display.setMaximumSize(16777215, 16777215)

                # --- [FIX QUAN TRỌNG] ---
                if sub:
                    # Reset hoàn toàn trạng thái sub khi vào large
                    sub.setParent(self)
                    if hasattr(sub, 'reset_anchor_state'): sub.reset_anchor_state()
                    if hasattr(sub, '_custom_rect'): sub._custom_rect = None
                    if hasattr(sub, 'set_anchor_rect'): sub.set_anchor_rect(None)
                    
                    # Giữ kích thước gọn theo chữ, tránh giãn toàn màn hình gây giật DWM
                    sub.adjustSize()
                    sub.enable_render = True
                    sub.show()
                    sub.raise_()

                    if hasattr(sub, 'recalc_position'):
                        sub.recalc_position()
                    self.sync_subtitle_margin()
                    self._rearm_subtitle_clock()
                    sub.update_position(self.authoritative_subtitle_position_ms())

            # =====================================================
            # 1.5. CHẾ ĐỘ NORMAL (FOR YOU WINDOWED)
            # =====================================================
            elif mode == "normal":
                self.browser_widget.show()
                self.video_container.hide()               
                self.playback_bar.set_mini_video_visible(False)

                # 2. GẮN VIDEO VÀO FOR YOU
                self.video_display.setParent(self.foryou_page.video_container)

                # 3. FIX LỖI VIDEO BÉ (Reset cực mạnh)
                # Gỡ bỏ hoàn toàn FixedSize cũ (quan trọng nhất)
                self.video_display.setMinimumSize(0, 0)
                self.video_display.setMaximumSize(16777215, 16777215)
                self.video_display.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                
                self.video_display.show()

                if sub:
                    # BƯỚC QUAN TRỌNG NHẤT: Cắt đứt quan hệ cha con
                    sub.setParent(None) 
                    
                    # Biến nó thành một Window độc lập, không viền, luôn nằm trên
                    sub.setWindowFlags(
                        Qt.WindowType.FramelessWindowHint | 
                        Qt.WindowType.WindowStaysOnTopHint |
                        Qt.WindowType.WindowDoesNotAcceptFocus |
                        Qt.WindowType.Tool          # Để không hiện icon ở Taskbar
                    )
                    
                    # Sau khi setWindowFlags thường Widget sẽ bị ẩn, phải show lại
                    sub.show() 
                    
                # Gọi hàm setup_content của ForYouPage như bác đang làm
                self.foryou_page.setup_content(self.video_display, sub)
        
            # =====================================================
            # 2. CHẾ ĐỘ MINI
            # =====================================================
            else: # mode == "mini" hoặc bất cứ cái gì khác
                self.browser_widget.show()
                self.video_container.hide()
                self.playback_bar.set_mini_video_visible(True)

                self.video_display.setParent(self.playback_bar.video_mini_placeholder)
                self.playback_bar.video_mini_layout.addWidget(self.video_display)
                self.video_display.setFixedSize(140, 80)
                self.video_display.show()

                if sub:
                    sub.setParent(self)
                    if hasattr(sub, 'reset_anchor_state'): sub.reset_anchor_state()
                    if hasattr(sub, '_custom_rect'): sub._custom_rect = None
                    if hasattr(sub, 'set_anchor_rect'): sub.set_anchor_rect(None)

                    sub.enable_render = False
                    sub.hide()

            # Luôn đảm bảo video hiện (hoặc Hi-Fi Audio Stage nếu là file thuần âm thanh ở chế độ Large)
            self.video_display.raise_()
            self._sync_audio_hifi_stage()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
                self.ai_progress_bar.sync_overlay_geometry(restack=True)

        except Exception as e:
            print(f"Lỗi update video: {e}")
    
    def manage_video_state(self, target_mode="normal"):
        # --- SETUP BIẾN CỤC BỘ (Cho gọn code) ---
        current_index = self.content_stack.currentIndex()
        is_foryou_tab = (current_index == 1)
        sub = getattr(self, 'sub_layer', None)
        vid = self.video_display 
        
        # Lấy placeholder an toàn
        bar_placeholder = None
        if hasattr(self.playback_bar, 'video_mini_placeholder'):
            bar_placeholder = self.playback_bar.video_mini_placeholder

        self.video_mode = target_mode
        state_gen = int(getattr(self, "_video_state_gen", 0)) + 1
        self._video_state_gen = state_gen

        # Hàm nội bộ để hiển thị cuối cùng (chặn timer cũ khi đổi tab nhanh; không đè QVideoWidget đen lên AudioHiFiStage)
        def final_show():
            if getattr(self, "_video_state_gen", 0) != state_gen:
                return
            item = getattr(self, "current_media_item", None)
            from ui.library_grid_view import _is_audio_media
            is_audio = item is not None and _is_audio_media(item)
            if not is_audio:
                vid.setVisible(True)
                vid.raise_()
            self._sync_audio_hifi_stage()
            if sub and getattr(self, "video_mode", "mini") != "mini":
                sub.show()
                sub.raise_()
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
                self.ai_progress_bar.sync_overlay_geometry(restack=True)

        # =============================================================
        # TRƯỜNG HỢP 1: FOR YOU (Giữ nguyên logic FIX MẤT HÌNH)
        # =============================================================
        if is_foryou_tab and target_mode == "normal":
            if not self.isFullScreen():
                self.showMaximized()

            # 1. Xử lý Playback Bar: Bóp về 0
            self.playback_bar.set_mini_video_visible(False)
            if bar_placeholder:
                bar_placeholder.setFixedWidth(0)
                bar_placeholder.hide()

            # 2. Xử lý Container: Ẩn Large, Hiện Browser
            self.browser_widget.show()
            self.video_container.hide()

            # 3. Reset Video Widget (Logic cốt lõi giữ nguyên)
            vid.setParent(None) 
            vid.setMinimumSize(0, 0)
            vid.setMaximumSize(16777215, 16777215)
            # Giữ nguyên Policy Ignored (Quan trọng cho layout ForYou)
            vid.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

            # 4. Gắn vào For You
            self.foryou_page.setup_content(vid, sub)

            # 5. Hiển thị & Fix Layout (Giữ nguyên các Timer thần thánh)
            vid.show()
            vid.raise_()
            self.video_mode = "normal"
            self._sync_audio_hifi_stage()

            if sub:
                sub._user_moved = False
                sub._rel_x_offset = 0
                sub._rel_y_from_bottom = 0
                sub.enable_render = True
                self._rearm_subtitle_clock()

                def _reveal_foryou_sub(g=state_gen):
                    if getattr(self, "_video_state_gen", 0) == g and getattr(self, "video_mode", "") == "normal":
                        sub.show()
                        self._rearm_subtitle_clock()
                        sub.update_position(self.authoritative_subtitle_position_ms())

                QTimer.singleShot(310, _reveal_foryou_sub)

            QTimer.singleShot(250, final_show)
            return

        # =============================================================
        # TRƯỜNG HỢP 2: HOME / LIBRARY / LARGE MODE
        # =============================================================
        else:
            # 1. Thu hồi Video về container gốc (Soft Reset)
            # Logic này quan trọng để tránh update_video_location bị loạn parent
            if vid.parent() != self.video_container:
                vid.setParent(self.video_container)
                vid.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                vid.show()

            # 2. Trả lại hiện trạng cho Bar
            if bar_placeholder:
                bar_placeholder.setFixedWidth(140)
                bar_placeholder.show()

            # 3. Xử lý hiển thị Container
            if target_mode == "large":
                self.browser_widget.hide()
                self.video_container.show()
                if vid.parent() != self.video_container:
                    vid.setParent(self.video_container)
                    vid.show()
            else:
                self.browser_widget.show()
                self.video_container.hide()
                # Mini mode: video_container ẩn hay hiện phụ thuộc logic update_video_location

            # 4. Giữ Sub ở Main Window (để không bị trôi theo video khi chuyển parent)
            if sub and target_mode != "normal":
                if sub.parent() != self:
                    sub.setParent(self)
                    # sub.setWindowFlags(Qt.WindowType.Widget) # Uncomment nếu cần fix lỗi sub trôi nổi

            # 5. Cập nhật vị trí chính thức
            # Gọi hàm này để nó xử lý việc nhét vào Mini Bar hoặc để Fullscreen
            self.update_video_location(target_mode)

            if target_mode == "large" and sub:
                self.sync_subtitle_margin()

            QTimer.singleShot(200, final_show)
                         
    #logic mode trang chủ, ...
    def pause_refresh(self):
        self.refresh_paused = True

    def resume_refresh(self):
        self.refresh_paused = False
        
        # 1. Mở khóa lại menu bên trái để người dùng bấm được các tab khác
        if hasattr(self, 'sidebar'):
            self.sidebar.setEnabled(True)
            
        # 2. Refresh lại danh sách video (giữ nguyên logic 1s của bác)
        folders = self.user_collections.get_folders() if hasattr(self, 'user_collections') else []
        if len(folders) > 1:
            QTimer.singleShot(1000, lambda f=list(folders): self.load_folders_content(f))
        elif hasattr(self, 'current_watched_folder') and self.current_watched_folder:
            QTimer.singleShot(1000, lambda: self.load_folder_content(self.current_watched_folder))
            
        print("🔓 [BẢO VỆ] Hệ thống đã mở khóa và cập nhật video mới.")

    _PAGE_KEY_TO_STACK = {
        "home": 0,
        "for_you": 1,
        "library": 2,
        "download": 3,
        "settings": 4,
        "collections": 5,
        "history": 6,
        "youtube_online": 7,
    }

    def handle_sidebar_click(self, item):
        if item is None:
            return
        row = self.sidebar.row(item)
        page_key = self.sidebar.page_key_at(row) if hasattr(self.sidebar, "page_key_at") else ""
        index = self._PAGE_KEY_TO_STACK.get(page_key, row)
        prev_index = self.content_stack.currentIndex()
        if index == prev_index:
            if index != 7 and getattr(self, "_workspace_mode", "both") != "online" and not self.isFullScreen():
                if hasattr(self, "playback_bar") and self.playback_bar.isHidden():
                    self.playback_bar.show()
                if hasattr(self, "ai_progress_bar") and self.ai_progress_bar._state != "idle":
                    self.ai_progress_bar.resume_with_controls(animate=False)
                if index in (0, 2) and hasattr(self, "top_toolbar_container") and self.top_toolbar_container.isHidden():
                    self.top_toolbar_container.show()
            return
        if prev_index == 7:
            self._yt_benchmark_armed = False
            yt_prev = getattr(self, "youtube_online_page", None)
            if (
                yt_prev is not None
                and not getattr(yt_prev, "_is_pip_mode", False)
                and hasattr(yt_prev, "hide_floating_overlays")
            ):
                yt_prev.hide_floating_overlays()
            self._restore_clean_window_cursor()

        # ===============================================================
        # BƯỚC 0: "NUCLEAR RESET" - TẨY NÃO SUBTITLE TRƯỚC KHI CHUYỂN
        # ===============================================================
        if hasattr(self, 'sub_layer') and self.sub_layer:
            sub = self.sub_layer
            sub.hide()
            sub.enable_render = False
            sub.setParent(self)
            if hasattr(sub, '_custom_rect'): sub._custom_rect = None 
            if hasattr(sub, 'reset_anchor_state'): sub.reset_anchor_state()
            if hasattr(sub, 'set_anchor_rect'): sub.set_anchor_rect(None)

        # ===============================================================
        # BƯỚC 1 & 2: LOGIC UI (khóa repaint nguyên tử khi vào/ra YouTube để chống chớp/nhảy khung)
        # ===============================================================
        atomic_yt_switch = (index == 7 or prev_index == 7)
        if atomic_yt_switch:
            self.setUpdatesEnabled(False)
        try:
            # 👉 GHI NHỚ TRANG HIỆN TẠI (CỰC KỲ QUAN TRỌNG)
            if index == 1:
                self.current_page = 'for_you'
            else:
                self.current_page = 'normal'

            # 1. Xử lý Ẩn/Hiện Toolbar, Sidebar, Margin và Playback Bar TRƯỚC khi đổi stack
            # để trang YouTube hiện ra ngay ở kích thước thật cuối cùng (0 khung nhảy/chụp).
            is_foryou = (index == 1)
            if is_foryou:
                if not self.isMaximized():
                    self._normal_geometry = self.geometry()
                    self._normal_window_state = self.windowState()
                self.top_toolbar_container.hide()
                self.showMaximized()
                if hasattr(self, 'sidebar_container'):
                    if index == 7:
                        self.sidebar_container.hide()
                    else:
                        self.sidebar_container.show()
                    self._sync_sidebar_geometry()
                if hasattr(self, 'grid_main_page') and self.grid_main_page.layout() is not None:
                    if index == 7:
                        self.grid_main_page.layout().setContentsMargins(0, 0, 0, 0)
                    else:
                        self.grid_main_page.layout().setContentsMargins(20, 18, 20, 16)
                if hasattr(self, 'playback_bar'):
                    if index == 7 or getattr(self, "_workspace_mode", "both") == "online":
                        self.playback_bar.hide()
                    else:
                        self.playback_bar.show()
                if hasattr(self, 'ai_progress_bar') and self.ai_progress_bar._state != 'idle':
                    self.ai_progress_bar.reveal_overlay(animate=False)
            else:
                if prev_index == 1 and self._normal_geometry is not None:
                    self.setWindowState(self._normal_window_state)
                    self.setGeometry(self._normal_geometry)
                    self._normal_geometry = None
                    self._normal_window_state = None
                # Chỉ hiện thanh mở thư mục & tìm kiếm chung tại Trang chủ (0) và Thư viện (2)
                if index in (0, 2):
                    self.top_toolbar_container.show()
                else:
                    self.top_toolbar_container.hide()
                if hasattr(self, 'sidebar_container'):
                    if index == 7:
                        self.sidebar_container.hide()
                    else:
                        self.sidebar_container.show()
                    self._sync_sidebar_geometry()
                if hasattr(self, 'grid_main_page') and self.grid_main_page.layout() is not None:
                    if index == 7:
                        self.grid_main_page.layout().setContentsMargins(0, 0, 0, 0)
                    else:
                        self.grid_main_page.layout().setContentsMargins(20, 18, 20, 16)
                if hasattr(self, 'playback_bar'):
                    if index == 7 or getattr(self, "_workspace_mode", "both") == "online":
                        self.playback_bar.hide()
                    else:
                        self.playback_bar.show()
                if hasattr(self, 'ai_progress_bar') and self.ai_progress_bar._state != 'idle':
                    self.ai_progress_bar.reveal_overlay(animate=False)

            if not getattr(self, "_nav_pinned", False):
                self._stop_nav_hover_timers()
                if index == 7:
                    self._set_nav_hover_expanded(False, animate=False)
                elif getattr(self, "_nav_expanded", False):
                    self._nav_hover_suppressed = True
                    self._set_nav_hover_expanded(False, animate=True)

            # 2. Chuyển trang
            self.content_stack.setCurrentIndex(index)

            # ===============================================================
            # BƯỚC 3: ĐIỀU HƯỚNG
            # ===============================================================
            if hasattr(self, 'content_ctrl'):
                if index == 0: self.content_ctrl.switch_to_home()
                elif index == 1: self.content_ctrl.switch_to_foryou()
                elif index == 2: self.content_ctrl.switch_to_library()
                elif index == 3: self.content_ctrl.switch_to_download()
                elif index == 4: self.content_ctrl.switch_to_settings()
                elif index == 5: self.content_ctrl.switch_to_collections()
                elif index == 6: self.content_ctrl.switch_to_history()
                elif index == 7: self.content_ctrl.switch_to_youtube_online()

            # 4. Cập nhật vị trí video & sub ngay lập tức (switch_to_foryou bỏ qua gọi đúp nếu đã ở normal)
            desired_mode = "normal" if index == 1 else "mini"
            if getattr(self, "video_mode", None) != desired_mode:
                self.manage_video_state(desired_mode)
        finally:
            if atomic_yt_switch:
                self.setUpdatesEnabled(True)
            if hasattr(self, "ai_progress_bar") and self.ai_progress_bar.isVisible():
                QTimer.singleShot(0, self, self.ai_progress_bar.sync_overlay_geometry)
            
    
    def _sync_playing_card_highlights(self, media_id):
        """Highlight the currently playing track across Library and Home MediaCards."""
        self._playing_media_id = media_id
        lib_page = getattr(self, "library_page", None)
        if lib_page is not None:
            lib_page._pending_playing_media_id = media_id
            lib_virtual = getattr(lib_page, "_library_grid_view", None)
            if lib_virtual is not None:
                lib_virtual.set_playing_media_id(media_id)
        home_page = getattr(self, "home_page", None)
        if home_page is not None and hasattr(home_page, "grid_container"):
            for card in home_page.grid_container.findChildren(MediaCard):
                try:
                    card.set_active(bool(media_id and card.id == media_id))
                except RuntimeError:
                    pass

    def sync_to_foryou(self, media_item):
        """Đồng bộ thông tin bài hát sang trang For You"""
        if hasattr(self, 'foryou_page'): 
            try:
                # 1. Cập nhật Tên/Ca sĩ (Metadata)
                self.foryou_page.update_art(media_item)
                
                # 2. Highlight bài hát trên playlist (nếu đã load)
                # Chỉ gọi nếu ForYou page có dữ liệu
                if self.foryou_page.all_items_data:
                    self.foryou_page.mark_playing_item(media_item.id)
                
            except Exception as e:
                print(f"Sync ForYou Error: {e}")
       
    def refresh_home(self):
        """Lấy 20 video ngẫu nhiên từ kho gốc và nạp"""
        if not hasattr(self, 'all_media_items') or not self.all_media_items:
            return
        
        # Bốc ngẫu nhiên 20 ông từ danh sách gốc
        sampled_data = random.sample(self.all_media_items, min(len(self.all_media_items), 20))
        
        # Gọi hàm nạp batch mà bác vừa sửa
        self.update_media_grid(sampled_data)

    def refresh_library(self):
        """Nạp toàn bộ video từ kho gốc"""
        if not hasattr(self, 'all_media_items') or not self.all_media_items:
            return
            
        # Nạp toàn bộ danh sách gốc
        self.update_media_grid(self.all_media_items)
        
    def on_playlist_item_clicked(self, media_item):
        self.on_media_clicked(media_item) # Phát nhạc (giữ nguyên)
        self.sync_to_foryou(media_item)    # Cập nhật số 2/615 (gọi thêm)

    # =========================================================================
    # ❤️ YÊU THÍCH, PLAYLIST, MENU NGỮ CẢNH & SMART RESUME
    # =========================================================================
    def _sync_current_favorite_visual(self):
        if not hasattr(self, "playback_bar") or not hasattr(self, "user_collections"):
            return
        cur = getattr(self, "current_media_item", None)
        is_fav = self.user_collections.is_favorite(getattr(cur, "id", None)) if cur else False
        self.playback_bar.set_favorite_visual(is_fav)

    def toggle_current_favorite(self):
        cur = getattr(self, "current_media_item", None)
        if cur is None or not hasattr(self, "user_collections"):
            return
        now_fav = self.user_collections.toggle_favorite(cur)
        self._sync_current_favorite_visual()
        self._show_status(
            f"❤️ Đã thêm “{cur.title}” vào Yêu thích"
            if now_fav
            else f"💔 Đã bỏ “{cur.title}” khỏi Yêu thích"
        )

    def open_current_add_to_playlist_menu(self, global_pos):
        cur = getattr(self, "current_media_item", None)
        if cur is None or not hasattr(self, "user_collections"):
            return
        show_add_to_playlist_menu(
            self,
            global_pos,
            cur,
            self.user_collections,
            on_notify=self._show_status,
        )

    def show_item_context_menu(self, media_item, global_pos):
        if media_item is None:
            return
        show_media_context_menu(
            self,
            global_pos,
            media_item,
            getattr(self, "user_collections", None),
            on_play=lambda item: (self.on_media_clicked(item), self.sync_to_foryou(item)),
            on_notify=self._show_status,
        )

    def _set_foryou_queue_playlist(self, playlist_id, playlist_name: str = ""):
        self._active_queue_playlist_id = playlist_id if playlist_id else None
        if hasattr(self, "foryou_page") and hasattr(self.foryou_page, "set_playlist_header_title"):
            self.foryou_page.set_playlist_header_title(playlist_name or None)

    def _sync_active_playlist_header(self):
        pid = getattr(self, "_active_queue_playlist_id", None)
        if not pid or not hasattr(self, "user_collections"):
            return
        pl = self.user_collections.get_playlist(pid)
        if pl:
            self._set_foryou_queue_playlist(pid, pl["name"])
        else:
            self._set_foryou_queue_playlist(None, "")

    def _play_from_collection(self, media_item, queue_items):
        if media_item is None:
            return
        video_path = str(getattr(media_item, "path", "") or "")
        if not video_path or not os.path.isfile(video_path):
            print(f"❌ File không tồn tại hoặc path lỗi: {video_path}")
            if hasattr(self, "_show_status"):
                self._show_status(f"⚠️ Không tìm thấy file gốc: {getattr(media_item, 'title', 'Video')}")
            return
        sender = self.sender()
        if sender is getattr(self, "collections_page", None) and hasattr(sender, "current_custom_playlist_header"):
            pid, pname = sender.current_custom_playlist_header()
        else:
            pid, pname = None, ""
        self._set_foryou_queue_playlist(pid, pname)
        queue = list(queue_items) if queue_items else [media_item]
        self.active_playlist = queue
        self.on_media_clicked(media_item, update_playlist=False)
        if hasattr(self, "foryou_page"):
            self.foryou_page.current_playing_id = media_item.id
            self.foryou_page.load_playlist(queue)
            self.foryou_page.mark_playing_item(media_item.id)
        if hasattr(self, "audio_effects"):
            self.audio_effects.playback_queue_changed()

    def _try_startup_resume(self) -> bool:
        if getattr(self, "current_media_item", None) is not None or not hasattr(self, "user_collections"):
            return False
        lp = self.user_collections.get_last_played(self.media_library)
        if lp and lp[0].path and os.path.isfile(lp[0].path):
            self._resume_last_played(lp[0], lp[1])
            return True
        return False

    def _restore_passive_last_played_ui(self):
        if not hasattr(self, "user_collections") or getattr(self, "current_media_item", None) is not None:
            return
        lp = self.user_collections.get_last_played(self.media_library)
        if not lp:
            return
        media, pos_ms, _ts = lp
        if not media.path or not os.path.isfile(media.path):
            return
        pos_str = format_duration_mmss(pos_ms / 1000.0)
        display_title = media.title if len(media.title) <= 36 else (media.title[:33] + "...")
        artist = media.artist or "Unknown Artist"
        safe_title = html.escape(display_title)
        safe_artist = html.escape(artist)
        from ui.i18n import translate_text
        resume_prompt = translate_text(f"▶ Bấm Phát để tiếp tục tại {pos_str}")
        self.playback_bar.lbl_song_info.setText(
            f"<div style='line-height: 120%;'>"
            f"<span style='font-size: 13px; font-weight: bold; color: #DCE7F3;'>{safe_title}</span><br>"
            f"<span style='font-size: 11px; color: #77E0BE;'>{resume_prompt} • {safe_artist}</span>"
            f"</div>"
        )
        resume_tip = translate_text(f"Phiên nghe gần nhất: {media.title}\nNghệ sĩ: {artist}\nDừng tại: {pos_str}")
        self.playback_bar.lbl_song_info.setToolTip(resume_tip)
        if hasattr(self.playback_bar, "info_area"):
            self.playback_bar.info_area.setToolTip(resume_tip)
        est_dur_ms = int(round(float(getattr(media, "duration", 0.0) or 0.0) * 1000))
        if est_dur_ms > 0 and 0 < pos_ms < est_dur_ms:
            self.playback_bar.update_duration(est_dur_ms, self.format_time(est_dur_ms))
            self.playback_bar.update_position(int(pos_ms), self.format_time(int(pos_ms)))

    def _resume_last_played(self, media_item, position_ms: int):
        if media_item is None or not media_item.path or not os.path.isfile(media_item.path):
            self._show_status("⚠️ Không tìm thấy file gốc để tiếp tục phát")
            return
        target_ms = max(0, int(position_ms or 0))
        self._set_foryou_queue_playlist(None, "")
        queue = list(self.all_media_items) if self.all_media_items else [media_item]
        if all(getattr(x, "id", "") != media_item.id for x in queue):
            queue.insert(0, media_item)
        self.active_playlist = queue
        self.on_media_clicked(media_item, update_playlist=False, resume_position_ms=target_ms)
        if target_ms > 1000:
            self._apply_pending_resume_seek()
            pos_str = format_duration_mmss(target_ms / 1000.0)
            self._show_status(f"▶️ Tiếp tục phát “{media_item.title}” từ {pos_str}")

    def _apply_pending_resume_seek(self, *_args, allow_loaded: bool = False):
        target_ms = getattr(self, "_pending_resume_seek_ms", None)
        if target_ms is None or int(target_ms) <= 0:
            return
        target_ms = int(target_ms)
        player = getattr(getattr(self, "media_player", None), "player", None)
        if player is None:
            return
        dur = int(player.duration() or 0)
        status = player.mediaStatus()
        has_source = not player.source().isEmpty()
        is_playing = player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        seekable_ok = player.isSeekable() if has_source else True
        playing_ok = is_playing if has_source else True

        if (
            dur > 0
            and seekable_ok
            and playing_ok
            and status == QMediaPlayer.MediaStatus.LoadedMedia
            and not allow_loaded
        ):
            if hasattr(self, "_resume_fallback_timer") and not self._resume_fallback_timer.isActive():
                self._resume_fallback_timer.start(140)
            return

        ready_now = (
            dur > 0
            and seekable_ok
            and playing_ok
            and (
                status == QMediaPlayer.MediaStatus.BufferedMedia
                or (allow_loaded and status == QMediaPlayer.MediaStatus.LoadedMedia)
            )
        )
        if not ready_now:
            return

        if hasattr(self, "_resume_fallback_timer") and self._resume_fallback_timer.isActive():
            self._resume_fallback_timer.stop()

        if dur > 0 and target_ms >= max(0, dur - 1500):
            self._pending_resume_seek_ms = None
            return

        self._pending_resume_seek_ms = None
        self._resume_settled_target_ms = target_ms
        self._resume_settled_until = time.monotonic() + 0.5
        self._last_listen_pos_ms = target_ms
        player.setPosition(target_ms)
        if hasattr(self, "audio_effects"):
            if hasattr(self.audio_effects, "sync_resume_position"):
                self.audio_effects.sync_resume_position(target_ms)
            elif hasattr(self.audio_effects, "_seek_requested"):
                self.audio_effects._seek_requested(target_ms)
        if hasattr(self, "playback_bar"):
            if dur > 0:
                self.playback_bar.update_duration(dur, self.format_time(dur))
            self.playback_bar.update_position(target_ms, self.format_time(target_ms))
            self.playback_bar.seek_requested.emit(target_ms)
        if hasattr(self, "sub_layer") and self.sub_layer is not None:
            self.sub_layer.update_position(target_ms)
    
    def toggle_global_shuffle(self):
        self.is_global_shuffle = not self.is_global_shuffle
        
        # 1. Đồng bộ giao diện (Màu nút)
        self.foryou_page.set_shuffle_visual(self.is_global_shuffle)
        self.playback_bar.set_shuffle_visual(self.is_global_shuffle)
        
        # 2. Lấy danh sách (Trộn hoặc Gốc)
        if self.is_global_shuffle:
            new_list = self.foryou_page.get_shuffled_list()
        else:
            new_list = list(self.foryou_page.original_data)

        # 3. Cập nhật UI Playlist
        self.foryou_page.set_playback_playlist(new_list)
        
        # 4. ⭐ QUAN TRỌNG: Cập nhật danh sách phát nhạc (dùng cho next/prev)
        self.active_playlist = new_list
        self.audio_effects.playback_queue_changed()

    # --- [HÀM MỚI] ĐỒNG BỘ CONTROLLER ---
    def sync_playlist_to_backend(self, playlist):
        if not hasattr(self, 'app_controller'): return
        
        self.app_controller.set_playlist(playlist)
        
        # Tìm lại vị trí bài đang hát để không bị ngắt quãng
        current = self.app_controller.current_media
        if current:
            # Tìm index mới
            new_idx = -1
            for i, item in enumerate(playlist):
                if item.id == current.id:
                    new_idx = i
                    break
            
            # Cập nhật index và số trang hiển thị
            if new_idx != -1:
                self.app_controller.current_index = new_idx
                self.foryou_page.update_playing_status(new_idx + 1, len(playlist))
            else:
                self.app_controller.current_index = 0
    
    def _sync_sidebar_geometry(self, *, restack: bool = True):
        """Keep the floating sidebar aligned flush at x=0, spanning browser_widget's exact height."""
        bw = getattr(self, "browser_widget", None)
        sc = getattr(self, "sidebar_container", None)
        if bw is None or sc is None:
            return
        slot = getattr(self, "_sidebar_rail_slot", None)
        if slot is not None:
            want_slot = not sc.isHidden()
            if slot.isHidden() == want_slot:
                slot.setVisible(want_slot)
        h = bw.height()
        if h <= 0:
            return
        w = sc.width() if sc.width() > 0 else (160 if getattr(self, "_nav_expanded", False) else 70)
        if sc.x() != 0 or sc.y() != 0 or sc.height() != h:
            sc.setGeometry(0, 0, w, h)
        if restack and not sc.isHidden():
            sc.raise_()

    def _is_cursor_over_sidebar(self) -> bool:
        sc = getattr(self, "sidebar_container", None)
        if sc is None or not sc.isVisible():
            return False
        local = sc.mapFromGlobal(QCursor.pos())
        return sc.rect().contains(local)

    def _stop_nav_hover_timers(self):
        for attr in ("_nav_hover_open_timer", "_nav_hover_close_timer"):
            tmr = getattr(self, attr, None)
            if tmr is not None and tmr.isActive():
                tmr.stop()

    def _set_nav_overlay_visual(self, elevated: bool):
        sc = getattr(self, "sidebar_container", None)
        if sc is None:
            return
        want = bool(elevated and not getattr(self, "_nav_pinned", False))
        if bool(sc.property("overlayExpanded")) != want:
            sc.setProperty("overlayExpanded", want)
            st = sc.style()
            if st is not None:
                st.unpolish(sc)
                st.polish(sc)
            sc.update()

    def _update_nav_pin_visual(self, lang: str | None = None):
        btn = getattr(self, "btn_menu", None)
        if btn is None:
            return
        pinned = bool(getattr(self, "_nav_pinned", False))
        if bool(btn.property("pinned")) != pinned:
            btn.setProperty("pinned", pinned)
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
            btn.update()
        from ui.i18n import tr_pair
        tip = (
            tr_pair("Bỏ ghim thanh bên (tự thu gọn)", "Unpin sidebar (auto-collapse)", lang)
            if pinned
            else tr_pair("Ghim mở cố định thanh bên", "Pin sidebar open", lang)
        )
        btn.setAccessibleName(tip)
        btn.setToolTip("")

    def _ensure_nav_anim_group(self):
        if not hasattr(self, "anim_group"):
            self.anim_group = QParallelAnimationGroup(self)
            self.anim_group.finished.connect(self._on_nav_anim_finished)
            self.anim_menu = QPropertyAnimation(self.sidebar_container, b"minimumWidth")
            self.anim_menu_max = QPropertyAnimation(self.sidebar_container, b"maximumWidth")
            self.anim_menu.valueChanged.connect(self._on_nav_anim_value_changed)
            for animation in (self.anim_menu, self.anim_menu_max):
                animation.setDuration(200)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                self.anim_group.addAnimation(animation)

    def _on_nav_anim_value_changed(self, value):
        self._sync_sidebar_geometry(restack=False)
        if getattr(self, "_nav_sync_slot_with_anim", False):
            slot = getattr(self, "_sidebar_rail_slot", None)
            if slot is not None:
                slot.setFixedWidth(max(70, min(160, int(value))))

    def _on_nav_anim_finished(self):
        self._sync_sidebar_geometry()
        if getattr(self, "_nav_sync_slot_with_anim", False):
            slot = getattr(self, "_sidebar_rail_slot", None)
            if slot is not None:
                slot.setFixedWidth(160 if getattr(self, "_nav_pinned", False) else 70)
            self._nav_sync_slot_with_anim = False
            self.refresh_grid()

    def _on_nav_hover_open_timeout(self):
        if (
            not getattr(self, "_nav_pinned", False)
            and not getattr(self, "_nav_hover_suppressed", False)
            and self._is_cursor_over_sidebar()
        ):
            self._set_nav_hover_expanded(True, animate=True)

    def _on_nav_hover_close_timeout(self):
        if not getattr(self, "_nav_pinned", False) and not self._is_cursor_over_sidebar():
            self._set_nav_hover_expanded(False, animate=True)

    def _set_nav_hover_expanded(self, expanded: bool, *, animate: bool = True):
        """Expand/collapse sidebar as a floating overlay (slot stays 70px — zero grid/video shift)."""
        if getattr(self, "_nav_pinned", False):
            return
        want = bool(expanded)
        slot = getattr(self, "_sidebar_rail_slot", None)
        if slot is not None and slot.width() != 70:
            slot.setFixedWidth(70)
        end_width = 160 if want else 70
        self._nav_expanded = want
        self._nav_sync_slot_with_anim = False
        self._set_nav_overlay_visual(want)
        if want:
            self.sidebar.set_full_mode()
            self.brand_label.show()
            if hasattr(self, "_brand_divider"):
                self._brand_divider.hide()
            self.sidebar_container.raise_()
        else:
            self.sidebar.set_mini_mode()
            self.brand_label.hide()
            if hasattr(self, "_brand_divider"):
                self._brand_divider.show()
        self._ensure_nav_anim_group()
        self.anim_group.stop()
        current_width = self.sidebar_container.width()
        if not animate or not self.isVisible() or current_width == end_width:
            self.sidebar_container.setMinimumWidth(end_width)
            self.sidebar_container.setMaximumWidth(end_width)
            self._sync_sidebar_geometry()
            return
        for animation in (self.anim_menu, self.anim_menu_max):
            animation.setStartValue(current_width)
            animation.setEndValue(end_width)
        self.anim_group.start()

    def toggle_nav_animation(self):
        """Toggle pinned open (160px) vs auto-collapse slim rail (70px); reverse one owned animation cleanly."""
        self._stop_nav_hover_timers()
        current_width = self.sidebar_container.width()
        self._nav_pinned = not getattr(self, "_nav_pinned", False)
        self._nav_expanded = bool(self._nav_pinned)
        end_width = 160 if self._nav_pinned else 70
        self._set_nav_overlay_visual(False)
        self._update_nav_pin_visual()
        if self._nav_pinned:
            self._nav_hover_suppressed = False
            self.sidebar.set_full_mode()
            self.brand_label.show()
            if hasattr(self, "_brand_divider"):
                self._brand_divider.hide()
        else:
            self._nav_hover_suppressed = self._is_cursor_over_sidebar()
            self.sidebar.set_mini_mode()
            self.brand_label.hide()
            if hasattr(self, "_brand_divider"):
                self._brand_divider.show()
        self._ensure_nav_anim_group()
        self.anim_group.stop()
        if current_width == end_width:
            self.sidebar_container.setMinimumWidth(end_width)
            self.sidebar_container.setMaximumWidth(end_width)
            slot = getattr(self, "_sidebar_rail_slot", None)
            if slot is not None:
                slot.setFixedWidth(end_width)
            self._nav_sync_slot_with_anim = False
            self._sync_sidebar_geometry()
            self.refresh_grid()
            return
        self._nav_sync_slot_with_anim = True
        for animation in (self.anim_menu, self.anim_menu_max):
            animation.setStartValue(current_width)
            animation.setEndValue(end_width)
        self.anim_group.start()

    def sync_mini_player_state(self, *, force_cover: bool = False):
        """Đẩy thông tin từ App chính sang Mini Player (tránh decode ảnh bìa từ đĩa khi đang ẩn)."""
        if not hasattr(self, 'mini_player'): return

        # 1. Lấy trạng thái Play/Pause từ Player gốc
        state = self.media_player.player.playbackState()
        is_playing = (state == QMediaPlayer.PlaybackState.PlayingState)
        if hasattr(self, 'audio_effects') and self.audio_effects.pending_playback() is not None:
            is_playing = self.audio_effects.pending_playback()

        # 2. Lấy tên bài hát hiện tại và thumbnail (chỉ nạp cover từ đĩa khi Viên thuốc đang hiện)
        want_cover = bool(force_cover or self.mini_player.isVisible() or getattr(self, 'is_mini_mode', False))
        cover_path = None
        if hasattr(self, 'current_media_item') and self.current_media_item:
            title = getattr(self.current_media_item, 'title', '')
            artist = getattr(self.current_media_item, 'artist', '')
            if want_cover:
                cover_path = getattr(self.current_media_item, 'thumbnail', None)
        else:
            title = ''
            artist = ''
            if hasattr(self, 'foryou_page'):
                title = self.foryou_page.title_label.text() if hasattr(self.foryou_page, 'title_label') else ''
                artist = self.foryou_page.artist_label.text() if hasattr(self.foryou_page, 'artist_label') else ''

        # 3. Cập nhật giao diện Mini
        self.mini_player.update_info(title, artist, is_playing, cover_path)
    
    def handle_media_status_wrapper(self, status):
        """Hàm bọc để vừa chạy logic cũ, vừa sync mini player"""
        # Gọi hàm xử lý cũ của bạn
        self.handle_media_status(status) 
        
        # Sau khi xử lý xong (đã có tên bài mới), cập nhật Mini Player
        self.sync_mini_player_state()
    
    def switch_to_mini_mode(self):
        if getattr(self, 'is_mini_mode', False): return
        self.saved_video_mode = getattr(self, 'video_mode', 'normal')
        # [FIX FOR_YOU] Reset subtitle state trước khi chuyển chế độ
        # (Similar to handle_sidebar_click để tránh subtitle "vương vấn" trạng thái cũ)
        sub = getattr(self, 'sub_layer', None)
        if sub:
            sub.hide()
            sub.enable_render = False
            sub.setParent(self)
            if hasattr(sub, '_custom_rect'): sub._custom_rect = None
            if hasattr(sub, 'reset_anchor_state'): sub.reset_anchor_state()
            if hasattr(sub, 'set_anchor_rect'): sub.set_anchor_rect(None)

        # 1. LƯU LẠI TRẠNG THÁI CỬA SỔ CHÍNH
        self.saved_geometry = self.saveGeometry()
        self.saved_window_state = self.saveState()

        # [FIX] Ẩn tất cả content widgets trước khi ẩn main window
        self.central_widget.hide()
        if hasattr(self, 'content_stack'): self.content_stack.hide()
        if hasattr(self, 'top_toolbar_container'): self.top_toolbar_container.hide()
        if hasattr(self, 'playback_bar'): self.playback_bar.hide()
        if hasattr(self, 'ai_progress_bar'): self.ai_progress_bar.hide()

        # 2. ẨN CỬA SỔ CHÍNH (Quan trọng: Phải ẩn để cắt đứt luồng render cũ)
        self.hide()

        # 3. TÍNH TOÁN VỊ TRÍ
        from PySide6.QtGui import QGuiApplication
        scr = self.screen() or QGuiApplication.primaryScreen()
        screen_geo = scr.availableGeometry() if scr is not None else QRect(0, 0, 1280, 800)
        w, h = 428, 76
        new_x = screen_geo.x() + (screen_geo.width() - w) // 2
        new_y = screen_geo.y() + 6 

        # 4. SETUP VIÊN THUỐC (Vì nó đã là Window độc lập từ __init__)
        self.mini_player.setGeometry(new_x, new_y, w, h)
        self.sync_mini_player_state(force_cover=True)
        
        # 5. HIỆN VIÊN THUỐC
        self.mini_player.show()
        # Đưa lên trên cùng để chắc chắn không bị app khác đè
        self.mini_player.raise_()
        self.mini_player.activateWindow()
        
        # [KHÔNG GỌI self.show()] -> Cửa sổ chính cứ ẩn đi cho sạch sẽ
        self.is_mini_mode = True
        
    def switch_to_normal_mode(self):
        if not getattr(self, 'is_mini_mode', False): return

        # 1. ẨN VIÊN THUỐC
        self.mini_player.hide()
        
        # ===============================================================
        # BƯỚC 0: "NUCLEAR RESET" (Bê nguyên từ handle_sidebar_click sang)
        # Tẩy não sub ngay khi MainWindow còn đang ẩn để không bị nháy
        # ===============================================================
        sub = getattr(self, 'sub_layer', None)
        if sub:
            sub.hide()
            sub.enable_render = False
            sub.setParent(self)
            if hasattr(sub, '_custom_rect'): sub._custom_rect = None 
            if hasattr(sub, 'reset_anchor_state'): sub.reset_anchor_state()
            if hasattr(sub, 'set_anchor_rect'): sub.set_anchor_rect(None)

        # 2. KHÔI PHỤC TRẠNG THÁI CỬA SỔ (tránh gọi setWindowFlags thừa làm hủy/tạo lại Win32 HWND & gãy SMTC)
        if hasattr(self, 'saved_geometry') and self.saved_geometry is not None:
            self.restoreGeometry(self.saved_geometry)
        if hasattr(self, 'saved_window_state') and self.saved_window_state is not None:
            self.restoreState(self.saved_window_state)

        # 3. HIỆN UI NỀN
        self.central_widget.show()
        if hasattr(self, 'content_stack'): self.content_stack.show()
        if hasattr(self, 'playback_bar'):
            if self._is_on_youtube_online_tab() or getattr(self, "_workspace_mode", "both") == "online":
                self.playback_bar.hide()
            else:
                self.playback_bar.show()
        
        is_foryou = getattr(self, 'current_page', '') == 'for_you'
        cur_idx = self.content_stack.currentIndex() if hasattr(self, 'content_stack') else 0
        if hasattr(self, 'top_toolbar_container'):
            self.top_toolbar_container.setVisible(cur_idx in (0, 2))

        # 4. CẬP NHẬT VIDEO & SUB (Dùng manage_video_state như sidebar click)
        self.video_mode = None # Xóa dấu vết để ép manage chạy full logic
        target_mode = getattr(self, 'saved_video_mode', 'normal')
        
        # Chỉ gọi manage nếu là For You để tránh lỗi vị trí trang khác
        if is_foryou:
            self.manage_video_state(target_mode)
        else:
            self.update_video_location(target_mode)
        
        if self.media_manager.enabled:
            self._connect_hardware_media_signals(reconnect=True)
        # 5. HIỂN THỊ CHÍNH THỨC
        self.show()
        self.raise_()
        self.activateWindow()
        self.is_mini_mode = False
        # Re-bind owned Tool capsule to MainWindow's freshly recreated native Win32 HWND
        if hasattr(self, 'ai_progress_bar') and self.ai_progress_bar is not None:
            self.ai_progress_bar.attach_overlay_anchor(self.central_widget, self.playback_bar)
            if self.ai_progress_bar._state != 'idle' and not self.ai_progress_bar._hidden_by_controls:
                self.ai_progress_bar.reveal_overlay(animate=False)

        QApplication.processEvents()

        # 6. KÍCH HOẠT HIỆN SUB (Dùng delay y hệt manage_video_state)
        if sub:
            if getattr(self, 'video_mode', 'normal') != 'mini':
                from PySide6.QtCore import QTimer
                # Gọi hàm safe đã có sync margin bên trong
                QTimer.singleShot(100, lambda: self._show_sub_safe(sub))
            else:
                sub.hide()
    def _show_sub_safe(self, sub):
        # Kiểm tra lại một lần nữa để tránh trường hợp người dùng click 
        # chuyển mode cực nhanh trong lúc Timer đang đợi
        if getattr(self, 'video_mode', 'normal') == 'mini' or not self.isVisible():
            sub.hide()
            return
            
        # Xử lý sự kiện UI để lấy tọa độ chuẩn của MainWindow và Playback Bar
        QApplication.processEvents()
            
        if hasattr(self, 'sync_subtitle_margin'):
            self.sync_subtitle_margin()
            
        # Tính toán trước khi hiện
        sub.enable_render = True
        self._rearm_subtitle_clock()
        if hasattr(sub, 'recalc_position'): 
            sub.recalc_position()
            
        # Hiển thị
        sub.show()
        sub.raise_() 
        sub.update_position(self.authoritative_subtitle_position_ms())
        
        # Thêm update cuối cùng để tránh vết lưu (artifact) trên màn hình
        sub.update()
    
    def process_realtime_audio(self, audio_data):
        """
        Hàm nhận mảng NumPy (frames, channels) từ luồng C++ đẩy về.
        Chạy an toàn hoàn toàn trên luồng giao diện chính của Qt (chỉ đọc thụ động, không tác động âm thanh).
        """
        sub = getattr(self, 'sub_layer', None)
        if sub is None or not sub.isVisible():
            return
        fx = getattr(sub, '_subtitle_effects', None)
        if fx is not None and fx.wants_audio_beat():
            fx.feed_audio_samples(audio_data)

    def on_audio_outputs_changed(self):

        print("🎧 Audio Output Changed")

        # đổi output của Qt (Offline + YouTube Online Direct/Lite)
        if hasattr(self.media_player, "refresh_audio_output"):
            self.media_player.refresh_audio_output()
        yt = getattr(self, "youtube_online_page", None)
        if yt is not None and hasattr(getattr(yt, "player", None), "refresh_audio_output"):
            yt.player.refresh_audio_output()

        # Chỉ khởi động lại WASAPI loopback nếu thực sự đang bật capture PCM
        # (không gọi RestartEngine vì sẽ nhân bản delegate SMTC trên HWND).
        if getattr(self.media_manager, "_capture_audio", False):
            self.media_manager.restart()
    


    # 1. Cập nhật khi chọn hoặc phát một bài hát
    # 2. Khi người dùng bấm nút 📝 (Sửa Sub)
    def open_subtitle_tools_dialog(self):
        """Mở bảng sửa Sub chuẩn luồng Kiến trúc gốc"""

        # Kiểm tra bài hát hiện tại
        if not (hasattr(self, 'app_controller') and getattr(self.app_controller, 'current_media_item', None)):
            from ui.i18n import tr_pair
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair(
                    "⚠️ Chưa có bài hát nào được chọn! Vui lòng chọn một bài hát trước khi mở công cụ phụ đề.",
                    "⚠️ No track selected! Please select a track before opening Subtitle Tools.",
                ),
            )
            return

        item = self.app_controller.current_media_item
        media_id = getattr(item, 'id', '')

        if not media_id:
            from ui.i18n import tr_pair
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair(
                    "⚠️ Không tìm thấy thông tin (ID) của bài hát hiện tại!",
                    "⚠️ Could not find metadata ID for the current track!",
                ),
            )
            return

        # Tái sử dụng cửa sổ đang ẩn qua nút "Về app" nếu cùng bài hát (giữ trọn bản sửa chưa lưu)
        cached_dlg = getattr(self, "_hidden_subtitle_tools_dialog", None)
        dialog = None
        reused = False
        if cached_dlg is not None:
            try:
                if getattr(cached_dlg, "media_id", None) == media_id:
                    dialog = cached_dlg
                    reused = True
                else:
                    if hasattr(cached_dlg, "_cancel_editor_workers"):
                        cached_dlg._cancel_editor_workers()
                    if hasattr(cached_dlg, "_disconnect_player_signals"):
                        cached_dlg._disconnect_player_signals()
                    cached_dlg.close()
                    cached_dlg.deleteLater()
            except RuntimeError:
                pass
            self._hidden_subtitle_tools_dialog = None

        if dialog is None:
            dialog = SubtitleToolsDialog(parent=self)
            if getattr(dialog, "_loaded_media_id", None) != media_id:
                dialog.load_from_media_file(media_id)

        dialog._hidden_for_return = False
        if reused and hasattr(dialog, "_on_tab_changed"):
            dialog._on_tab_changed(dialog.tabs.currentIndex())
        dialog.exec()

        if getattr(dialog, "_hidden_for_return", False):
            self._hidden_subtitle_tools_dialog = dialog
        else:
            if hasattr(dialog, "_cancel_editor_workers"):
                dialog._cancel_editor_workers()
            if hasattr(dialog, "_disconnect_player_signals"):
                dialog._disconnect_player_signals()
            try:
                dialog.deleteLater()
            except RuntimeError:
                pass
