import html
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QVBoxLayout, QLabel, QMenu,
                             QPushButton, QSlider, QWidget, QSizePolicy, QGridLayout, QApplication)
from PySide6.QtCore import Qt, Signal, QEvent, QSize, QPoint
from .video_info_popup import VideoInfoPopup
from .icons import button_icon, ACCENT, HEART_COLOR, TEXT, INK
from .design_system import PLAYBACK_STYLE
from .i18n import get_language, tr_pair
from .track_label import TrackLabel
from .mini_video_dock import MiniVideoDock


class OfflineSeekSlider(QSlider):
    """Click-anywhere-to-seek slider with floating hover timestamp pill & wheel guard."""

    clicked_seek = Signal(int)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bubble: QLabel | None = None
        self._key_moved_slider: bool = False

    @staticmethod
    def _fmt_ms(ms: int) -> str:
        s = max(0, int(ms) // 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def _value_for_x(self, x: float) -> int:
        span = self.maximum() - self.minimum()
        w = max(1, self.width())
        if span <= 0:
            return self.minimum()
        ratio = max(0.0, min(1.0, float(x) / float(w)))
        return int(round(self.minimum() + ratio * span))

    def _ensure_bubble(self) -> QLabel:
        if self._bubble is None:
            b = QLabel("", self.window() if self.window() is not self else None)
            b.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            b.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            b.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            b.setStyleSheet(
                "QLabel { background: rgba(12, 16, 24, 238); color: #F4F8FD; "
                "border: 1px solid rgba(119, 224, 190, 0.36); border-radius: 6px; "
                "padding: 3px 8px; font-family: Consolas, monospace; font-size: 11px; font-weight: 700; }"
            )
            b.hide()
            self._bubble = b
        return self._bubble

    def _show_hover_bubble(self, x: float, val_ms: int) -> None:
        if self.maximum() <= self.minimum() or not self.isVisible():
            self._hide_hover_bubble()
            return
        b = self._ensure_bubble()
        b.setText(self._fmt_ms(val_ms))
        b.adjustSize()
        clamped_x = max(0, min(max(1, self.width()), int(round(x))))
        gp = self.mapToGlobal(QPoint(clamped_x, 0))
        bx = gp.x() - b.width() // 2
        by = gp.y() - b.height() - 8
        scr = QApplication.screenAt(gp) or QApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            bx = max(geo.left() + 4, min(bx, geo.right() - b.width() - 4))
            by = max(geo.top() + 4, min(by, geo.bottom() - b.height() - 4))
        b.move(bx, by)
        if not b.isVisible():
            b.show()
        b.raise_()

    def _hide_hover_bubble(self) -> None:
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.hide()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            val = self._value_for_x(event.position().x())
            self.setSliderDown(True)
            self.setValue(val)
            self.sliderMoved.emit(val)
            self._show_hover_bubble(event.position().x(), val)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.maximum() > self.minimum():
            val = self._value_for_x(event.position().x())
            self._show_hover_bubble(event.position().x(), val)
            if self.isSliderDown():
                self.setValue(val)
                self.sliderMoved.emit(val)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            val = self._value_for_x(event.position().x())
            self.setValue(val)
            self.setSliderDown(False)
            self.sliderReleased.emit()
            self.clicked_seek.emit(val)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hide_hover_bubble()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._hide_hover_bubble()
        super().hideEvent(event)

    def wheelEvent(self, event) -> None:
        event.ignore()

    _SEEK_KEYS = (
        Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
        Qt.Key.Key_Home, Qt.Key.Key_End,
    )

    def keyPressEvent(self, event) -> None:
        if event.key() in self._SEEK_KEYS and self.maximum() > self.minimum():
            self._key_moved_slider = True
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        super().keyReleaseEvent(event)
        if event.key() in self._SEEK_KEYS and self._key_moved_slider and self.maximum() > self.minimum():
            self._key_moved_slider = False
            self.sliderReleased.emit()
            self.clicked_seek.emit(self.value())

    def cleanup(self) -> None:
        if self._bubble is not None:
            try:
                self._bubble.hide()
                self._bubble.deleteLater()
            except RuntimeError:
                pass
            self._bubble = None


class MetadataPanel(QFrame):
    """A preferred width that does not become the whole window's minimum."""
    preferred_width = 320

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(self.preferred_width)
        return size


class PlaybackBar(QFrame):
    play_toggled = Signal()
    seek_requested = Signal(int)
    next_requested = Signal()
    prev_requested = Signal()
    shuffle_clicked = Signal()
    repeat_toggled = Signal(bool)
    repeat_cycle_requested = Signal()
    video_clicked = Signal()
    volume_btn_clicked = Signal()
    reload_clicked = Signal()
    dynamic_island_clicked = Signal()
    subtitle_tools_clicked = Signal()
    favorite_toggled = Signal()
    add_to_playlist_clicked = Signal(QPoint)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(110)
        self.setObjectName("playbackBar")
        self.init_ui()
        self.video_mini_placeholder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.mini_video_dock = MiniVideoDock(self.video_mini_placeholder)
        from .audio_hifi_stage import MiniAudioCoverWidget
        self.mini_audio_cover = MiniAudioCoverWidget(self.video_mini_placeholder)
        self.mini_video_dock.set_audio_cover_widget(self.mini_audio_cover)
        self.info_popup = VideoInfoPopup(None)
        self._current_item_data = None # Biến lưu data bài hát hiện tại
        self.setStyleSheet(PLAYBACK_STYLE)
        controls = (
            (self.btn_favorite, "heart", "Thêm vào Yêu thích"),
            (self.btn_shuffle, "shuffle", "Phát ngẫu nhiên"),
            (self.btn_prev, "skip-back", "Bài trước"),
            (self.btn_play, "play", "Phát / Tạm dừng"),
            (self.btn_next, "skip-forward", "Bài tiếp theo"),
            (self.btn_repeat, "repeat", "Lặp lại"),
            (self.btn_add_playlist, "plus", "Thêm vào Playlist"),
            (self.btn_info, "info", "Thông tin bài hát"),
            (self.btn_subseting, "settings", "Cài đặt phụ đề"),
            (self.btn_sub, "captions", "Công cụ phụ đề"),
            (self.btn_reload, "refresh-cw", "Tạo lại phụ đề"),
            (self.btn_vol, "volume-2", "Âm lượng"),
            (self.btn_audio, "sliders-horizontal", "Âm thanh"),
            (self.btn_dynamic_island, "picture-in-picture-2", "Mini player"),
            (self.btn_fs, "maximize", "Toàn màn hình"),
        )
        for button, name, label in controls:
            if button is not self.btn_play:
                button.setFixedSize(36, 36)
            button_icon(button, name, label, color=INK if button is self.btn_play else TEXT)
        self._compact_layout = None
        self._arrange_controls(self.width())
        
    def init_ui(self):
        self.main_layout = QGridLayout(self)
        self.main_layout.setContentsMargins(14, 8, 14, 8)
        self.main_layout.setHorizontalSpacing(12)
        self.main_layout.setVerticalSpacing(4)
        self.main_layout.setColumnStretch(1, 1)

        # --- CỤM 1: THÔNG TIN (Sát trái) ---
        self.info_area = MetadataPanel()
        self.info_area.setObjectName("infoPanel")
        self.info_area.setCursor(Qt.CursorShape.PointingHandCursor)
        self.info_area.setMouseTracking(True)
        self.info_area.installEventFilter(self)
        self.info_area.setMinimumWidth(210)
        self.info_area.setMaximumWidth(320)
        
        self.info_layout = QHBoxLayout(self.info_area)
        self.info_layout.setContentsMargins(5, 5, 5, 5)
        self.info_layout.setSpacing(12)
        # Căn lề cụm 1 sát trái
        self.info_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.video_container = QFrame()
        self.video_container.setFixedSize(140, 80)
        self.video_container.setStyleSheet("background-color: #000; border-radius: 4px;")
        self.video_container.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        
        text_info_widget = QWidget()
        text_info_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_info_widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_info_layout = QVBoxLayout(text_info_widget)
        text_info_layout.setContentsMargins(0, 5, 0, 5)
        
        self.lbl_song_info = TrackLabel()
        self.lbl_song_info.setObjectName("songTitle")
        self.lbl_song_info.setTextFormat(Qt.TextFormat.RichText) # Cho phép hiện HTML
        self.lbl_song_info.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.lbl_song_info.setMinimumWidth(0)
        self.lbl_song_info.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents) # Để click xuyên qua vào info_area
        
        # Set text mặc định
        self.lbl_song_info.setText("""
            <div style='line-height: 120%;'>
                <span style='font-size: 14px; font-weight: bold; color: white;'>Chưa có tiêu đề</span><br>
                <span style='font-size: 11px; color: #b3b3b3;'>Chọn video để phát</span>
            </div>
        """)
        
        text_info_layout.addWidget(self.lbl_song_info)

        self.info_layout.addWidget(self.video_container)
        self.info_layout.addWidget(text_info_widget)

        # --- CỤM 2: ĐIỀU KHIỂN (Chính giữa) ---
        center_area = self.center_area = QWidget()
        center_area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        center_layout = self.center_layout = QVBoxLayout(center_area)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)
        center_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        
        # Slider nằm trên (Giống ảnh mẫu)
        self.slider_area = QWidget()
        slider_layout = QHBoxLayout(self.slider_area)
        slider_layout.setContentsMargins(0, 0, 0, 0)
        slider_layout.setSpacing(8)
        self.lbl_current_time = QLabel("00:00")
        self.time_slider = OfflineSeekSlider()
        self.time_slider.setMinimumWidth(80)
        self.lbl_total_time = QLabel("00:00")
        
        slider_layout.addWidget(self.lbl_current_time)
        slider_layout.addWidget(self.time_slider)
        slider_layout.addWidget(self.lbl_total_time)
        slider_layout.setAlignment(Qt.AlignmentFlag.AlignCenter) # Căn giữa slider

        # Nút bấm nằm dưới
        self.transport_area = QWidget()
        btns_layout = self.transport_layout = QHBoxLayout(self.transport_area)
        btns_layout.setContentsMargins(0, 0, 0, 0)
        btns_layout.setSpacing(8)
        self.btn_favorite = QPushButton()
        self.btn_favorite.setEnabled(False)
        self.btn_shuffle = QPushButton()
        self.btn_prev = QPushButton()
        self.btn_play = QPushButton()
        self.btn_play.setFixedSize(40, 40)
        self.btn_play.setObjectName("playButton")
        self.btn_next = QPushButton()
        self.btn_repeat = QPushButton()
        self.btn_add_playlist = QPushButton()
        self.btn_add_playlist.setEnabled(False)
        self._repeat_mode = "off"

        for btn in [
            self.btn_favorite,
            self.btn_shuffle,
            self.btn_prev,
            self.btn_play,
            self.btn_next,
            self.btn_repeat,
            self.btn_add_playlist,
        ]:
            btns_layout.addWidget(btn)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        
        btns_layout.setAlignment(Qt.AlignmentFlag.AlignCenter) # Căn giữa các nút

        center_layout.addWidget(self.slider_area)
        center_layout.addWidget(self.transport_area)

        # --- CỤM 3: TIỆN ÍCH (Sát phải) ---
        extra_area = self.extra_area = QWidget()
        extra_layout = QHBoxLayout(extra_area)
        extra_layout.setContentsMargins(0, 0, 0, 0)
        extra_layout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        extra_area.setFixedWidth(8 * 36 + 7 * 4)
        
        #0. Nút Mở Popup Info
        self.btn_info = QPushButton()
        self.btn_info.setFixedSize(32, 32)
        self.btn_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_info.setToolTip("Thông tin chi tiết bài hát")
        self.btn_info.setEnabled(False)
        
        # 1. Nút Cài đặt Sub
        self.btn_subseting = QPushButton()
        self.btn_subseting.setFixedSize(32, 32)
        self.btn_subseting.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_subseting.setToolTip("Cài đặt phụ đề")
        
        # 1. NÚT CÔNG CỤ PHỤ ĐỀ / BẢNG ĐEN (Subtitle Tools)
        self.btn_sub = QPushButton()
        self.btn_sub.setFixedSize(32, 32)
        self.btn_sub.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sub.setToolTip("Công cụ khớp & chỉnh sửa phụ đề (Subtitle Tools)")
        
        # 2. NÚT RELOAD
        self.btn_reload = QPushButton()
        self.btn_reload.setFixedSize(32, 32)
        self.btn_reload.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reload.setToolTip("Tạo lại phụ đề (AI Force)")
        self.btn_reload.setEnabled(False)
        
        # 3. Nút Loa
        self.btn_vol = QPushButton()
        self.btn_vol.setFixedSize(32, 32)
        self.btn_vol.setCursor(Qt.CursorShape.PointingHandCursor)

        self.btn_audio = QPushButton()
        self.btn_audio.setCursor(Qt.CursorShape.PointingHandCursor)
        
        # 3.5. Nút mở chế độ dynamic island
        self.btn_dynamic_island = QPushButton()
        self.btn_dynamic_island.setFixedSize(32, 32)
        self.btn_dynamic_island.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dynamic_island.setToolTip("Chế độ mini player")
        
        # 4. Nút Fullscreen
        self.btn_fs = QPushButton()
        self.btn_fs.setCursor(Qt.CursorShape.PointingHandCursor)
        
        extra_layout.addWidget(self.btn_info)
        extra_layout.addWidget(self.btn_subseting)
        extra_layout.addWidget(self.btn_sub)
        extra_layout.addWidget(self.btn_reload)
        extra_layout.addWidget(self.btn_vol)
        extra_layout.addWidget(self.btn_audio)
        extra_layout.addWidget(self.btn_dynamic_island)
        extra_layout.addWidget(self.btn_fs)
        extra_layout.setSpacing(4)
        
        # --- THÊM VÀO LAYOUT CHÍNH THEO TỈ LỆ 3:4:3 ---
        self.main_layout.addWidget(self.info_area, 0, 0)
        self.main_layout.addWidget(center_area, 0, 1)
        self.main_layout.addWidget(extra_area, 0, 2)

        # Setup Video Mini & Signals
        self.video_mini_placeholder = self.video_container
        self.video_mini_layout = QVBoxLayout(self.video_mini_placeholder)
        self.video_mini_layout.setContentsMargins(0, 0, 0, 0)

        self.btn_play.clicked.connect(self.play_toggled.emit)
        self.btn_next.clicked.connect(self.next_requested.emit)
        self.btn_prev.clicked.connect(self.prev_requested.emit)
        self.btn_info.clicked.connect(self.show_video_info_popup)
        self.btn_reload.clicked.connect(self.reload_clicked.emit)
        self.btn_shuffle.clicked.connect(self.shuffle_clicked.emit)
        self.btn_repeat.clicked.connect(self.repeat_cycle_requested.emit)
        self.btn_dynamic_island.clicked.connect(self.dynamic_island_clicked.emit)
        self.btn_favorite.clicked.connect(self.favorite_toggled.emit)
        self.btn_add_playlist.clicked.connect(self._emit_add_to_playlist)
        
        self.time_slider.sliderReleased.connect(lambda: self.seek_requested.emit(self.time_slider.value()))
        self.time_slider.valueChanged.connect(self._on_slider_moved)
        self.btn_sub.clicked.connect(self.subtitle_tools_clicked.emit)

    def _emit_add_to_playlist(self):
        pos = self.btn_add_playlist.mapToGlobal(QPoint(0, -8))
        self.add_to_playlist_clicked.emit(pos)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact_layout"):
            self._arrange_controls(event.size().width())

    def _arrange_controls(self, width):
        """Reflow the same controls; keep the video surface and footer height."""
        compact = width < 1000
        # Keep the original 760 px minimum with the added audio, favorite and playlist buttons.
        control_side = 32 if compact else 36
        for button in (self.btn_info, self.btn_subseting, self.btn_sub, self.btn_reload,
                       self.btn_vol, self.btn_audio, self.btn_dynamic_island, self.btn_fs):
            if button.width() != control_side:
                button.setFixedSize(control_side, control_side)
        transport_side = 26 if compact else 36
        for button in (self.btn_favorite, self.btn_shuffle, self.btn_prev,
                       self.btn_next, self.btn_repeat, self.btn_add_playlist):
            if button.width() != transport_side:
                button.setFixedSize(transport_side, transport_side)
        play_side = 34 if compact else 40
        if self.btn_play.width() != play_side:
            self.btn_play.setFixedSize(play_side, play_side)
        self.extra_area.setFixedWidth(8 * control_side + 7 * 4)
        info_width = max(210, min(260 if compact else 320, int(width * 0.29)))
        if self.info_area.preferred_width != info_width:
            self.info_area.preferred_width = info_width
            self.info_area.updateGeometry()
        if self.info_area.maximumWidth() != info_width:
            self.info_area.setMaximumWidth(info_width)
        if compact == self._compact_layout:
            return
        self._compact_layout = compact
        self.transport_layout.setSpacing(2 if compact else 8)
        for widget in (self.info_area, self.center_area, self.extra_area, self.slider_area):
            self.main_layout.removeWidget(widget)
        self.center_layout.removeWidget(self.slider_area)
        if compact:
            self.main_layout.addWidget(self.info_area, 0, 0, 2, 1)
            self.main_layout.addWidget(self.slider_area, 0, 1, 1, 2)
            self.main_layout.addWidget(self.center_area, 1, 1)
            self.main_layout.addWidget(self.extra_area, 1, 2)
        else:
            self.center_layout.insertWidget(0, self.slider_area)
            self.main_layout.addWidget(self.info_area, 0, 0)
            self.main_layout.addWidget(self.center_area, 0, 1)
            self.main_layout.addWidget(self.extra_area, 0, 2)
        self.slider_area.show()

        
        # --- HÀM HỖ TRỢ XỬ LÝ CLICK ---
    def eventFilter(self, watched, event):
        # Kiểm tra nếu click vào vùng info_area hoặc bất kỳ con nào của nó
        if watched == self.info_area and event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self.video_clicked.emit()
                return True # Đã xử lý xong sự kiện
        return super().eventFilter(watched, event)

    def format_time(self, ms):
        s = max(0, int(ms or 0) // 1000)
        h, rem = divmod(s, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def _on_slider_moved(self, value):
        if self.time_slider.isSliderDown():
            self.lbl_current_time.setText(self.format_time(value))

    def update_play_state(self, is_playing):
        self._is_playing_visual = bool(is_playing)
        button_icon(self.btn_play, "pause" if is_playing else "play", color=INK)
        self.btn_play.setToolTip(tr_pair("Tạm dừng", "Pause") if is_playing else tr_pair("Phát", "Play"))

    def update_position(self, ms, time_str):
        if not self.time_slider.isSliderDown():
            if self.time_slider.value() != ms:
                self.time_slider.blockSignals(True)
                self.time_slider.setValue(ms)
                self.time_slider.blockSignals(False)
            if time_str != getattr(self, "_last_time_str", None):
                self._last_time_str = time_str
                self.lbl_current_time.setText(time_str)

    def update_duration(self, ms, time_str):
        if self.time_slider.maximum() != ms:
            self.time_slider.setRange(0, ms)
        if time_str != getattr(self, "_last_dur_str", None):
            self._last_dur_str = time_str
            self.lbl_total_time.setText(time_str)

    def set_media_info(self, title, artist="",item_data=None):
        # Code này giờ sẽ chạy tốt vì self.lbl_song_info ĐÃ CÓ
        if not hasattr(self, 'lbl_song_info'):
            return
        self._current_item_data = item_data
        if self.info_popup.isVisible():
            self.info_popup.update_info(item_data)
        self.mini_video_dock.prepare_media()
        raw_title = str(title or "")
        display_title = raw_title
        if len(display_title) > 40:
            display_title = display_title[:37] + "..."

        if artist is None:
            artist = "Unknown Artist"
        raw_artist = str(artist)
        safe_title = html.escape(display_title)
        safe_artist = html.escape(raw_artist)

        formatted_text = f"""
            <div style='line-height: 120%;'>
                <span style='font-size: 14px; font-weight: bold; color: white;'>{safe_title}</span><br>
                <span style='font-size: 11px; color: #b3b3b3;'>{safe_artist}</span>
            </div>
        """
        self.lbl_song_info.setText(formatted_text)
        song_tip = f"{raw_title}\n{tr_pair('Nghệ sĩ', 'Artist')}: {raw_artist}"
        self.lbl_song_info.setToolTip(song_tip)
        self.info_area.setToolTip(song_tip)
        
        # 🔥 KHI CÓ VIDEO -> BẬT NÚT RELOAD, YÊU THÍCH, PLAYLIST & INFO
        self.btn_info.setEnabled(item_data is not None)
        self.btn_reload.setEnabled(True)
        self.btn_favorite.setEnabled(True)
        self.btn_add_playlist.setEnabled(True)
        main_win = self.window()
        if main_win and hasattr(main_win, 'media_manager') and getattr(main_win.media_manager, 'enabled', False):
            # Lấy biến title và artist sẵn có trong hàm của bác đẩy lên hệ thống
            main_win.media_manager.update_metadata(title, artist)
            main_win.media_manager.set_playing(True)
    
    def set_mini_audio_art(self, is_audio: bool, *, cover_path: str | None = None, file_path: str = ""):
        """Show crisp album cover + format pill inside the 140x80 mini preview for audio-only files."""
        if hasattr(self, "mini_audio_cover") and is_audio:
            self.mini_audio_cover.set_track(cover_path=cover_path, file_path=file_path)
        if hasattr(self, "mini_video_dock"):
            self.mini_video_dock.set_audio_mode(bool(is_audio))

    # Thêm vào class PlaybackBar
    def set_mini_video_visible(self, visible):
        """Ẩn/Hiện khung chứa video nhỏ"""
        if visible:
            # Khi hiện: Trả lại kích thước cũ và hiện lên
            self.video_mini_placeholder.setFixedSize(140, 80)
            self.video_mini_placeholder.show()
        else:
            # Khi ẩn: Ẩn đi VÀ ép kích thước về 0 để layout co lại
            self.video_mini_placeholder.hide()
            self.video_mini_placeholder.setFixedSize(0, 0)
            
        # Buộc layout cập nhật ngay lập tức
        self.info_area.updateGeometry()

    def set_shuffle_visual(self, is_active):
        """Đổi màu nút Shuffle dựa trên trạng thái từ MainWindow"""
        self._shuffle_active = bool(is_active)
        button_icon(self.btn_shuffle, "shuffle", color=ACCENT if is_active else TEXT)
        self.btn_shuffle.setToolTip(
            tr_pair("Phát ngẫu nhiên: bật", "Shuffle: On")
            if is_active
            else tr_pair("Phát ngẫu nhiên: tắt", "Shuffle: Off")
        )

    def set_repeat_visual(self, mode: str):
        """Cập nhật biểu tượng nút Repeat 3 chế độ ('off' | 'all' | 'one')."""
        m = str(mode or "off").strip().lower()
        if m not in ("off", "all", "one"):
            m = "off"
        self._repeat_mode = m
        ico = "repeat-1" if m == "one" else "repeat"
        button_icon(self.btn_repeat, ico, color=ACCENT if m != "off" else TEXT)
        if m == "one":
            tip = tr_pair("Lặp lại: 1 bài (bấm để tắt)", "Repeat: One (click to turn off)")
        elif m == "all":
            tip = tr_pair("Lặp lại: Danh sách (bấm để lặp 1 bài)", "Repeat: Playlist (click for Repeat One)")
        else:
            tip = tr_pair("Lặp lại: Tắt (bấm để lặp danh sách)", "Repeat: Off (click to repeat playlist)")
        self.btn_repeat.setToolTip(tip)

    def retranslate_ui(self, lang: str | None = None):
        lg = get_language() if lang is None else lang
        self.set_repeat_visual(getattr(self, "_repeat_mode", "off"))
        self.set_shuffle_visual(getattr(self, "_shuffle_active", False))
        self.set_favorite_visual(getattr(self, "_favorite_active", False))
        self.btn_prev.setToolTip(tr_pair("Bài trước", "Previous track", lg))
        self.btn_next.setToolTip(tr_pair("Bài tiếp theo", "Next track", lg))
        is_playing = bool(getattr(self, "_is_playing_visual", False))
        self.btn_play.setToolTip(tr_pair("Tạm dừng", "Pause", lg) if is_playing else tr_pair("Phát / Tạm dừng", "Play / Pause", lg))
        self.btn_add_playlist.setToolTip(tr_pair("Thêm vào Playlist", "Add to Playlist", lg))
        self.btn_info.setToolTip(tr_pair("Thông tin chi tiết bài hát", "Media Information", lg))
        self.btn_subseting.setToolTip(tr_pair("Cài đặt phụ đề", "Subtitle Settings", lg))
        self.btn_sub.setToolTip(tr_pair("Công cụ khớp & chỉnh sửa phụ đề (Subtitle Tools)", "Subtitle Editor & Sync Tools", lg))
        self.btn_reload.setToolTip(tr_pair("Tạo lại phụ đề (AI Force)", "Regenerate Subtitles (AI)", lg))
        self.btn_vol.setToolTip(tr_pair("Âm lượng", "Volume", lg))
        self.btn_dynamic_island.setToolTip(tr_pair("Chế độ mini player", "Mini Player Mode", lg))
        is_fs = bool(getattr(self, "_is_fullscreen_visual", False))
        self.btn_fs.setToolTip(tr_pair("Thoát toàn màn hình", "Exit Fullscreen", lg) if is_fs else tr_pair("Toàn màn hình", "Fullscreen", lg))
        if self._current_item_data is None and hasattr(self, "lbl_song_info"):
            t_idle = tr_pair("Chưa có tiêu đề", "No track selected", lg)
            s_idle = tr_pair("Chọn video để phát", "Choose a media file to play", lg)
            self.lbl_song_info.setText(
                f"<div style='line-height: 120%;'>"
                f"<span style='font-size: 14px; font-weight: bold; color: white;'>{html.escape(t_idle)}</span><br>"
                f"<span style='font-size: 11px; color: #b3b3b3;'>{html.escape(s_idle)}</span></div>"
            )
            self.lbl_song_info.setToolTip("")
            if hasattr(self, "info_area"):
                self.info_area.setToolTip("")
        elif self._current_item_data is not None and hasattr(self, "lbl_song_info"):
            item = self._current_item_data
            if isinstance(item, dict):
                t_cur = str(item.get("title", "") or "")
                a_cur = str(item.get("artist", "") or "")
            else:
                t_cur = str(getattr(item, "title", "") or "")
                a_cur = str(getattr(item, "artist", "") or "")
            tip_cur = f"{t_cur}\n{a_cur}" if a_cur else t_cur
            self.lbl_song_info.setToolTip(tip_cur)
            if hasattr(self, "info_area"):
                self.info_area.setToolTip(tip_cur)

    def cleanup(self):
        if hasattr(self, "time_slider") and hasattr(self.time_slider, "cleanup"):
            self.time_slider.cleanup()
        if hasattr(self, "info_popup") and self.info_popup is not None:
            try:
                self.info_popup.hide()
                self.info_popup.close()
                self.info_popup.deleteLater()
            except RuntimeError:
                pass

    def set_favorite_visual(self, is_favorite: bool):
        """Cập nhật biểu tượng trái tim Yêu thích theo bài đang phát"""
        self._favorite_active = bool(is_favorite)
        button_icon(
            self.btn_favorite,
            "heart-filled" if is_favorite else "heart",
            color=HEART_COLOR if is_favorite else TEXT,
        )
        self.btn_favorite.setToolTip(
            tr_pair("Bỏ khỏi Yêu thích", "Remove from Favorites")
            if is_favorite
            else tr_pair("Thêm vào Yêu thích", "Add to Favorites")
        )

    def update_volume_icon(self, volume):
        name = "volume-x" if volume == 0 else "volume-1" if volume < 0.5 else "volume-2"
        button_icon(self.btn_vol, name)

    def update_fullscreen_icon(self, fullscreen):
        self._is_fullscreen_visual = bool(fullscreen)
        button_icon(self.btn_fs, "minimize" if fullscreen else "maximize")
        self.btn_fs.setToolTip(
            tr_pair("Thoát toàn màn hình", "Exit Fullscreen")
            if fullscreen
            else tr_pair("Toàn màn hình", "Fullscreen")
        )
            
    def show_video_info_popup(self):
        """Hiển thị hộp thoại thông tin chi tiết bài hát/video."""
        if getattr(self, '_current_item_data', None):
            self.info_popup.update_info(self._current_item_data)
            self.info_popup.show_above_widget(self)
