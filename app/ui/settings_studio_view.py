"""Commercial Hi-Fi Studio Settings view adapter (unified cards, auto-save & safe VI/EN i18n)."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from core.audio_profile import detect_preset, normalize_peq_filters
from pipeline.content_mode import DIALOGUE
from ui.design_system import FORM_STYLE
from ui.i18n import (
    SUPPORTED_LANGUAGES,
    get_language,
    install_app_language_manager,
    normalize_language,
    set_language,
    tr_pair,
    translate_widget_tree,
)
from ui.icons import ACCENT, INK, MUTED, TEXT, button_icon
from version import APP_VERSION

_PORTAL_LINKS = {
    'Google Gemini': ('Google AI Studio', 'https://aistudio.google.com/apikey'),
    'OpenAI (GPT-4o)': ('OpenAI Platform', 'https://platform.openai.com/api-keys'),
    'Claude 3.5': ('Anthropic Console', 'https://console.anthropic.com/settings/keys'),
}

# Canonical internal values preserved 100% on SettingsPage combos -> Clean VI / EN display labels
_CONTENT_MODE_ITEMS = (
    ('lyrics', 'Lời bài hát (Nhạc / MV)', 'Song Lyrics (Music / MV)'),
    ('dialogue', 'Hội thoại / Phim / Podcast', 'Dialogue / Video / Podcast'),
)
_FAST_LYRICS_ITEMS = (
    ('Bật (Siêu tốc)', 'Bật — Ưu tiên lời chuẩn & căn nhịp siêu tốc (< 1s)', 'On — Instant synced lyrics & vocal sync (< 1s)'),
    ('Tắt (Luôn dùng AI)', 'Tắt — Luôn chạy nhận diện giọng nói Whisper AI', 'Off — Always run Whisper AI transcription'),
)
_COMPUTE_DEVICE_ITEMS = (
    ('cuda', 'GPU NVIDIA (CUDA ⚡)', 'NVIDIA GPU (CUDA ⚡)'),
    ('cpu', 'CPU (Bộ vi xử lý)', 'CPU (Software)'),
)
_ONLINE_PROVIDER_ITEMS = (
    ('Local Default', 'Dịch nội bộ · NLLB-200 (Ngoại tuyến)', 'Local Offline · NLLB-200 (Free)'),
    ('Google Gemini', 'Google Gemini (Khuyên dùng cho nhạc)', 'Google Gemini (Recommended for lyrics)'),
    ('OpenAI (GPT-4o)', 'OpenAI · GPT-4o / GPT-5', 'OpenAI · GPT-4o / GPT-5'),
    ('Claude 3.5', 'Anthropic Claude · Sonnet / Haiku', 'Anthropic Claude · Sonnet / Haiku'),
)
_GENIUS_MODE_ITEMS = (
    ('Tắt (Nhanh)', 'Tắt — Dịch trực tiếp tốc độ cao', 'Off — Direct fast translation'),
    ('Bật (Chính xác cao)', 'Bật — Đối chiếu lời gốc chuẩn trên Genius', 'On — Verify with official Genius lyrics'),
)
_AUTO_UPDATE_ITEMS = (
    ('on', 'Bật — Kiểm tra tự động mỗi ngày', 'On — Check daily automatically'),
    ('off', 'Tắt — Chỉ kiểm tra thủ công', 'Off — Manual checks only'),
)
_WORKSPACE_MODE_ITEMS = (
    ('both', 'Cả hai — BoTube Offline + YouTube Online', 'Both — BoTube Offline + YouTube Online'),
    ('offline', 'Offline — Chỉ BoTube gốc (Ẩn YouTube)', 'Offline Only — Classic BoTube (Hide YouTube)'),
    ('online', 'Online — Chỉ YouTube (+ Tải về & Cài đặt)', 'Online Only — YouTube Studio (+ Downloads & Settings)'),
)
_AUDIO_PRESET_ITEMS = (
    ('master_hifi', 'Chuẩn Hi-Fi (Hợp nhất)', 'Hi-Fi Master (Unified)'),
    ('studio_dawn_aria2', 'Dawn Pro 2 · Aria 2', 'Dawn Pro 2 · Aria 2'),
    ('dac_bitperfect', 'DAC Rời · Bit-Perfect', 'External DAC · Bit-Perfect'),
    ('bit_pure', 'Nguyên bản', 'Bit-Pure Original'),
    ('youtube', 'YouTube (−14 LUFS)', 'YouTube (−14 LUFS)'),
    ('walkman_vivid', 'Sống động', 'Walkman Vivid'),
    ('bypass', 'Tắt (Bypass)', 'Bypass (Raw)'),
    ('custom', 'Tùy chỉnh', 'Custom'),
)
_YT_AUDIO_MODE_ITEMS = (
    ('hifi', 'Hi-Fi 64-bit BoTube (EQ / WASAPI)', 'BoTube 64-bit Hi-Fi (EQ / WASAPI)'),
    ('direct', 'Truyền thẳng · Nhẹ máy (Không bộ lọc)', 'Direct Passthrough · Lite (Bypass Filter)'),
)

_STUDIO_STYLE = FORM_STYLE + '''
    QWidget#settingsPageHost { background: #0D1118; font-family: 'Segoe UI'; }
    QLabel { color: #EDF3FA; background: transparent; border: none; }
    QLabel#studioTitle { font-size: 22px; font-weight: 700; color: #EDF3FA; }
    QLabel#studioSubtitle { font-size: 12px; color: #8FA2B7; }
    QFrame#studioCard { background: #131A24; border: 1px solid #202C3C; border-radius: 12px; }
    QLabel#studioCardTitle { font-size: 14px; font-weight: 700; color: #EDF3FA; }
    QLabel#studioRowTitle { font-size: 13px; font-weight: 600; color: #EDF3FA; }
    QLabel#studioRowDesc { font-size: 11px; color: #8FA2B7; }
    QLabel#studioBadge { background: #16332B; color: #77E0BE; border: 1px solid #2D5A4E;
        border-radius: 6px; padding: 3px 10px; font-size: 11px; font-weight: 600; }
    QLabel#studioBadge[tone="neutral"] { background: #1A232E; color: #9AAABC; border-color: #2B394B; }
    QLabel#studioSavePill { background: #142B24; color: #77E0BE; border: 1px solid #2A5649;
        border-radius: 12px; padding: 3px 10px; font-size: 11px; font-weight: 600; }
    QLabel#studioLink { font-size: 11px; color: #8FA2B7; }
    QLabel#studioUpdateStatus { font-size: 11px; font-weight: 600; color: #8FA2B7; }
    QLabel#studioUpdateStatus[tone="good"] { color: #77E0BE; }
    QLabel#studioUpdateStatus[tone="error"] { color: #FF9EA9; }
    QFrame#studioDivider { background: #1C2635; max-height: 1px; min-height: 1px; border: none; }
    QPushButton#studioSubBtn { background: #1A232E; color: #EDF3FA; border: 1px solid #283648;
        border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; }
    QPushButton#studioSubBtn:hover { background: #233040; border-color: #3E526A; }
    QPushButton#studioOptBtn { background: #162B26; color: #77E0BE; border: 1px solid #2D5A4E;
        border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; }
    QPushButton#studioOptBtn:hover { background: #1E3A33; border-color: #77E0BE; }
    QPushButton#studioEyeBtn { background: #18212D; color: #9AAABC; border: 1px solid #273445;
        border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600; }
    QPushButton#studioEyeBtn:hover { background: #222F40; color: #EDF3FA; }
    QPushButton#studioEyeBtn:disabled { color: #526173; border-color: #1D2734; }
    QScrollArea#studioScroll { background: transparent; border: none; }
    QWidget#studioScrollBody { background: transparent; border: none; }
    QSlider::groove:horizontal { height: 4px; background: #243242; border-radius: 2px; }
    QSlider::sub-page:horizontal { background: #77E0BE; border-radius: 2px; }
    QSlider::handle:horizontal { background: #EDF3FA; border: 2px solid #77E0BE;
        width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }
    QScrollBar:vertical { background: #0D1118; width: 8px; border-radius: 4px; }
    QScrollBar::handle:vertical { background: #263447; border-radius: 4px; min-height: 28px; }
    QScrollBar::handle:vertical:hover { background: #364A64; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    QCheckBox#studioLiteCheck { color: #EDF3FA; font-size: 12.5px; font-weight: 600; spacing: 10px;
        background: #151C26; border: 1px solid #273445; border-radius: 8px; padding: 6px 12px; }
    QCheckBox#studioLiteCheck:hover { border-color: #3E526A; background: #1A2330; }
    QCheckBox#studioLiteCheck:checked { background: #142B24; border-color: #2E6454; color: #93F2D3; }
    QCheckBox#studioLiteCheck::indicator { width: 17px; height: 17px; border-radius: 5px;
        border: 1.5px solid #445870; background: #0E141D; }
    QCheckBox#studioLiteCheck::indicator:hover { border-color: #77E0BE; }
    QCheckBox#studioLiteCheck::indicator:checked { background: #77E0BE; border: 1.5px solid #77E0BE; }
'''


class _StudioCheckBox(QCheckBox):
    """Dark-theme QCheckBox with crisp antialiased vector checkmark inside checked indicator."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.isChecked():
            return
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        r = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        if not r.isValid() or r.width() < 8:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor('#0A0B0E'), 2.1)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx, cy = float(r.x()), float(r.y())
        rw, rh = float(r.width()), float(r.height())
        path = QPainterPath()
        path.moveTo(cx + rw * 0.24, cy + rh * 0.52)
        path.lineTo(cx + rw * 0.44, cy + rh * 0.72)
        path.lineTo(cx + rw * 0.78, cy + rh * 0.30)
        p.drawPath(path)
        p.end()


class _YtdlpUpdateWorker(QThread):
    """Background worker for 1-click official GitHub SHA-256 yt-dlp.exe update."""

    progress = Signal(str, str)  # (vi_msg, en_msg)
    done = Signal(object)  # YtdlpUpdateResult

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)

    def run(self) -> None:
        from core.ytdlp_updater import YtdlpUpdateResult, update_ytdlp_one_click

        try:
            res = update_ytdlp_one_click(
                progress_cb=lambda vi_m, en_m: (
                    self.progress.emit(vi_m, en_m) if not self.isInterruptionRequested() else None
                ),
                cancel_cb=self.isInterruptionRequested,
            )
            if not self.isInterruptionRequested():
                self.done.emit(res)
        except Exception as err:
            if not self.isInterruptionRequested():
                self.done.emit(
                    YtdlpUpdateResult(
                        status="error",
                        vi_message=f"Cập nhật yt-dlp thất bại: {err}",
                        en_message=f"yt-dlp update failed: {err}",
                    )
                )


class _CacheInspectWorker(QThread):
    report_ready = Signal(object)

    def __init__(self, storage_root, parent: QObject | None = None):
        super().__init__(parent)
        self._storage_root = storage_root

    def run(self) -> None:
        try:
            from core.cache_manager import inspect_storage_cache
            rep = inspect_storage_cache(self._storage_root)
            if not self.isInterruptionRequested():
                self.report_ready.emit(rep)
        except Exception:
            pass


class SettingsStudioView(QObject):
    """Commercial single-column card layout around the frozen SettingsPage & VolumeSettings owners."""

    def __init__(self, controller):
        self.controller = controller
        self.page = controller.window.settings_page
        super().__init__(self.page)
        self._volume_adopted = False
        self._syncing_volume = False
        self._syncing_proxies = False
        self._in_scroll_sync = False
        self._cache_worker: _CacheInspectWorker | None = None
        self._last_cache_scan_mono: float = 0.0
        self._row_i18n_pairs: list[tuple[QLabel, str, str]] = []
        self._save_pill_timer = QTimer(self)
        self._save_pill_timer.setSingleShot(True)
        self._save_pill_timer.setInterval(2600)
        self._save_pill_timer.timeout.connect(self._hide_save_pill)

        initial_lang = normalize_language(self.page.settings.value('app_language', 'vi'))
        set_language(initial_lang, persist=False)
        self._build_ui()
        self._wire_proxy_sync()
        from ui.wheel_guard import install_wheel_guard
        install_wheel_guard(self.page)
        install_wheel_guard(self.scroll_host)
        self.page.installEventFilter(self)
        self.scroll.viewport().installEventFilter(self)
        install_app_language_manager(controller.window, settings=self.page.settings)
        QTimer.singleShot(0, self._adopt_volume_controls)
        self.sync_from_controller()
        if get_language() == 'en':
            self.retranslate_ui('en')
        QTimer.singleShot(0, self._sync_scroll_geometry)

    def _register_label_i18n(self, lbl: QLabel, vi_text: str, en_text: str) -> QLabel:
        self._row_i18n_pairs.append((lbl, vi_text, en_text))
        lbl.setText(tr_pair(vi_text, en_text))
        return lbl

    def _build_ui(self):
        page = self.page
        page.setObjectName('settingsPageHost')
        page.setMinimumSize(0, 0)
        page.setStyleSheet(_STUDIO_STYLE)

        root = page.layout()
        # Preserve legacy widgets/content_layout inside a hidden owner bin so VolumeSettings & contracts stay intact.
        self._legacy_bin = QWidget(page)
        self._legacy_bin.setObjectName('legacySettingsOwnerBin')
        self._legacy_bin.hide()
        self._legacy_bin.setFixedSize(0, 0)
        if root is not None:
            while root.count():
                item = root.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(self._legacy_bin)
                    w.hide()
        else:
            root = QVBoxLayout(page)

        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        # Clean header bar + non-blocking auto-save pill + Reset / Save actions
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName('studioTitle')
        self._register_label_i18n(self.lbl_title, 'Cài đặt', 'Settings')

        self.lbl_subtitle = QLabel()
        self.lbl_subtitle.setObjectName('studioSubtitle')
        self.lbl_subtitle.setWordWrap(True)
        self.lbl_subtitle.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.lbl_subtitle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._register_label_i18n(
            self.lbl_subtitle,
            'Ngôn ngữ giao diện, âm thanh phòng thu, mô hình nhận diện lời và dịch vụ dịch thuật.',
            'App language, studio audio output, speech recognition models, and lyric translation.',
        )
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_subtitle)
        hdr.addLayout(title_col, stretch=1)

        self.lbl_save_status = QLabel('')
        self.lbl_save_status.setObjectName('studioSavePill')
        self.lbl_save_status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.lbl_save_status.hide()
        hdr.addWidget(self.lbl_save_status, alignment=Qt.AlignmentFlag.AlignVCenter)

        page.btn_reset.setMinimumSize(132, 36)
        page.btn_reset.setMaximumWidth(180)
        page.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            page.btn_reset,
            'rotate-ccw',
            tr_pair('Đặt lại tất cả về mặc định', 'Reset all settings to defaults'),
            color=MUTED,
            size=14,
            icon_only=False,
        )
        page.btn_reset.setText(tr_pair('Đặt lại mặc định', 'Reset Defaults'))
        hdr.addWidget(page.btn_reset)

        # Replace blocking modal save popup on studio header button with smooth silent save + inline pill
        try:
            page.btn_save.clicked.disconnect(page.save_settings)
        except (TypeError, RuntimeError):
            pass
        page.btn_save.clicked.connect(self._on_save_button_clicked)
        page.settings_changed.connect(self._on_page_settings_changed)
        page.btn_save.setProperty('role', 'primary')
        page.btn_save.setMinimumSize(124, 36)
        page.btn_save.setMaximumWidth(168)
        page.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            page.btn_save,
            'save',
            tr_pair('Lưu cài đặt', 'Save Settings'),
            color=INK,
            size=14,
            icon_only=False,
        )
        page.btn_save.setText(tr_pair('Lưu cài đặt', 'Save Settings'))
        hdr.addWidget(page.btn_save)
        root.addLayout(hdr)

        # Centered commercial scroll area with exact width-for-height sizing (zero phantom bottom void)
        self.scroll = QScrollArea(page)
        self.scroll.setObjectName('studioScroll')
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.scroll_host = QWidget()
        self.scroll_host.setObjectName('studioScrollBody')

        self.col_wrap = QWidget(self.scroll_host)
        self.col_wrap.setObjectName('studioScrollBody')
        self.cards_layout = QVBoxLayout(self.col_wrap)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(12)

        self._build_appearance_card()
        self._build_workspace_card()
        self._build_audio_card()
        self._build_asr_card()
        self._build_translation_card()
        self._build_update_card()

        self.scroll.setWidget(self.scroll_host)
        root.addWidget(self.scroll, stretch=1)
        self._sync_scroll_geometry()

    def _sync_scroll_geometry(self) -> None:
        """Compute exact per-card width-for-height geometry so maximized scroll has 0px void & 0 stretched cards."""
        if self._in_scroll_sync or not hasattr(self, 'scroll') or not hasattr(self, 'col_wrap'):
            return
        self._in_scroll_sync = True
        try:
            vp = self.scroll.viewport()
            cards = []
            for idx in range(self.cards_layout.count()):
                item = self.cards_layout.itemAt(idx)
                w = item.widget() if item is not None else None
                if w is not None and not w.isHidden():
                    cards.append(w)

            def _layout_at(target_vp_w: int, target_vp_h: int) -> None:
                col_w = min(880, max(340, target_vp_w - 8))
                self.col_wrap.setFixedWidth(col_w)
                total_h = 0
                spacing = self.cards_layout.spacing()
                for idx, card in enumerate(cards):
                    card.setMinimumHeight(0)
                    card.setMaximumHeight(16777215)
                    card.setFixedWidth(col_w)
                    lay = card.layout()
                    if lay is not None:
                        lay.invalidate()
                        lay.activate()
                        card_h = (
                            lay.totalHeightForWidth(col_w)
                            if lay.hasHeightForWidth()
                            else lay.sizeHint().height()
                        )
                    else:
                        card_h = card.sizeHint().height()
                    card_h = max(48, int(card_h))
                    card.setFixedHeight(card_h)
                    total_h += card_h
                    if idx > 0:
                        total_h += spacing

                self.cards_layout.invalidate()
                self.cards_layout.activate()
                col_x = max(0, (target_vp_w - col_w) // 2)
                top_pad = 2
                bottom_pad = 16
                self.col_wrap.setGeometry(col_x, top_pad, col_w, total_h)
                self.scroll_host.resize(target_vp_w, max(target_vp_h, top_pad + total_h + bottom_pad))

            vp_w = max(360, vp.width())
            vp_h = max(120, vp.height())
            _layout_at(vp_w, vp_h)

            # Re-run once if vertical scrollbar toggled and narrowed viewport width
            vp_w2 = max(360, vp.width())
            vp_h2 = max(120, vp.height())
            if vp_w2 != vp_w or vp_h2 != vp_h:
                _layout_at(vp_w2, vp_h2)
        finally:
            self._in_scroll_sync = False

    def _make_card(
        self,
        vi_title: str,
        en_title: str,
        right_widget: QWidget | None = None,
    ) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName('studioCard')
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        lbl = QLabel()
        lbl.setObjectName('studioCardTitle')
        lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._register_label_i18n(lbl, vi_title, en_title)
        top.addWidget(lbl, alignment=Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        if right_widget is not None:
            right_widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            top.addWidget(right_widget, alignment=Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)

        div = QFrame()
        div.setObjectName('studioDivider')
        div.setFrameShape(QFrame.Shape.HLine)
        lay.addWidget(div)
        return card, lay

    def _add_card_row(
        self,
        parent_lay: QVBoxLayout,
        vi_title: str,
        en_title: str,
        vi_desc: str,
        en_desc: str,
        control: QWidget,
        footer_widget: QWidget | None = None,
    ) -> QLabel:
        if parent_lay.count() > 2:
            div = QFrame()
            div.setObjectName('studioDivider')
            div.setFrameShape(QFrame.Shape.HLine)
            parent_lay.addWidget(div)

        row_wrap = QVBoxLayout()
        row_wrap.setContentsMargins(0, 2, 0, 2)
        row_wrap.setSpacing(4)

        h = QHBoxLayout()
        h.setSpacing(14)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        lbl_t = QLabel()
        lbl_t.setObjectName('studioRowTitle')
        lbl_t.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._register_label_i18n(lbl_t, vi_title, en_title)
        left.addWidget(lbl_t)
        if vi_desc or en_desc:
            lbl_d = QLabel()
            lbl_d.setObjectName('studioRowDesc')
            lbl_d.setWordWrap(True)
            lbl_d.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            lbl_d.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self._register_label_i18n(lbl_d, vi_desc, en_desc)
            left.addWidget(lbl_d)
        else:
            lbl_d = lbl_t

        control.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        h.addLayout(left, stretch=1)
        h.addWidget(control, alignment=Qt.AlignmentFlag.AlignVCenter)
        row_wrap.addLayout(h)

        if footer_widget is not None:
            row_wrap.addWidget(footer_widget)
        parent_lay.addLayout(row_wrap)
        return lbl_d

    @staticmethod
    def _make_proxy_combo(items: tuple[tuple[str, str, str], ...]) -> QComboBox:
        combo = QComboBox()
        combo.setFixedWidth(340)
        combo.setFixedHeight(34)
        is_en = get_language() == 'en'
        for canonical_key, vi_lbl, en_lbl in items:
            combo.addItem(en_lbl if is_en else vi_lbl, canonical_key)
        return combo

    @staticmethod
    def _retranslate_proxy_combo(combo: QComboBox, items: tuple[tuple[str, str, str], ...], lang: str) -> None:
        is_en = normalize_language(lang) == 'en'
        combo.blockSignals(True)
        try:
            for i, (_key, vi_lbl, en_lbl) in enumerate(items):
                if i < combo.count():
                    combo.setItemText(i, en_lbl if is_en else vi_lbl)
        finally:
            combo.blockSignals(False)

    def _build_appearance_card(self):
        self.lbl_lang_badge = QLabel()
        self.lbl_lang_badge.setObjectName('studioBadge')
        self.lbl_lang_badge.setProperty('tone', 'neutral')
        self.appearance_card, lay = self._make_card(
            'Giao diện & Ngôn ngữ',
            'Appearance & Language',
            self.lbl_lang_badge,
        )

        self.language_combo = QComboBox()
        self.language_combo.setFixedWidth(340)
        self.language_combo.setFixedHeight(34)
        for code, label in SUPPORTED_LANGUAGES:
            self.language_combo.addItem(label, code)
        cur_lang = get_language()
        idx = self.language_combo.findData(cur_lang)
        self.language_combo.setCurrentIndex(max(0, idx))
        self.language_combo.currentIndexChanged.connect(self._on_language_combo_changed)

        self._add_card_row(
            lay,
            'Ngôn ngữ hiển thị',
            'App Language',
            'Chuyển đổi tức thì ngôn ngữ toàn bộ giao diện ứng dụng (không làm thay đổi phụ đề hay dữ liệu đã lưu).',
            'Switch the entire application interface language instantly (does not alter saved subtitles or user data).',
            self.language_combo,
        )
        self._update_language_badge(cur_lang)
        self.cards_layout.addWidget(self.appearance_card)

    def _build_workspace_card(self):
        self.lbl_workspace_badge = QLabel()
        self.lbl_workspace_badge.setObjectName('studioBadge')
        self.workspace_card, lay = self._make_card(
            'Chế độ ứng dụng · Offline & Online',
            'Workspace Mode · Offline & Online',
            self.lbl_workspace_badge,
        )

        self.workspace_mode_combo = self._make_proxy_combo(_WORKSPACE_MODE_ITEMS)
        win = getattr(self.controller, 'window', None)
        saved_ws = (
            win.load_saved_workspace_mode()
            if (win is not None and hasattr(win, 'load_saved_workspace_mode'))
            else 'both'
        )
        if saved_ws not in ('both', 'offline', 'online'):
            saved_ws = 'both'
        idx_ws = self.workspace_mode_combo.findData(saved_ws)
        self.workspace_mode_combo.setCurrentIndex(max(0, idx_ws))
        self.workspace_mode_combo.currentIndexChanged.connect(self._on_workspace_mode_changed)

        self._add_card_row(
            lay,
            'Chế độ hiển thị',
            'Workspace Mode',
            'Chọn Offline (chỉ BoTube gốc), Online (chỉ YouTube + Tải về & Cài đặt — ẩn tab không liên quan), hoặc hiển thị Cả hai.',
            'Choose Offline (classic BoTube only), Online (YouTube + Downloads & Settings only), or Both.',
            self.workspace_mode_combo,
        )
        self._update_workspace_badge(saved_ws, get_language())
        self.cards_layout.addWidget(self.workspace_card)

    def _update_workspace_badge(self, mode: str, lang: str | None = None) -> None:
        is_en = normalize_language(lang or get_language()) == 'en'
        m = str(mode or 'both').strip().lower()
        if m == 'offline':
            self.lbl_workspace_badge.setText('Offline Only' if is_en else 'Chỉ Offline')
            self.lbl_workspace_badge.setProperty('tone', 'neutral')
        elif m == 'online':
            self.lbl_workspace_badge.setText('YouTube Online' if is_en else 'Chỉ Online')
            self.lbl_workspace_badge.setProperty('tone', 'good')
        else:
            self.lbl_workspace_badge.setText('Both Modes' if is_en else 'Offline + Online')
            self.lbl_workspace_badge.setProperty('tone', 'good')
        self.lbl_workspace_badge.style().unpolish(self.lbl_workspace_badge)
        self.lbl_workspace_badge.style().polish(self.lbl_workspace_badge)

    def _on_workspace_mode_changed(self, *_args) -> None:
        mode = str(self.workspace_mode_combo.currentData() or 'both').strip().lower()
        if mode not in ('both', 'offline', 'online'):
            mode = 'both'
        self._update_workspace_badge(mode)
        win = getattr(self.controller, 'window', None)
        if win is not None:
            if hasattr(win, 'save_workspace_mode'):
                win.save_workspace_mode(mode)
            if hasattr(win, 'apply_workspace_mode'):
                win.apply_workspace_mode(mode, navigate=False)
        self._show_save_pill('✓ Đã đổi chế độ ứng dụng', '✓ Workspace mode updated')

    def _build_audio_card(self):
        self.lbl_audio_badge = QLabel('Chuẩn Hi-Fi · −14 LUFS')
        self.lbl_audio_badge.setObjectName('studioBadge')
        self.audio_card, lay = self._make_card(
            'Âm thanh & Thiết bị',
            'Audio & Output Device',
            self.lbl_audio_badge,
        )

        # Row 1: Preset + One-click optimal master restore
        preset_ctrl = QWidget()
        preset_ctrl.setFixedWidth(340)
        ph = QHBoxLayout(preset_ctrl)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(8)
        self.preset_combo = QComboBox()
        self.preset_combo.setFixedHeight(34)
        is_en = get_language() == 'en'
        for key, vi_lbl, en_lbl in _AUDIO_PRESET_ITEMS:
            self.preset_combo.addItem(en_lbl if is_en else vi_lbl, key)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)

        self.btn_optimal_preset = QPushButton(tr_pair('Tối ưu', 'Optimal'))
        self.btn_optimal_preset.setObjectName('studioOptBtn')
        self.btn_optimal_preset.setFixedHeight(34)
        self.btn_optimal_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            self.btn_optimal_preset,
            'sparkles',
            'Tự động chọn cấu hình nghe tối ưu nhất theo thiết bị đang phát',
            color=ACCENT,
            size=14,
            icon_only=False,
        )
        self.btn_optimal_preset.clicked.connect(self.controller.apply_unified_master_preset)
        ph.addWidget(self.preset_combo, stretch=1)
        ph.addWidget(self.btn_optimal_preset)
        self._add_card_row(
            lay,
            'Chế độ nghe',
            'Listening Mode',
            'Tự chuẩn hóa −14 LUFS chống vỡ đỉnh 0 dBTP, giữ 100% chi tiết gốc và tự thích ứng DAC rời.',
            'Normalizes loudness to −14 LUFS with 0 dBTP true-peak protection while preserving 100% source detail.',
            preset_ctrl,
        )

        # Row 2: Output device selector
        self.device_combo = QComboBox()
        self.device_combo.setFixedWidth(340)
        self.device_combo.setFixedHeight(34)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        self._add_card_row(
            lay,
            'Thiết bị phát',
            'Output Device',
            'Gắn trực tiếp USB DAC (như Moondrop Dawn Pro 2) để chạy WASAPI Exclusive bỏ qua bộ trộn Windows.',
            'Select a USB DAC directly (e.g. Moondrop Dawn Pro 2) for bit-exact WASAPI Exclusive playback.',
            self.device_combo,
        )

        # Row 3: Volume slider + VolumeSettings spinbox slot
        vol_ctrl = QWidget()
        vol_ctrl.setFixedWidth(340)
        vh = QHBoxLayout(vol_ctrl)
        vh.setContentsMargins(0, 0, 0, 0)
        vh.setSpacing(10)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(int(round(self.controller.volume() * 100)))
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)
        self.volume_slider.sliderReleased.connect(self._flush_volume_settings)
        vh.addWidget(self.volume_slider, stretch=1)
        self._volume_spin_slot = vh

        self._volume_hint_slot = QVBoxLayout()
        self._volume_hint_slot.setContentsMargins(0, 0, 0, 0)
        self._volume_hint_slot.setSpacing(0)
        hint_wrap = QWidget()
        hint_wrap.setLayout(self._volume_hint_slot)
        self._add_card_row(
            lay,
            'Âm lượng phát',
            'Playback Volume',
            '',
            '',
            vol_ctrl,
            footer_widget=hint_wrap,
        )

        # Row 4: Equalizer + Audio Benchmark tools
        tools_ctrl = QWidget()
        tools_ctrl.setFixedWidth(340)
        th = QHBoxLayout(tools_ctrl)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(8)
        self.btn_open_eq = QPushButton(tr_pair('Equalizer (10 dải / PEQ)', 'Equalizer (10-Band / PEQ)'))
        self.btn_open_eq.setObjectName('studioSubBtn')
        self.btn_open_eq.setFixedHeight(34)
        self.btn_open_eq.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_open_eq, 'sliders-horizontal', 'Mở Equalizer phòng thu 64-bit', color=TEXT, size=14, icon_only=False)
        self.btn_open_eq.clicked.connect(self.controller.open_equalizer)

        self.btn_benchmark = QPushButton(tr_pair('Đo kiểm âm', 'Audio Lab'))
        self.btn_benchmark.setObjectName('studioSubBtn')
        self.btn_benchmark.setFixedHeight(34)
        self.btn_benchmark.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            self.btn_benchmark,
            'sliders-horizontal',
            'Mở tab Đo kiểm phổ tần số & Nghe đối chiếu A/B',
            color=ACCENT,
            size=14,
            icon_only=False,
        )
        self.btn_benchmark.clicked.connect(lambda: self.controller.open_benchmark_tab(auto_run=True))
        self.page.btn_audio_benchmark = self.btn_benchmark

        th.addWidget(self.btn_open_eq, stretch=1)
        th.addWidget(self.btn_benchmark)
        self._add_card_row(
            lay,
            'Công cụ phòng thu',
            'Studio Tools',
            'Tinh chỉnh PEQ Squiglink/APO chính xác từng dải hoặc mở phòng đo phổ tần số & nghe thử A/B.',
            'Fine-tune 64-bit Parametric / 10-Band EQ or open the spectrum & live A/B audition lab.',
            tools_ctrl,
        )

        # Row 4.5: Opt-in floating subtitles on audio-only files (MP3/FLAC/WAV...) while preserving Hi-Fi Stage
        self.chk_audio_only_subtitles = _StudioCheckBox(
            tr_pair(
                'Hiện phụ đề khi phát file nhạc (MP3, FLAC...)',
                'Show subtitles on audio-only files (MP3, FLAC...)',
            )
        )
        self.chk_audio_only_subtitles.setObjectName('studioAudioSubCheck')
        self.chk_audio_only_subtitles.setFixedWidth(340)
        self.chk_audio_only_subtitles.setFixedHeight(36)
        self.chk_audio_only_subtitles.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_audio_only_subtitles.toggled.connect(self._on_audio_only_subtitles_toggled)
        self._add_card_row(
            lay,
            'Phụ đề trên file nhạc',
            'Audio-Only Subtitles',
            'Tắt (mặc định): giữ Phòng nghe Hi-Fi sạch cho MP3/FLAC/WAV. Bật: chèn phụ đề nổi lên For You, Phóng to & Toàn màn hình giống như video.',
            'Off (default): keep the Hi-Fi Audio Stage clean for MP3/FLAC/WAV. On: overlay subtitles on For You, Theater & Fullscreen just like video.',
            self.chk_audio_only_subtitles,
        )
        self._sync_audio_only_subtitles()

        # Row 5: Dedicated YouTube Direct Audio (Bypass App Filter / Lite mode for weak PCs)
        self.yt_audio_mode_combo = self._make_proxy_combo(_YT_AUDIO_MODE_ITEMS)
        self.yt_audio_mode_combo.currentIndexChanged.connect(self._on_yt_audio_mode_changed)
        self._add_card_row(
            lay,
            'Âm thanh YouTube (Tối ưu máy yếu)',
            'YouTube Audio Pipeline (Weak-PC Mode)',
            'Truyền thẳng âm thanh YouTube không qua bộ lọc DSP/FFmpeg 64-bit để giảm tối đa CPU & RAM trên máy yếu.',
            'Route YouTube audio directly without 64-bit DSP/FFmpeg filters to minimize CPU & RAM usage on low-end PCs.',
            self.yt_audio_mode_combo,
        )
        self._sync_yt_audio_mode()

        # Row 6: Single 1-Click Master Ultra-Lite Preset for Older / Low-End PCs (YouTube Online only!)
        self.chk_yt_ultra_lite = _StudioCheckBox(
            tr_pair('Bật Chế độ Siêu nhẹ (1 tích)', 'Enable Ultra-Lite Mode (1-Click)')
        )
        self.chk_yt_ultra_lite.setObjectName('studioLiteCheck')
        self.chk_yt_ultra_lite.setFixedWidth(340)
        self.chk_yt_ultra_lite.setFixedHeight(36)
        self.chk_yt_ultra_lite.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_yt_ultra_lite.toggled.connect(self._on_yt_ultra_lite_toggled)
        self._add_card_row(
            lay,
            'Chế độ Siêu nhẹ (Máy yếu / Đời cũ)',
            'Ultra-Lite Mode (Older / Low-End PCs)',
            'Chỉ 1 tích cho YouTube: bỏ DSP, ưu tiên H.264 720p đơn luồng, tắt hiệu ứng động và giảm tối đa RAM & CPU (không ảnh hưởng BoTube Offline).',
            'One-click preset for YouTube: bypasses DSP, prefers single-stream H.264 ≤720p, disables animations, and minimizes RAM & CPU (BoTube Offline untouched).',
            self.chk_yt_ultra_lite,
        )
        self._sync_yt_ultra_lite()

        self.cards_layout.addWidget(self.audio_card)

    def _build_asr_card(self):
        page = self.page
        self.asr_card, lay = self._make_card(
            'Nhận diện giọng nói · Whisper AI',
            'Speech Recognition · Whisper AI',
        )

        page.combo_model.setStyleSheet('')
        page.combo_model.setFixedWidth(340)
        page.combo_model.setFixedHeight(34)
        self._add_card_row(
            lay,
            'Mô hình Whisper',
            'Whisper Model',
            'Chọn độ chính xác (Base chạy nhanh, Large-v3 tối ưu nhất cho lời bài hát đa ngôn ngữ).',
            'Choose transcription accuracy (Base is fast; Large-v3 is best for multilingual lyrics).',
            page.combo_model,
        )

        self.content_mode_combo = self._make_proxy_combo(_CONTENT_MODE_ITEMS)
        self._add_card_row(
            lay,
            'Loại nội dung',
            'Content Type',
            'Áp dụng khi tạo hoặc dịch phụ đề mới; các tệp phụ đề đã lưu giữ nguyên.',
            'Applies when generating or translating new subtitles; existing saved subtitles remain untouched.',
            self.content_mode_combo,
        )

        # Restored Fast Lyrics setting (previously hidden in _legacy_bin!)
        self.fast_lyrics_combo = self._make_proxy_combo(_FAST_LYRICS_ITEMS)
        self._add_card_row(
            lay,
            'Lấy lời nhanh (Fast Lyrics)',
            'Fast Synced Lyrics',
            'Ưu tiên sub có sẵn (.lrc/.srt/.ass) hoặc lời chuẩn LRCLIB căn nhịp giọng hát (< 1s); tự chuyển sang Whisper nếu không khớp.',
            'Prioritize sidecar subtitles or verified LRCLIB lyrics with vocal forced-alignment (< 1s); falls back to Whisper automatically.',
            self.fast_lyrics_combo,
        )

        self.compute_device_combo = self._make_proxy_combo(_COMPUTE_DEVICE_ITEMS)
        self._add_card_row(
            lay,
            'Thiết bị tính toán',
            'Compute Device',
            'Ưu tiên GPU NVIDIA (CUDA) nếu máy có card rời để nhận diện và căn chữ từng âm tiết nhanh gấp nhiều lần.',
            'Prefer NVIDIA GPU (CUDA) when available for dramatically faster transcription and word-level alignment.',
            self.compute_device_combo,
        )

        page.btn_download_resource.setStyleSheet('')
        page.btn_download_resource.setObjectName('studioSubBtn')
        page.btn_download_resource.setFixedHeight(36)
        page.btn_download_resource.setFixedWidth(340)
        page.btn_download_resource.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(page.btn_download_resource, 'download', 'Mở trình tải tài nguyên AI', color=TEXT, size=14, icon_only=False)
        page.btn_download_resource.setText(
            tr_pair('Tải / Cập nhật mô hình && thư viện AI', 'Download / Manage Offline AI Models')
        )
        self._add_card_row(
            lay,
            'Tài nguyên ngoại tuyến',
            'Offline AI Packages',
            'Kiểm tra trạng thái cài đặt và tải xuống các gói mô hình Whisper / NLLB-200 chạy nội bộ.',
            'Check installation status and download offline Whisper / NLLB-200 model packages.',
            page.btn_download_resource,
        )
        self.cards_layout.addWidget(self.asr_card)

    def _build_translation_card(self):
        page = self.page
        self.translation_card, lay = self._make_card(
            'Dịch thuật AI & Đối soát Genius',
            'AI Translation & Genius Verification',
        )

        self.online_ai_combo = self._make_proxy_combo(_ONLINE_PROVIDER_ITEMS)
        self._add_card_row(
            lay,
            'Dịch vụ dịch thuật',
            'Translation Service',
            'Chọn mô hình NLLB-200 chạy cục bộ miễn phí hoặc dịch trực tuyến qua API đám mây.',
            'Choose free offline NLLB-200 translation or cloud AI providers for natural poetic lyrics.',
            self.online_ai_combo,
        )

        page.combo_translation_model.setStyleSheet('')
        page.combo_translation_model.setFixedWidth(340)
        page.combo_translation_model.setFixedHeight(34)
        self._add_card_row(
            lay,
            'Model dịch',
            'Translation Model',
            'Model nhẹ tiết kiệm chi phí; model cao cấp ưu tiên văn phong và ngữ cảnh lời bài hát.',
            'Flash/Mini models optimize speed & cost; flagship models prioritize lyric nuance.',
            page.combo_translation_model,
        )

        # API Key + reveal toggle + provider link
        api_ctrl = QWidget()
        api_ctrl.setFixedWidth(340)
        ah = QHBoxLayout(api_ctrl)
        ah.setContentsMargins(0, 0, 0, 0)
        ah.setSpacing(6)
        page.api_key_input.setStyleSheet('')
        page.api_key_input.setFixedHeight(34)
        page.api_key_input.setPlaceholderText(tr_pair('Nhập API Key tại đây...', 'Enter provider API key...'))
        self.btn_toggle_api_key = QPushButton(tr_pair('Hiện', 'Show'))
        self.btn_toggle_api_key.setObjectName('studioEyeBtn')
        self.btn_toggle_api_key.setFixedSize(58, 34)
        self.btn_toggle_api_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_api_key.clicked.connect(lambda: self._toggle_echo(page.api_key_input, self.btn_toggle_api_key))
        ah.addWidget(page.api_key_input, stretch=1)
        ah.addWidget(self.btn_toggle_api_key)

        self.lbl_provider_link = QLabel('')
        self.lbl_provider_link.setObjectName('studioLink')
        self.lbl_provider_link.setWordWrap(True)
        self.lbl_provider_link.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.lbl_provider_link.setOpenExternalLinks(True)
        self._add_card_row(
            lay,
            'API Key dịch thuật',
            'Provider API Key',
            'Mã xác thực chỉ lưu cục bộ trên máy của bạn khi sử dụng dịch vụ AI trực tuyến.',
            'Stored locally on your device only; used when a cloud translation provider is selected.',
            api_ctrl,
            footer_widget=self.lbl_provider_link,
        )

        self.genius_mode_combo = self._make_proxy_combo(_GENIUS_MODE_ITEMS)
        self._add_card_row(
            lay,
            'Đối soát lời Genius',
            'Genius Lyric Verification',
            'Tự đối chiếu lời gốc đáng tin cậy từ Genius để sửa lỗi nghe nhầm của Whisper trước khi dịch.',
            'Cross-check against verified Genius lyrics to repair ASR mishearings before translation.',
            self.genius_mode_combo,
        )

        gen_ctrl = QWidget()
        gen_ctrl.setFixedWidth(340)
        gh = QHBoxLayout(gen_ctrl)
        gh.setContentsMargins(0, 0, 0, 0)
        gh.setSpacing(6)
        page.genius_key_input.setStyleSheet('')
        page.genius_key_input.setFixedHeight(34)
        page.genius_key_input.setPlaceholderText(tr_pair('Nhập Genius Access Token...', 'Enter Genius Client Access Token...'))
        self.btn_toggle_genius_key = QPushButton(tr_pair('Hiện', 'Show'))
        self.btn_toggle_genius_key.setObjectName('studioEyeBtn')
        self.btn_toggle_genius_key.setFixedSize(58, 34)
        self.btn_toggle_genius_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_genius_key.clicked.connect(
            lambda: self._toggle_echo(page.genius_key_input, self.btn_toggle_genius_key)
        )
        gh.addWidget(page.genius_key_input, stretch=1)
        gh.addWidget(self.btn_toggle_genius_key)

        self.lbl_genius_link = QLabel()
        self.lbl_genius_link.setObjectName('studioLink')
        self.lbl_genius_link.setWordWrap(True)
        self.lbl_genius_link.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.lbl_genius_link.setOpenExternalLinks(True)
        self._add_card_row(
            lay,
            'Genius Access Token',
            'Genius Access Token',
            'Bắt buộc khi bật chế độ đối soát lời gốc Genius cho nhạc có lời.',
            'Required when Genius Lyric Verification is enabled for music tracks.',
            gen_ctrl,
            footer_widget=self.lbl_genius_link,
        )
        self._update_genius_portal_label()
        self.cards_layout.addWidget(self.translation_card)

    def _build_update_card(self):
        self._update_status_state = 'idle'
        self._update_status_pair: tuple[str, str] = ('', '')
        self.lbl_version_badge = QLabel(f'v{APP_VERSION}')
        self.lbl_version_badge.setObjectName('studioBadge')
        self.lbl_version_badge.setProperty('tone', 'neutral')
        self.update_card, lay = self._make_card(
            'Cập nhật ứng dụng',
            'Software Updates',
            self.lbl_version_badge,
        )

        self.auto_update_combo = self._make_proxy_combo(_AUTO_UPDATE_ITEMS)
        upd_ctrl = getattr(self.controller.window, 'update_controller', None)
        auto_on = upd_ctrl.auto_check_enabled() if upd_ctrl is not None else True
        idx = self.auto_update_combo.findData('on' if auto_on else 'off')
        self.auto_update_combo.setCurrentIndex(max(0, idx))
        self.auto_update_combo.currentIndexChanged.connect(self._on_auto_update_changed)
        self._add_card_row(
            lay,
            'Tự động kiểm tra bản mới',
            'Automatic Update Checks',
            'Tự động kiểm tra bản phát hành mới trên GitHub mỗi ngày khi mở app (chỉ tải và cài khi bạn xác nhận).',
            'Check GitHub Releases once a day on startup (never downloads or installs without your confirmation).',
            self.auto_update_combo,
        )

        self.btn_check_updates = QPushButton(tr_pair('Kiểm tra cập nhật ngay', 'Check for Updates'))
        self.btn_check_updates.setObjectName('studioSubBtn')
        self.btn_check_updates.setFixedWidth(340)
        self.btn_check_updates.setFixedHeight(36)
        self.btn_check_updates.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            self.btn_check_updates,
            'refresh-cw',
            tr_pair('Kiểm tra phiên bản mới nhất trên GitHub Releases', 'Check the latest release on GitHub Releases'),
            color=ACCENT,
            size=14,
            icon_only=False,
        )
        self.btn_check_updates.clicked.connect(self._on_check_updates_clicked)

        self.lbl_update_status = QLabel('')
        self.lbl_update_status.setObjectName('studioUpdateStatus')
        self.lbl_update_status.setWordWrap(True)
        self.lbl_update_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.lbl_update_status.hide()

        self._add_card_row(
            lay,
            'Phiên bản hiện tại',
            'Current Version',
            f'BoTube v{APP_VERSION} · Cập nhật chính thức qua GitHub Releases (giữ nguyên 100% thư viện, phụ đề và mô hình AI).',
            f'BoTube v{APP_VERSION} · Official updates via GitHub Releases (preserves 100% of your library, subtitles, and AI models).',
            self.btn_check_updates,
            footer_widget=self.lbl_update_status,
        )

        if upd_ctrl is not None:
            upd_ctrl.status_changed.connect(self._on_update_status_changed)
            st, vi_m, en_m = upd_ctrl.last_status()
            if st != 'idle' and (vi_m or en_m):
                self._on_update_status_changed(st, vi_m, en_m)

        # 1-Click Official SHA-256 yt-dlp.exe Updater (protects Downloader & YouTube Online against protocol changes)
        self._ytdlp_update_state = 'idle'
        self._ytdlp_status_pair: tuple[str, str] = ('', '')
        self._ytdlp_worker: _YtdlpUpdateWorker | None = None

        self.btn_update_ytdlp = QPushButton(tr_pair('Cập nhật yt-dlp (1 chạm)', 'Update yt-dlp (1-Click)'))
        self.btn_update_ytdlp.setObjectName('studioSubBtn')
        self.btn_update_ytdlp.setFixedWidth(340)
        self.btn_update_ytdlp.setFixedHeight(36)
        self.btn_update_ytdlp.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            self.btn_update_ytdlp,
            'download',
            tr_pair(
                'Tải và xác thực SHA-256 bản yt-dlp.exe mới nhất từ GitHub chính thức',
                'Download and SHA-256 verify the latest official yt-dlp.exe from GitHub',
            ),
            color=ACCENT,
            size=14,
            icon_only=False,
        )
        self.btn_update_ytdlp.clicked.connect(self._on_update_ytdlp_clicked)

        self.lbl_ytdlp_status = QLabel('')
        self.lbl_ytdlp_status.setObjectName('studioUpdateStatus')
        self.lbl_ytdlp_status.setWordWrap(True)
        self.lbl_ytdlp_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.lbl_ytdlp_status.hide()

        self._add_card_row(
            lay,
            'Bộ giải mã YouTube (yt-dlp)',
            'YouTube Extractor (yt-dlp)',
            'Cập nhật nhanh yt-dlp.exe chính thức từ GitHub (xác thực SHA-256 an toàn) khi YouTube đổi giao thức.',
            'Update official yt-dlp.exe from GitHub (SHA-256 verified) whenever YouTube changes its stream protocol.',
            self.btn_update_ytdlp,
            footer_widget=self.lbl_ytdlp_status,
        )

        self.cards_layout.addWidget(self.update_card)
        self._build_cache_card()

    def _storage_root_path(self):
        from pathlib import Path
        settings_path = getattr(self.controller, 'settings_path', None)
        if settings_path:
            return Path(settings_path).resolve().parent
        from paths import storage_dir
        return storage_dir()

    def _build_cache_card(self):
        self._cache_status_pair: tuple[str, str] = ('', '')
        self.lbl_cache_badge = QLabel('0 B')
        self.lbl_cache_badge.setObjectName('studioBadge')
        self.lbl_cache_badge.setProperty('tone', 'neutral')
        self.cache_card, lay = self._make_card(
            'Bộ nhớ đệm & Dọn rác',
            'Cache & Storage',
            self.lbl_cache_badge,
        )

        self.btn_clean_cache = QPushButton(tr_pair('Dọn rác thông minh', 'Smart Clean Cache'))
        self.btn_clean_cache.setObjectName('studioSubBtn')
        self.btn_clean_cache.setFixedWidth(340)
        self.btn_clean_cache.setFixedHeight(36)
        self.btn_clean_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(
            self.btn_clean_cache,
            'trash',
            tr_pair(
                'Xóa thumbnail mồ côi và tệp tạm; giữ nguyên 100% phụ đề, playlist và cài đặt',
                'Remove orphan thumbnails and temporary files; preserves 100% of subtitles, playlists, and settings',
            ),
            color=ACCENT,
            size=14,
            icon_only=False,
        )
        self.btn_clean_cache.clicked.connect(self._on_clean_cache_clicked)

        self.lbl_cache_status = QLabel('')
        self.lbl_cache_status.setObjectName('studioUpdateStatus')
        self.lbl_cache_status.setWordWrap(True)
        self.lbl_cache_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._add_card_row(
            lay,
            'Dọn ảnh nền cũ & tệp tạm',
            'Clean Orphan Thumbnails & Temp',
            'Chỉ xóa thumbnail không còn video gốc và tệp tạm — giữ nguyên 100% phụ đề, playlist, yêu thích và mô hình AI.',
            'Removes only unreferenced thumbnails and temp files — preserves 100% of subtitles, playlists, favorites, and AI models.',
            self.btn_clean_cache,
            footer_widget=self.lbl_cache_status,
        )
        self.cards_layout.addWidget(self.cache_card)
        # Defer disk rglob cache inspection until Settings is actually opened (faster startup!)
        self.lbl_cache_badge.setText('…')
        self._cache_status_pair = (
            'Đang chờ đo dung lượng bộ nhớ đệm...',
            'Ready to measure cache usage...',
        )
        self.lbl_cache_status.setText(self._cache_status_pair[1] if get_language() == 'en' else self._cache_status_pair[0])
        self.lbl_cache_status.show()

    def _apply_cache_report(self, rep) -> None:
        if rep is None or not hasattr(self, 'lbl_cache_badge'):
            return
        from core.cache_manager import format_bytes_human

        self._last_cache_scan_mono = time.monotonic()
        self.lbl_cache_badge.setText(format_bytes_human(rep.total_bytes))
        self.lbl_cache_badge.setProperty('tone', 'neutral' if rep.cleanable_files > 0 else 'good')
        self.lbl_cache_badge.style().unpolish(self.lbl_cache_badge)
        self.lbl_cache_badge.style().polish(self.lbl_cache_badge)

        vi_msg = (
            f'Thumbnail: {format_bytes_human(rep.thumbnails_total_bytes)} ({rep.thumbnails_total_files} tệp'
            + (f', {rep.thumbnails_orphan_files} rác' if rep.thumbnails_orphan_files else '')
            + f') · Lời bài hát: {format_bytes_human(rep.lyrics_cache_bytes)} · '
            f'Phụ đề AI Online: {format_bytes_human(rep.online_subs_bytes)} · '
            f'Có thể dọn ngay: {format_bytes_human(rep.cleanable_bytes)}'
        )
        en_msg = (
            f'Thumbnails: {format_bytes_human(rep.thumbnails_total_bytes)} ({rep.thumbnails_total_files} files'
            + (f', {rep.thumbnails_orphan_files} orphan' if rep.thumbnails_orphan_files else '')
            + f') · Lyrics cache: {format_bytes_human(rep.lyrics_cache_bytes)} · '
            f'Online AI subs: {format_bytes_human(rep.online_subs_bytes)} · '
            f'Reclaimable now: {format_bytes_human(rep.cleanable_bytes)}'
        )
        self._cache_status_pair = (vi_msg, en_msg)
        is_en = get_language() == 'en'
        self.lbl_cache_status.setProperty('tone', 'neutral')
        self.lbl_cache_status.setText(en_msg if is_en else vi_msg)
        self.lbl_cache_status.show()
        self.lbl_cache_status.style().unpolish(self.lbl_cache_status)
        self.lbl_cache_status.style().polish(self.lbl_cache_status)
        self._sync_scroll_geometry()

    def _on_cache_inspect_done(self, rep) -> None:
        self._apply_cache_report(rep)

    def _on_cache_inspect_finished(self, worker) -> None:
        if self._cache_worker is worker:
            self._cache_worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def refresh_cache_summary(self, *, async_scan: bool = False, force: bool = False) -> None:
        if not hasattr(self, 'lbl_cache_badge'):
            return
        if async_scan:
            now = time.monotonic()
            if not force and self._last_cache_scan_mono > 0.0 and (now - self._last_cache_scan_mono) < 15.0:
                pair = getattr(self, '_cache_status_pair', None)
                if pair:
                    self.lbl_cache_status.setText(pair[1] if get_language() == 'en' else pair[0])
                return
            if self._cache_worker is not None:
                try:
                    if self._cache_worker.isRunning():
                        return
                except RuntimeError:
                    self._cache_worker = None
            w = _CacheInspectWorker(self._storage_root_path(), self)
            w.report_ready.connect(self._on_cache_inspect_done)
            w.finished.connect(lambda worker=w: self._on_cache_inspect_finished(worker))
            self._cache_worker = w
            w.start()
            return

        from core.cache_manager import inspect_storage_cache
        rep = inspect_storage_cache(self._storage_root_path())
        self._apply_cache_report(rep)

    def _on_clean_cache_clicked(self) -> None:
        from core.cache_manager import cleanup_safe_cache, format_bytes_human

        res = cleanup_safe_cache(self._storage_root_path(), include_all_thumbnails=False)
        self.lbl_cache_badge.setText(format_bytes_human(res.after.total_bytes))
        self.lbl_cache_badge.setProperty('tone', 'good')
        self.lbl_cache_badge.style().unpolish(self.lbl_cache_badge)
        self.lbl_cache_badge.style().polish(self.lbl_cache_badge)

        if res.removed_files > 0:
            vi_msg = (
                f'✓ Đã dọn {res.removed_files} tệp rác ({format_bytes_human(res.freed_bytes)}) · '
                f'Còn lại: {format_bytes_human(res.after.total_bytes)} (giữ nguyên 100% phụ đề & playlist).'
            )
            en_msg = (
                f'✓ Cleaned {res.removed_files} unused files ({format_bytes_human(res.freed_bytes)}) · '
                f'Remaining: {format_bytes_human(res.after.total_bytes)} (100% subtitles & playlists preserved).'
            )
            self._show_save_pill('✓ Đã dọn bộ nhớ đệm an toàn', '✓ Cache cleaned safely')
        else:
            vi_msg = (
                f'✓ Bộ nhớ đệm đã gọn sạch ({format_bytes_human(res.after.total_bytes)}) — không có tệp rác nào.'
            )
            en_msg = (
                f'✓ Cache is already clean ({format_bytes_human(res.after.total_bytes)}) — no unused files found.'
            )
        self._cache_status_pair = (vi_msg, en_msg)
        is_en = get_language() == 'en'
        self.lbl_cache_status.setProperty('tone', 'good')
        self.lbl_cache_status.setText(en_msg if is_en else vi_msg)
        self.lbl_cache_status.show()
        self.lbl_cache_status.style().unpolish(self.lbl_cache_status)
        self.lbl_cache_status.style().polish(self.lbl_cache_status)
        self._sync_scroll_geometry()

    def _on_auto_update_changed(self, *_args) -> None:
        enabled = str(self.auto_update_combo.currentData() or 'on') == 'on'
        upd_ctrl = getattr(self.controller.window, 'update_controller', None)
        if upd_ctrl is not None:
            upd_ctrl.set_auto_check_enabled(enabled)
        else:
            self.page.settings.setValue('auto_check_updates', enabled)
        self._show_save_pill('✓ Đã lưu tùy chọn cập nhật', '✓ Update preference saved')

    def _on_check_updates_clicked(self) -> None:
        upd_ctrl = getattr(self.controller.window, 'update_controller', None)
        if upd_ctrl is not None:
            upd_ctrl.check_now(manual=True)

    def _on_update_status_changed(self, state: str, vi_msg: str, en_msg: str) -> None:
        self._update_status_state = state
        self._update_status_pair = (vi_msg, en_msg)
        is_en = get_language() == 'en'
        if state == 'checking':
            self.btn_check_updates.setEnabled(False)
            self.btn_check_updates.setText('Checking...' if is_en else 'Đang kiểm tra...')
            self.lbl_update_status.setProperty('tone', 'neutral')
        else:
            self.btn_check_updates.setEnabled(True)
            self.btn_check_updates.setText('Check for Updates' if is_en else 'Kiểm tra cập nhật ngay')
            if state in ('up_to_date', 'available'):
                self.lbl_update_status.setProperty('tone', 'good')
                self.lbl_version_badge.setProperty('tone', 'good')
            elif state == 'error':
                self.lbl_update_status.setProperty('tone', 'error')
            else:
                self.lbl_update_status.setProperty('tone', 'neutral')
            self.lbl_version_badge.style().unpolish(self.lbl_version_badge)
            self.lbl_version_badge.style().polish(self.lbl_version_badge)

        msg = en_msg if is_en else vi_msg
        if msg:
            self.lbl_update_status.setText(msg)
            self.lbl_update_status.show()
        else:
            self.lbl_update_status.hide()
        self.lbl_update_status.style().unpolish(self.lbl_update_status)
        self.lbl_update_status.style().polish(self.lbl_update_status)
        self._sync_scroll_geometry()

    def _on_update_ytdlp_clicked(self) -> None:
        if self._ytdlp_worker is not None:
            try:
                if self._ytdlp_worker.isRunning():
                    return
            except RuntimeError:
                self._ytdlp_worker = None
        self._set_ytdlp_status(
            'updating',
            'Đang kiểm tra phiên bản yt-dlp chính thức trên GitHub…',
            'Checking official yt-dlp release on GitHub…',
        )
        worker = _YtdlpUpdateWorker(self)
        self._ytdlp_worker = worker
        worker.progress.connect(lambda vi_m, en_m: self._set_ytdlp_status('updating', vi_m, en_m))
        worker.done.connect(self._on_ytdlp_update_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_ytdlp_update_done(self, result) -> None:
        self._ytdlp_worker = None
        st = getattr(result, 'status', 'error') or 'error'
        vi_m = str(getattr(result, 'vi_message', '') or '')
        en_m = str(getattr(result, 'en_message', '') or '')
        self._set_ytdlp_status(st, vi_m, en_m)
        if st == 'updated':
            self._show_save_pill('✓ Đã cập nhật yt-dlp.exe', '✓ yt-dlp.exe updated')

    def shutdown(self) -> None:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        for attr in ('_ytdlp_worker', '_cache_worker'):
            worker = getattr(self, attr, None)
            setattr(self, attr, None)
            if worker is not None:
                try:
                    for sig_name in ('progress', 'done', 'report_ready', 'finished'):
                        sig = getattr(worker, sig_name, None)
                        if sig is not None:
                            try:
                                sig.disconnect()
                            except (RuntimeError, TypeError):
                                pass
                    worker.requestInterruption()
                    if worker.isRunning():
                        worker.wait(1500)
                    if worker.isRunning():
                        worker.setParent(None)
                        if app is not None:
                            bag = getattr(app, '_orphan_settings_workers', None)
                            if bag is None:
                                bag = set()
                                app._orphan_settings_workers = bag
                            bag.add(worker)
                            worker.finished.connect(lambda w=worker, b=bag: (b.discard(w), w.deleteLater()))
                            if not worker.isRunning():
                                bag.discard(worker)
                                worker.deleteLater()
                        else:
                            worker.finished.connect(worker.deleteLater)
                            if not worker.isRunning():
                                worker.deleteLater()
                except RuntimeError:
                    pass

    def _set_ytdlp_status(self, state: str, vi_msg: str, en_msg: str) -> None:
        self._ytdlp_update_state = state
        self._ytdlp_status_pair = (vi_msg, en_msg)
        is_en = get_language() == 'en'
        if state == 'updating':
            self.btn_update_ytdlp.setEnabled(False)
            self.btn_update_ytdlp.setText('Updating yt-dlp...' if is_en else 'Đang cập nhật yt-dlp...')
            self.lbl_ytdlp_status.setProperty('tone', 'neutral')
        else:
            self.btn_update_ytdlp.setEnabled(True)
            self.btn_update_ytdlp.setText('Update yt-dlp (1-Click)' if is_en else 'Cập nhật yt-dlp (1 chạm)')
            if state in ('up_to_date', 'updated'):
                self.lbl_ytdlp_status.setProperty('tone', 'good')
            elif state == 'error':
                self.lbl_ytdlp_status.setProperty('tone', 'error')
            else:
                self.lbl_ytdlp_status.setProperty('tone', 'neutral')
        msg = en_msg if is_en else vi_msg
        if msg:
            self.lbl_ytdlp_status.setText(msg)
            self.lbl_ytdlp_status.show()
        else:
            self.lbl_ytdlp_status.hide()
        self.lbl_ytdlp_status.style().unpolish(self.lbl_ytdlp_status)
        self.lbl_ytdlp_status.style().polish(self.lbl_ytdlp_status)
        self._sync_scroll_geometry()

    def _wire_proxy_sync(self) -> None:
        page = self.page
        # Initial sync from underlying SettingsPage combos -> Studio proxies
        self._sync_proxies_from_page()

        # Studio proxy -> SettingsPage + silent auto-save
        self.content_mode_combo.currentIndexChanged.connect(self._on_proxy_content_mode_changed)
        self.fast_lyrics_combo.currentIndexChanged.connect(self._on_proxy_fast_lyrics_changed)
        self.compute_device_combo.currentIndexChanged.connect(self._on_proxy_device_changed)
        self.online_ai_combo.currentIndexChanged.connect(self._on_proxy_online_ai_changed)
        self.genius_mode_combo.currentIndexChanged.connect(self._on_proxy_genius_changed)

        page.combo_model.currentIndexChanged.connect(self._on_direct_ai_widget_edited)
        page.combo_translation_model.currentIndexChanged.connect(self._on_direct_ai_widget_edited)
        page.api_key_input.editingFinished.connect(self._on_direct_ai_widget_edited)
        page.genius_key_input.editingFinished.connect(self._on_direct_ai_widget_edited)

        # SettingsPage -> Studio proxy (keeps programmatic/test calls & Reset 100% synced!)
        page.combo_content_mode.currentIndexChanged.connect(self._sync_proxies_from_page)
        page.combo_fast_lyrics.currentIndexChanged.connect(self._sync_proxies_from_page)
        page.combo_device.currentIndexChanged.connect(self._sync_proxies_from_page)
        page.combo_online_ai.currentTextChanged.connect(self._on_page_online_ai_changed)
        page.combo_genius_mode.currentIndexChanged.connect(self._sync_proxies_from_page)

        self._refresh_provider_link()
        self._refresh_genius_state()

    def _sync_proxies_from_page(self, *_args) -> None:
        if self._syncing_proxies:
            return
        self._syncing_proxies = True
        try:
            page = self.page
            cm_val = page.combo_content_mode.currentData() or 'lyrics'
            idx = self.content_mode_combo.findData(cm_val)
            if idx >= 0 and self.content_mode_combo.currentIndex() != idx:
                self.content_mode_combo.setCurrentIndex(idx)

            fl_val = page.combo_fast_lyrics.currentText()
            idx = self.fast_lyrics_combo.findData(fl_val)
            if idx >= 0 and self.fast_lyrics_combo.currentIndex() != idx:
                self.fast_lyrics_combo.setCurrentIndex(idx)

            dev_val = page.combo_device.currentText()
            idx = self.compute_device_combo.findData(dev_val)
            if idx >= 0 and self.compute_device_combo.currentIndex() != idx:
                self.compute_device_combo.setCurrentIndex(idx)

            prov_val = page.combo_online_ai.currentText()
            idx = self.online_ai_combo.findData(prov_val)
            if idx >= 0 and self.online_ai_combo.currentIndex() != idx:
                self.online_ai_combo.setCurrentIndex(idx)

            gen_val = page.combo_genius_mode.currentText()
            idx = self.genius_mode_combo.findData(gen_val)
            if idx >= 0 and self.genius_mode_combo.currentIndex() != idx:
                self.genius_mode_combo.setCurrentIndex(idx)

            self._refresh_genius_state()
        finally:
            self._syncing_proxies = False

    def _on_page_online_ai_changed(self, *_args) -> None:
        self._sync_proxies_from_page()
        self._refresh_provider_link()

    def _on_proxy_content_mode_changed(self, *_args) -> None:
        if self._syncing_proxies:
            return
        val = self.content_mode_combo.currentData()
        idx = self.page.combo_content_mode.findData(val)
        if idx >= 0:
            self.page.combo_content_mode.setCurrentIndex(idx)
        self._refresh_genius_state()
        self._auto_save_ai_settings()

    def _on_proxy_fast_lyrics_changed(self, *_args) -> None:
        if self._syncing_proxies:
            return
        val = str(self.fast_lyrics_combo.currentData() or 'Bật (Siêu tốc)')
        self.page.combo_fast_lyrics.setCurrentText(val)
        self._auto_save_ai_settings()

    def _on_proxy_device_changed(self, *_args) -> None:
        if self._syncing_proxies:
            return
        val = str(self.compute_device_combo.currentData() or 'cpu')
        self.page.combo_device.setCurrentText(val)
        self._auto_save_ai_settings()

    def _on_proxy_online_ai_changed(self, *_args) -> None:
        if self._syncing_proxies:
            return
        val = str(self.online_ai_combo.currentData() or 'Local Default')
        self.page.combo_online_ai.setCurrentText(val)
        if get_language() == 'en' and self.page.combo_translation_model.count() == 1 and not self.page.combo_translation_model.isEnabled():
            self.page.combo_translation_model.setItemText(0, 'Local NLLB · Automatic')
        self._refresh_provider_link()
        self._auto_save_ai_settings()

    def _on_proxy_genius_changed(self, *_args) -> None:
        if self._syncing_proxies:
            return
        val = str(self.genius_mode_combo.currentData() or 'Tắt (Nhanh)')
        self.page.combo_genius_mode.setCurrentText(val)
        self._auto_save_ai_settings()

    def _on_direct_ai_widget_edited(self, *_args) -> None:
        if self._syncing_proxies:
            return
        self._auto_save_ai_settings()

    def _show_save_pill(self, vi_msg: str, en_msg: str) -> None:
        self._save_pill_pair = (vi_msg, en_msg)
        self.lbl_save_status.setText(tr_pair(vi_msg, en_msg))
        self.lbl_save_status.show()
        self._save_pill_timer.start()

    def _hide_save_pill(self) -> None:
        self.lbl_save_status.hide()

    def _auto_save_ai_settings(self) -> None:
        self.page.save_settings_silent()
        if self.page.isVisible():
            self._show_save_pill('✓ Đã tự động lưu', '✓ Auto-saved')

    def _on_save_button_clicked(self) -> None:
        self.page.save_settings_silent()
        self._show_save_pill('✓ Đã lưu cài đặt', '✓ Settings saved')
        win = self.controller.window
        if hasattr(win, '_show_status'):
            win._show_status(tr_pair('✅ Đã lưu cài đặt thành công', '✅ Settings saved'))

    def _on_language_combo_changed(self, *_args) -> None:
        code = normalize_language(str(self.language_combo.currentData() or 'vi'))
        self.page.settings.setValue('app_language', code)
        set_language(code, persist=False)
        self._show_save_pill('✓ Đã đổi ngôn ngữ', '✓ Language updated')

    def _update_language_badge(self, lang: str) -> None:
        is_en = normalize_language(lang) == 'en'
        self.lbl_lang_badge.setText('English · Active' if is_en else 'Tiếng Việt · Mặc định')

    def _update_genius_portal_label(self) -> None:
        prefix = tr_pair('Lấy Genius Access Token tại:', 'Get your Genius Access Token at:')
        self.lbl_genius_link.setText(
            f'{prefix} <a href="https://genius.com/api-clients" style="color: #77E0BE; text-decoration: none;">Genius API Clients</a>'
        )

    def _adopt_volume_controls(self):
        if self._volume_adopted:
            return
        spin = getattr(self.page, 'volume_percent', None)
        if spin is None:
            return
        self._volume_adopted = True
        self._volume_hint_label = None
        old_panel = spin.parentWidget()
        hint_lbl = None
        if old_panel is not None:
            for lbl in old_panel.findChildren(QLabel):
                if '50%' in lbl.text() or 'storage' in lbl.text().lower():
                    hint_lbl = lbl
                    break

        spin.setStyleSheet(
            'QSpinBox { background: #151C26; color: #EDF3FA; border: 1px solid #273445; '
            'border-radius: 8px; padding: 4px 8px; font-weight: 600; } '
            'QSpinBox:focus { border-color: #77E0BE; }'
        )
        spin.setFixedSize(78, 34)
        self._volume_spin_slot.addWidget(spin)
        from ui.wheel_guard import install_wheel_guard
        install_wheel_guard(spin)
        spin.show()
        spin.valueChanged.connect(self._on_volume_spin_changed)
        self._on_volume_spin_changed(spin.value())

        if hint_lbl is not None:
            self._volume_hint_label = hint_lbl
            hint_lbl.setStyleSheet('color: #8FA2B7; font-size: 11px; margin-left: 0px;')
            hint_lbl.setWordWrap(True)
            hint_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            hint_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            self._volume_hint_slot.addWidget(hint_lbl)
            hint_lbl.show()
            translate_widget_tree(hint_lbl, get_language())
        if old_panel is not None and old_panel is not self.page:
            old_panel.hide()
        self._sync_scroll_geometry()

    def _on_volume_slider_changed(self, value: int):
        if self._syncing_volume:
            return
        self._syncing_volume = True
        try:
            spin = getattr(self.page, 'volume_percent', None)
            if spin is not None and spin.value() != value:
                spin.setValue(int(value))
            else:
                self.controller.set_volume(value / 100.0)
        finally:
            self._syncing_volume = False

    def _on_volume_spin_changed(self, value: int):
        if self._syncing_volume:
            return
        self._syncing_volume = True
        try:
            if self.volume_slider.value() != value:
                self.volume_slider.setValue(int(value))
        finally:
            self._syncing_volume = False

    @staticmethod
    def _toggle_echo(line_edit: QLineEdit, btn: QPushButton):
        showing = line_edit.echoMode() == QLineEdit.EchoMode.Normal
        line_edit.setEchoMode(QLineEdit.EchoMode.Password if showing else QLineEdit.EchoMode.Normal)
        if showing:
            btn.setText(tr_pair('Hiện', 'Show'))
        else:
            btn.setText(tr_pair('Ẩn', 'Hide'))

    def _refresh_provider_link(self, *_):
        provider = self.page.combo_online_ai.currentText()
        if provider == 'Local Default':
            self.page.api_key_input.setEnabled(False)
            self.btn_toggle_api_key.setEnabled(False)
            self.lbl_provider_link.setText(
                tr_pair(
                    'Đang dùng dịch cục bộ NLLB-200 ngoại tuyến (không cần API Key).',
                    'Using offline NLLB-200 local translation (no API key required).',
                )
            )
            return
        self.page.api_key_input.setEnabled(True)
        self.btn_toggle_api_key.setEnabled(True)
        name, url = _PORTAL_LINKS.get(provider, ('OpenAI Platform', 'https://platform.openai.com/api-keys'))
        prefix = tr_pair('Lấy key tại:', 'Get API key at:')
        self.lbl_provider_link.setText(
            f'{prefix} <a href="{url}" style="color: #77E0BE; text-decoration: none;">{name}</a>'
        )

    def _refresh_genius_state(self, *_):
        is_dialogue = self.page.combo_content_mode.currentData() == DIALOGUE
        enabled = not is_dialogue and bool(self.page.genius_key_input.isEnabled())
        self.genius_mode_combo.setEnabled(not is_dialogue)
        self.btn_toggle_genius_key.setEnabled(enabled)

    def _on_preset_changed(self, *_):
        key = self.preset_combo.currentData()
        if not key or key == 'custom':
            return
        if key == 'master_hifi':
            self.controller.apply_unified_master_preset()
            return
        panel = self.controller.panel
        idx = panel.preset_combo.findData(key)
        if idx >= 0:
            panel.preset_combo.setCurrentIndex(idx)

    def _flush_volume_settings(self):
        win = getattr(self.controller, 'window', None)
        vs = getattr(win, '_volume_settings', None)
        if vs is not None and hasattr(vs, 'flush'):
            vs.flush()

    def _sync_yt_audio_mode(self):
        if not hasattr(self, 'yt_audio_mode_combo'):
            return
        win = getattr(self.controller, 'window', None)
        yt = getattr(win, 'youtube_online_page', None)
        passthrough = False
        if yt is not None and hasattr(yt, 'get_audio_passthrough'):
            try:
                passthrough = bool(yt.get_audio_passthrough())
            except Exception:
                passthrough = False
        target_key = 'direct' if passthrough else 'hifi'
        self.yt_audio_mode_combo.blockSignals(True)
        try:
            idx = self.yt_audio_mode_combo.findData(target_key)
            if idx >= 0:
                self.yt_audio_mode_combo.setCurrentIndex(idx)
        finally:
            self.yt_audio_mode_combo.blockSignals(False)

    def _on_yt_audio_mode_changed(self, *_):
        mode = str(self.yt_audio_mode_combo.currentData() or 'hifi').strip().lower()
        passthrough = (mode == 'direct')
        win = getattr(self.controller, 'window', None)
        yt = getattr(win, 'youtube_online_page', None)
        if yt is not None and hasattr(yt, 'set_audio_passthrough'):
            yt.set_audio_passthrough(passthrough)
        self._show_save_pill(
            '✓ YouTube: Truyền thẳng (Nhẹ máy)' if passthrough else '✓ YouTube: Hi-Fi 64-bit BoTube',
            '✓ YouTube: Direct Audio (Lite)' if passthrough else '✓ YouTube: BoTube 64-bit Hi-Fi',
        )

    def _sync_yt_ultra_lite(self):
        if not hasattr(self, 'chk_yt_ultra_lite'):
            return
        win = getattr(self.controller, 'window', None)
        yt = getattr(win, 'youtube_online_page', None)
        lite = False
        if yt is not None and hasattr(yt, 'get_ultra_lite_mode'):
            try:
                lite = bool(yt.get_ultra_lite_mode())
            except Exception:
                lite = False
        self.chk_yt_ultra_lite.blockSignals(True)
        try:
            self.chk_yt_ultra_lite.setChecked(lite)
        finally:
            self.chk_yt_ultra_lite.blockSignals(False)

    def _on_yt_ultra_lite_toggled(self, checked: bool) -> None:
        flag = bool(checked)
        win = getattr(self.controller, 'window', None)
        yt = getattr(win, 'youtube_online_page', None)
        if yt is not None and hasattr(yt, 'set_ultra_lite_mode'):
            yt.set_ultra_lite_mode(flag)
        self._sync_yt_audio_mode()
        self._show_save_pill(
            '✓ Đã bật Chế độ Siêu nhẹ cho máy yếu' if flag else '✓ Đã tắt Chế độ Siêu nhẹ YouTube',
            '✓ Ultra-Lite Mode enabled (Low-End PC)' if flag else '✓ YouTube Ultra-Lite Mode disabled',
        )

    def _sync_audio_only_subtitles(self):
        if not hasattr(self, 'chk_audio_only_subtitles'):
            return
        win = getattr(self.controller, 'window', None)
        enabled = False
        if win is not None and hasattr(win, 'is_audio_only_subtitles_enabled'):
            try:
                enabled = bool(win.is_audio_only_subtitles_enabled())
            except Exception:
                enabled = False
        self.chk_audio_only_subtitles.blockSignals(True)
        try:
            self.chk_audio_only_subtitles.setChecked(enabled)
        finally:
            self.chk_audio_only_subtitles.blockSignals(False)

    def _on_audio_only_subtitles_toggled(self, checked: bool) -> None:
        flag = bool(checked)
        win = getattr(self.controller, 'window', None)
        if win is not None and hasattr(win, 'set_audio_only_subtitles_enabled'):
            win.set_audio_only_subtitles_enabled(flag, persist=True)
        self._show_save_pill(
            '✓ Đã bật phụ đề trên file nhạc (MP3/FLAC)' if flag else '✓ Đã tắt phụ đề trên file nhạc',
            '✓ Audio-only subtitles enabled (MP3/FLAC)' if flag else '✓ Audio-only subtitles disabled',
        )

    def _on_device_changed(self, *_):
        dev = str(self.device_combo.currentData() or '')
        self.controller.set_output_device(dev)

    def retranslate_ui(self, lang: str | None = None) -> None:
        target = get_language() if lang is None else normalize_language(lang)
        is_en = target == 'en'

        self.language_combo.blockSignals(True)
        try:
            idx = self.language_combo.findData(target)
            if idx >= 0:
                self.language_combo.setCurrentIndex(idx)
        finally:
            self.language_combo.blockSignals(False)
        self._update_language_badge(target)

        for lbl, vi_t, en_t in self._row_i18n_pairs:
            lbl.setText(en_t if is_en else vi_t)

        self._retranslate_proxy_combo(self.preset_combo, _AUDIO_PRESET_ITEMS, target)
        if hasattr(self, 'yt_audio_mode_combo'):
            self._retranslate_proxy_combo(self.yt_audio_mode_combo, _YT_AUDIO_MODE_ITEMS, target)
        if hasattr(self, 'chk_yt_ultra_lite'):
            self.chk_yt_ultra_lite.setText(
                'Enable Ultra-Lite Mode (1-Click)' if is_en else 'Bật Chế độ Siêu nhẹ (1 tích)'
            )
        if hasattr(self, 'chk_audio_only_subtitles'):
            self.chk_audio_only_subtitles.setText(
                'Show subtitles on audio-only files (MP3, FLAC...)'
                if is_en
                else 'Hiện phụ đề khi phát file nhạc (MP3, FLAC...)'
            )
        self._retranslate_proxy_combo(self.content_mode_combo, _CONTENT_MODE_ITEMS, target)
        self._retranslate_proxy_combo(self.fast_lyrics_combo, _FAST_LYRICS_ITEMS, target)
        self._retranslate_proxy_combo(self.compute_device_combo, _COMPUTE_DEVICE_ITEMS, target)
        self._retranslate_proxy_combo(self.online_ai_combo, _ONLINE_PROVIDER_ITEMS, target)
        self._retranslate_proxy_combo(self.genius_mode_combo, _GENIUS_MODE_ITEMS, target)
        if hasattr(self, 'workspace_mode_combo'):
            self._retranslate_proxy_combo(self.workspace_mode_combo, _WORKSPACE_MODE_ITEMS, target)
            cur_ws = str(self.workspace_mode_combo.currentData() or 'both')
            self._update_workspace_badge(cur_ws, target)
        if hasattr(self, 'auto_update_combo'):
            self._retranslate_proxy_combo(self.auto_update_combo, _AUTO_UPDATE_ITEMS, target)
        if hasattr(self, 'btn_check_updates'):
            if getattr(self, '_update_status_state', 'idle') == 'checking':
                self.btn_check_updates.setText('Checking...' if is_en else 'Đang kiểm tra...')
            else:
                self.btn_check_updates.setText('Check for Updates' if is_en else 'Kiểm tra cập nhật ngay')
            self.btn_check_updates.setToolTip(
                'Check the latest release on GitHub Releases'
                if is_en
                else 'Kiểm tra phiên bản mới nhất trên GitHub Releases'
            )
        if hasattr(self, 'lbl_update_status') and not self.lbl_update_status.isHidden():
            vi_m, en_m = getattr(self, '_update_status_pair', ('', ''))
            self.lbl_update_status.setText(en_m if is_en else vi_m)
        if hasattr(self, 'btn_update_ytdlp'):
            if getattr(self, '_ytdlp_update_state', 'idle') == 'updating':
                self.btn_update_ytdlp.setText('Updating yt-dlp...' if is_en else 'Đang cập nhật yt-dlp...')
            else:
                self.btn_update_ytdlp.setText('Update yt-dlp (1-Click)' if is_en else 'Cập nhật yt-dlp (1 chạm)')
            self.btn_update_ytdlp.setToolTip(
                'Download and SHA-256 verify the latest official yt-dlp.exe from GitHub'
                if is_en
                else 'Tải và xác thực SHA-256 bản yt-dlp.exe mới nhất từ GitHub chính thức'
            )
        if hasattr(self, 'lbl_ytdlp_status') and not self.lbl_ytdlp_status.isHidden():
            vi_y, en_y = getattr(self, '_ytdlp_status_pair', ('', ''))
            self.lbl_ytdlp_status.setText(en_y if is_en else vi_y)
        if hasattr(self, 'btn_clean_cache'):
            self.btn_clean_cache.setText('Smart Clean Cache' if is_en else 'Dọn rác thông minh')
            self.btn_clean_cache.setToolTip(
                'Remove orphan thumbnails and temporary files; preserves 100% of subtitles, playlists, and settings'
                if is_en
                else 'Xóa thumbnail mồ côi và tệp tạm; giữ nguyên 100% phụ đề, playlist và cài đặt'
            )
        if hasattr(self, 'lbl_cache_status') and not self.lbl_cache_status.isHidden():
            vi_c, en_c = getattr(self, '_cache_status_pair', ('', ''))
            if vi_c or en_c:
                self.lbl_cache_status.setText(en_c if is_en else vi_c)
        if hasattr(self, 'lbl_save_status') and hasattr(self, '_save_pill_pair'):
            vi_s, en_s = self._save_pill_pair
            self.lbl_save_status.setText(en_s if is_en else vi_s)

        self.page.btn_reset.setText('Reset Defaults' if is_en else 'Đặt lại mặc định')
        self.page.btn_reset.setToolTip('Reset all settings to defaults' if is_en else 'Đặt lại tất cả về mặc định')
        self.page.btn_save.setText('Save Settings' if is_en else 'Lưu cài đặt')
        self.page.btn_save.setToolTip('Save Settings' if is_en else 'Lưu cài đặt')
        self.btn_optimal_preset.setText('Optimal' if is_en else 'Tối ưu')
        self.btn_optimal_preset.setToolTip(
            'Automatically choose the best listening profile for the active audio device'
            if is_en
            else 'Tự động chọn cấu hình nghe tối ưu nhất theo thiết bị đang phát'
        )
        self.btn_open_eq.setToolTip(
            'Open 64-bit Studio Equalizer' if is_en else 'Mở Equalizer phòng thu 64-bit'
        )
        self.btn_benchmark.setText('Audio Lab' if is_en else 'Đo kiểm âm')
        self.btn_benchmark.setToolTip(
            'Open Spectrum Measurement & A/B Listening Lab'
            if is_en
            else 'Mở tab Đo kiểm phổ tần số & Nghe đối chiếu A/B'
        )
        self.page.btn_download_resource.setText(
            'Download / Manage Offline AI Models' if is_en else 'Tải / Cập nhật mô hình && thư viện AI'
        )
        self.page.btn_download_resource.setToolTip(
            'Download or update offline AI models and libraries'
            if is_en
            else 'Mở trình tải tài nguyên AI'
        )
        self.page.api_key_input.setPlaceholderText(
            'Enter provider API key...' if is_en else 'Nhập API Key tại đây...'
        )
        self.page.genius_key_input.setPlaceholderText(
            'Enter Genius Client Access Token...' if is_en else 'Nhập Genius Access Token...'
        )

        for inp, btn in (
            (self.page.api_key_input, self.btn_toggle_api_key),
            (self.page.genius_key_input, self.btn_toggle_genius_key),
        ):
            showing = inp.echoMode() == QLineEdit.EchoMode.Normal
            btn.setText(('Hide' if is_en else 'Ẩn') if showing else ('Show' if is_en else 'Hiện'))

        if self.page.combo_translation_model.count() == 1 and not self.page.combo_translation_model.isEnabled():
            self.page.combo_translation_model.setItemText(
                0, 'Local NLLB · Automatic' if is_en else 'Local NLLB · Tự động'
            )

        self._update_genius_portal_label()
        self.sync_from_controller()
        self._sync_scroll_geometry()

    def _on_page_settings_changed(self, *_):
        self.sync_from_controller()

    def sync_from_controller(self):
        self._adopt_volume_controls()
        self._sync_proxies_from_page()
        ctrl = self.controller
        panel = ctrl.panel
        is_en = get_language() == 'en'

        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for i in range(panel.device_combo.count()):
            txt = panel.device_combo.itemText(i)
            data = panel.device_combo.itemData(i)
            if is_en and txt == 'Mặc định hệ thống':
                txt = 'System Default Output'
            self.device_combo.addItem(txt, data)
        self.device_combo.setCurrentIndex(max(0, panel.device_combo.currentIndex()))
        self.device_combo.blockSignals(False)

        preset_key = detect_preset(ctrl.profile, ctrl.target_lufs)
        self.preset_combo.blockSignals(True)
        idx = self.preset_combo.findData(preset_key)
        self.preset_combo.setCurrentIndex(idx if idx >= 0 else max(0, self.preset_combo.findData('custom')))
        self.preset_combo.blockSignals(False)

        peq = normalize_peq_filters(getattr(ctrl.profile, 'eq_peq_filters', ()))
        if ctrl.profile.eq_enabled and peq:
            self.btn_open_eq.setText(
                f'Equalizer · PEQ ({len(peq)} bands)' if is_en else f'Equalizer · PEQ {len(peq)} dải'
            )
        elif ctrl.profile.eq_enabled:
            self.btn_open_eq.setText('Equalizer · Active' if is_en else 'Equalizer · Đang bật')
        else:
            self.btn_open_eq.setText('Equalizer (10-Band / PEQ)' if is_en else 'Equalizer (10 dải / PEQ)')

        if not ctrl.profile.enabled:
            self.lbl_audio_badge.setText('Raw Bypass' if is_en else 'Nguyên gốc (Bypass)')
            self.lbl_audio_badge.setProperty('tone', 'neutral')
        else:
            preset_lbl = self.preset_combo.currentText()
            st = ctrl.stream.status_info()
            sr = int(st.get('sample_rate') or 0) if st.get('active') else 0
            if st.get('active') and st.get('output_mode') == 'exclusive' and sr > 0:
                self.lbl_audio_badge.setText(f'{preset_lbl} · Exclusive {sr / 1000.0:g} kHz')
            elif ctrl.profile.output_mode == 'exclusive':
                self.lbl_audio_badge.setText(f'{preset_lbl} · DAC Exclusive')
            elif ctrl.profile.youtube_loudness:
                self.lbl_audio_badge.setText(preset_lbl if 'LUFS' in preset_lbl else f'{preset_lbl} · −14 LUFS')
            elif ctrl.profile.normalize:
                self.lbl_audio_badge.setText(
                    preset_lbl if 'LUFS' in preset_lbl else f'{preset_lbl} · {ctrl.target_lufs} LUFS'
                )
            else:
                self.lbl_audio_badge.setText(preset_lbl)
            self.lbl_audio_badge.setProperty('tone', 'good')
        self.lbl_audio_badge.style().unpolish(self.lbl_audio_badge)
        self.lbl_audio_badge.style().polish(self.lbl_audio_badge)

        spin = getattr(self.page, 'volume_percent', None)
        if spin is not None and self.volume_slider.value() != spin.value():
            self._on_volume_spin_changed(spin.value())
        self._sync_yt_audio_mode()
        self._sync_yt_ultra_lite()
        self._sync_audio_only_subtitles()
        translate_widget_tree(self.page.combo_model, get_language())
        if getattr(self, '_volume_hint_label', None) is not None:
            translate_widget_tree(self._volume_hint_label, get_language())
        self._refresh_provider_link()
        self._refresh_genius_state()
        self._sync_scroll_geometry()

    def eventFilter(self, watched, event):
        if watched is self.page and event.type() in (QEvent.Type.Show, QEvent.Type.Resize):
            self._adopt_volume_controls()
            if event.type() == QEvent.Type.Show:
                if hasattr(self.controller, 'ensure_wasapi_devices_synced'):
                    self.controller.ensure_wasapi_devices_synced()
                self.sync_from_controller()
                self.refresh_cache_summary(async_scan=True)
            self._sync_scroll_geometry()
        elif hasattr(self, 'scroll') and watched is self.scroll.viewport() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self._sync_scroll_geometry()
        return super().eventFilter(watched, event)


def install_settings_studio_view(controller) -> SettingsStudioView | None:
    """Install the commercial Settings Studio UI around an existing MainWindow.settings_page."""
    settings_page = getattr(getattr(controller, 'window', None), 'settings_page', None)
    if settings_page is None:
        return None
    return SettingsStudioView(controller)
