"""Isolated YouTube Online Studio page for BoTube.

Self-contained tab (zero mutations to offline Library, For You, SubtitleManager, or AudioStreamEngine):
- 2-ID scoped QSS (`#youtubeOnlineRoot ...`) with an Obsidian & Neutral Graphite surface elevation system
  and official Lucide vector icons so global `SHELL_STYLE` never overrides controls or cards.
- Collapsible Left Navigation Rail + single unified Command Search Bar + crisp topic chips.
- Large borderless 16:9 Home Grid with hover quick-actions & deterministic channel avatars.
- Cinema-grade 2-column Watch Page: 4K/2K/1080p video + 64-bit Hi-Fi WASAPI audio, custom-painted
  ambient artwork Audio-Only stage, 3-mode Subtitle control (Off / YouTube CC / AI BoTube),
  Chapters, Clickable Timestamps, clean Top Comments, and a full-height segmented Up Next / Queue panel.
- Streamlined Account & Windows DPAPI Cookie Vault dialog with live 1-click verification.
- 100% Bilingual VI/EN with clean worker/process lifecycle ownership.
"""
from __future__ import annotations

from collections import OrderedDict
import html
import logging
from pathlib import Path
import random
import re
import shutil
import tempfile
import time
from typing import Any, Callable
import weakref

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from control.worker_lifecycle import OwnedProcesses
from core.audio_profile import AudioProfile
from core.youtube_online_client import (
    COOKIE_VAULT_SENTINEL,
    OnlineChannelInfo,
    OnlineChapter,
    OnlineComment,
    OnlineSubtitleCue,
    OnlineSubtitleTrack,
    OnlineVideoItem,
    OnlineWatchInfo,
    ResolvedStream,
    TOPIC_CHIPS,
    YouTubeOnlineClient,
    YouTubeOnlineProfileStore,
    create_youtube_ai_worker,
    delete_cookie_vault,
    find_latest_downloads_cookie_file,
    format_seconds_mmss,
    has_active_cookie_source,
    has_cached_ai_subtitles,
    has_cookie_vault,
    import_cookies_into_vault,
    is_bo_ai_subtitle_available,
    launch_youtube_incognito_signin,
    load_cached_ai_subtitles,
    online_ai_sub_cache_dir,
    parse_duration_text,
    parse_youtube_input,
    save_cached_ai_subtitles,
    serialize_ai_segments_to_cues,
    trim_process_memory,
)
from core.youtube_online_player import OnlineVideoSurface, YouTubeOnlinePlaybackController
from subtitle.mode import SubtitleMode
from ui.i18n import get_language, register_language_listener, tr_pair, unregister_language_listener
from ui.icons import ACCENT, INK, MUTED, TEXT, button_icon, icon
from ui.subs_ui.subtitle_layer import SubtitleLayer
from ui.wheel_guard import install_wheel_guard

logger = logging.getLogger(__name__)

_RE_DESC_TS = re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b")


# Re-exported cohesive widgets, styles, and floating windows (100% backward-compatible imports)
from ui.pages.yt_widgets import (  # noqa: E402
    YOUTUBE_PAGE_STYLE,
    _AVATAR_PALETTES,
    _AmbientAudioStage,
    _CleanCheckBox,
    _CleanComboBox,
    _ClickSeekSlider,
    _CompactRelatedRow,
    _OnlineThumbnailLoader,
    _OnlineVideoCard,
    _StageHudOverlay,
    _StageSpinnerOverlay,
    _TaskWorker,
    _ThumbDecodeRunnable,
    _ThumbDecodeSignals,
    _ThumbProgressStrip,
    _avatar_palette,
    _elide_two_lines,
)
from ui.pages.yt_dialogs import (  # noqa: E402
    ACCOUNT_DIALOG_STYLE,
    _YouTubeAccountDialog,
    _YouTubeMiniPlayerWindow,
    _YouTubePillWindow,
)

# =====================================================================
# MAIN COMMERCIAL YOUTUBE ONLINE STUDIO PAGE
# =====================================================================

class YouTubeOnlinePage(QWidget):
    """Isolated YouTube Desktop Studio tab (zero mutations to BoTube's offline architecture)."""

    playback_starting = Signal()
    media_state_changed = Signal(str, str, bool)  # (title, artist, is_playing) for Windows SMTC / Bluetooth keys
    download_requested = Signal(str, str)  # (youtube_url, title)
    back_to_botube_requested = Signal()
    status_message = Signal(str)

    VIEW_HOME = 0
    VIEW_WATCH = 1
    VIEW_CHANNEL = 2
    VIEW_PLAYLIST = 3
    VIEW_LIBRARY = 4
    VIEW_FULLSCREEN = 5

    def __init__(
        self,
        *,
        profile_provider: Callable[[], AudioProfile] | None = None,
        audio_panel_opener: Callable[[QWidget], None] | None = None,
        sub_settings_opener: Callable[[], None] | None = None,
        sub_style_provider: Callable[[], dict[str, Any]] | None = None,
        on_before_exclusive: Callable[[], None] | None = None,
        on_after_exclusive: Callable[[], None] | None = None,
        profile_store: YouTubeOnlineProfileStore | None = None,
        client: YouTubeOnlineClient | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("youtubeOnlineRoot")
        self.setStyleSheet(YOUTUBE_PAGE_STYLE)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        self._audio_panel_opener = audio_panel_opener
        self._sub_settings_opener = sub_settings_opener
        self._sub_style_provider = sub_style_provider
        self._on_before_exclusive = on_before_exclusive
        self._on_after_exclusive = on_after_exclusive
        self._sub_style_cfg: dict[str, Any] = {}
        self.profile = profile_store or YouTubeOnlineProfileStore()
        self.client = client or YouTubeOnlineClient(profile_store=self.profile)
        self._thumbs = _OnlineThumbnailLoader(self)

        # Navigation & State
        self._initialized_feed = False
        self._nav_history: list[dict[str, Any]] = []
        self._nav_index = -1
        self._current_topic = "all"
        self._current_search_query = ""
        self._current_search_filter = "all"
        self._grid_items: list[OnlineVideoItem] = []

        # Watch & Queue State
        self._current_item: OnlineVideoItem | None = None
        self._current_watch: OnlineWatchInfo | None = None
        self._current_stream: ResolvedStream | None = None
        self._queue: list[OnlineVideoItem] = []
        self._queue_index = -1
        self._queue_title = ""
        self._shuffle_queue = False
        self._repeat_mode = False
        self._autoplay = bool(self.profile.get_pref("autoplay", True))
        self._preresolved_vid = ""
        self._desc_expanded = False
        self._cinema_mode = False
        self._is_fullscreen_stage = False
        self._pre_fs_was_maximized = False
        self._pre_pill_was_maximized = False
        self._is_pip_mode = False
        self._pip_window: _YouTubeMiniPlayerWindow | None = None
        self._is_pill_mode = False
        self._pill_window: _YouTubePillWindow | None = None
        self._bench_temp_dir: str | None = None
        self._pending_seek_target: int | None = None
        self._stream_recovery_vid = ""
        self._stream_recovery_resume_ms = 0
        self._stream_recovery_mono = 0.0
        self._pending_smart_resume_vid = ""
        self._pending_smart_resume_sec = 0.0
        self._last_resumed_sec = 0.0
        self._watch_progress_cache: dict[str, float] = {}
        self._home_next_token = ""
        self._home_next_endpoint = "search"
        self._home_loading_more = False
        self._comments_next_token = ""
        self._comments_loading_more = False
        self._comments_seen_ids: set[str] = set()
        self._resume_bar_timer = QTimer(self)
        self._resume_bar_timer.setSingleShot(True)
        self._resume_bar_timer.setInterval(6500)
        self._resume_bar_timer.timeout.connect(self._hide_resume_bar)
        self._active_lib_section = "playlists"
        self._pre_fs_view_idx = self.VIEW_WATCH
        self._last_seek_ms = 0
        self._user_dragging_seek = False
        self._active_channel: OnlineChannelInfo | None = None
        self._active_playlist_items: list[OnlineVideoItem] = []
        self._active_playlist_title = ""
        self._active_playlist_url = ""

        # Isolated In-Tab AI Subtitle Generation state (never touches offline SubtitleManager!)
        self._ai_cues: list[OnlineSubtitleCue] = []
        self._ai_cues_vid = ""
        self._ai_worker = None
        self._retiring_ai_workers: set[QThread] = set()
        self._ai_temp_dir: str | None = None
        self._ai_gen_vid = ""
        self._ai_gen_title = ""
        self._workspace_mode = "both"
        self._sub_style_initialized = False
        self._window_filter_host: QObject | None = None
        self._shutting_down = False
        self._yt_cookie_cache: dict[str, tuple[float, list[OnlineVideoItem]]] = {}
        # Pre-hydrate persisted account snapshots so Playlists/Liked/Watch Later/Subscriptions appear in 0ms on launch!
        if hasattr(self.profile, "get_account_snapshot"):
            stale_ts = -self._COOKIE_CACHE_TTL_SEC - 10.0
            for _sec in ("playlists", "liked", "watch_later", "subscriptions"):
                _snap = self.profile.get_account_snapshot(_sec)
                if _snap:
                    self._yt_cookie_cache[_sec] = (stale_ts, _snap)
        self._yt_cookie_loading: set[str] = set()
        self._yt_cookie_error: dict[str, str] = {}
        self._last_grid_layout_sig: tuple[tuple[str, ...], int, int] | None = None
        self._grid_pending_items: list[tuple[int, OnlineVideoItem]] = []
        self._grid_batch_cols = 4
        self._grid_batch_card_w = 300
        self._last_pos_label_text = ""
        self._last_sub_anchor_rect: QRect | None = None
        self._last_stage_target_h = 0
        self._pending_vol_save: float | None = None
        self._ultra_lite_mode: bool = bool(self.profile.get_pref("ultra_lite_mode", False))
        self._rail_anim: QVariantAnimation | None = None

        # Worker tracking with generation counters & full live-worker set for clean shutdown
        self._workers: dict[str, _TaskWorker] = {}
        self._live_workers: set[_TaskWorker] = set()
        self._gens: dict[str, int] = {}

        # Build UI & guard ComboBoxes/Sliders from accidental scroll-wheel changes
        self._build_ui()
        install_wheel_guard(self)

        # Dedicated Playback Engine (100% isolated from offline player!)
        self.player = YouTubeOnlinePlaybackController(
            self.video_widget,
            profile_provider=profile_provider,
            on_before_exclusive=on_before_exclusive,
            on_after_exclusive=on_after_exclusive,
            parent=self,
        )
        # Isolated BoTube SubtitleLayer for '✨ AI BoTube' mode (inherits 100% of BoTube Subtitle Studio!)
        self.yt_sub_layer = SubtitleLayer(initial_mode=SubtitleMode.EN_VI, parent=None)
        self.yt_sub_layer.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.yt_sub_layer.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.yt_sub_layer.enable_render = False
        self.yt_sub_layer.hide()
        if hasattr(self.yt_sub_layer, "_subtitle_effects"):
            self.yt_sub_layer._subtitle_effects.bind_position_provider(self.player.position_ms)

            class _YouTubeSubPlayerBridge(QObject):
                playbackStateChanged = Signal(object)
                playbackRateChanged = Signal(float)
                mediaStatusChanged = Signal(object)
                sourceChanged = Signal(object)

                def __init__(self_b, ctrl, parent_obj):
                    super().__init__(parent_obj)
                    self_b._ctrl = ctrl
                    self_b._buffering = False

                def playbackState(self_b):
                    from PySide6.QtMultimedia import QMediaPlayer
                    return (
                        QMediaPlayer.PlaybackState.PlayingState
                        if bool(getattr(self_b._ctrl, "is_playing", False))
                        else QMediaPlayer.PlaybackState.PausedState
                    )

                def mediaStatus(self_b):
                    from PySide6.QtMultimedia import QMediaPlayer
                    return (
                        QMediaPlayer.MediaStatus.BufferingMedia
                        if self_b._buffering
                        else QMediaPlayer.MediaStatus.BufferedMedia
                    )

                def playbackRate(self_b) -> float:
                    return max(0.25, float(getattr(self_b._ctrl, "_playback_rate", 1.0) or 1.0))

                def position(self_b) -> int:
                    return int(self_b._ctrl.position_ms())

                def notify_state(self_b, playing: bool) -> None:
                    from PySide6.QtMultimedia import QMediaPlayer
                    self_b.playbackStateChanged.emit(
                        QMediaPlayer.PlaybackState.PlayingState
                        if playing
                        else QMediaPlayer.PlaybackState.PausedState
                    )

                def notify_buffering(self_b, buffering: bool) -> None:
                    from PySide6.QtMultimedia import QMediaPlayer
                    b = bool(buffering)
                    if b == self_b._buffering:
                        return
                    self_b._buffering = b
                    self_b.mediaStatusChanged.emit(
                        QMediaPlayer.MediaStatus.BufferingMedia
                        if b
                        else QMediaPlayer.MediaStatus.BufferedMedia
                    )

                def notify_rate(self_b, rate: float) -> None:
                    self_b.playbackRateChanged.emit(max(0.25, float(rate or 1.0)))

                def notify_source(self_b, video_id: str = "") -> None:
                    self_b.sourceChanged.emit(str(video_id or ""))

            self._yt_sub_bridge = _YouTubeSubPlayerBridge(self.player, self)
            self.yt_sub_layer._subtitle_effects.bind_player(self._yt_sub_bridge)
        saved_vol = self._saved_volume_pref()
        saved_muted = bool(self.profile.get_pref("muted", False))
        self.player.set_volume(saved_vol)
        self.player.set_muted(saved_muted)
        self.player.set_audio_passthrough(bool(self.profile.get_pref("audio_passthrough", False)))
        self.player.set_ultra_lite_mode(self._ultra_lite_mode)
        self._thumbs.set_ultra_lite(self._ultra_lite_mode)
        self.seek_slider.set_ultra_lite(self._ultra_lite_mode)
        self.audio_stage.set_ultra_lite(self._ultra_lite_mode)
        self.player.playback_starting.connect(self.playback_starting.emit)
        self.player.state_changed.connect(self._on_player_state_changed)
        self.player.position_changed.connect(self._on_player_position_changed)
        self.player.track_ended.connect(self._on_track_ended)
        self.player.subtitle_text_changed.connect(self._on_subtitle_text_changed)
        self.player.audio_status_changed.connect(self._on_audio_status_changed)
        self.player.buffering_changed.connect(self._on_buffering_changed)
        self.player.error_occurred.connect(self._on_player_error)
        self.player.stream_recovery_needed.connect(self._on_stream_recovery_needed)

        # Debounced search autocomplete timer
        self._suggest_timer = QTimer(self)
        self._suggest_timer.setSingleShot(True)
        self._suggest_timer.setInterval(230)
        self._suggest_timer.timeout.connect(self._fetch_suggestions_async)

        # Debounced responsive grid relayout timer
        self._grid_resize_timer = QTimer(self)
        self._grid_resize_timer.setSingleShot(True)
        self._grid_resize_timer.setInterval(120)
        self._grid_resize_timer.timeout.connect(self._relayout_home_grid)

        self._channel_resize_timer = QTimer(self)
        self._channel_resize_timer.setSingleShot(True)
        self._channel_resize_timer.setInterval(80)
        self._channel_resize_timer.timeout.connect(lambda: self._reflow_channel_grid(force=False))
        self._channel_grid_layout_key: tuple[int, int, int] | None = None

        # Incremental smooth home-grid card inserter (prevents 40-card GUI freeze on weak CPUs!)
        self._grid_batch_timer = QTimer(self)
        self._grid_batch_timer.setSingleShot(True)
        self._grid_batch_timer.setInterval(12)
        self._grid_batch_timer.timeout.connect(self._drain_home_grid_batch)

        # Incremental related-list inserter (eliminates ~150ms GUI hitch right during video frame-1 decode!)
        self._related_pending_items: list[OnlineVideoItem] = []
        self._related_batch_timer = QTimer(self)
        self._related_batch_timer.setSingleShot(True)
        self._related_batch_timer.setInterval(24)
        self._related_batch_timer.timeout.connect(self._drain_related_batch)

        # Debounced volume persistence timer (zero disk thrash during slider drag!)
        self._vol_save_timer = QTimer(self)
        self._vol_save_timer.setSingleShot(True)
        self._vol_save_timer.setInterval(250)
        self._vol_save_timer.timeout.connect(self._flush_volume_pref)

        # Fullscreen auto-hide overlay controls timer (2.2s mouse inactivity)
        self._fs_hide_timer = QTimer(self)
        self._fs_hide_timer.setSingleShot(True)
        self._fs_hide_timer.setInterval(2200)
        self._fs_hide_timer.timeout.connect(self._hide_fs_controls_if_idle)

        # Clean 110ms seek coalescer (prevents overlapping TLS range aborts / H.264 packet corruption on rapid clicks!)
        self._seek_coalesce_timer = QTimer(self)
        self._seek_coalesce_timer.setSingleShot(True)
        self._seek_coalesce_timer.setInterval(120 if self._ultra_lite_mode else 110)
        self._seek_coalesce_timer.timeout.connect(self._flush_coalesced_seek)

        # Restore saved UI preferences & sync AI availability + BoTube Subtitle style
        self._sync_pref_controls()
        self.refresh_ai_availability()
        if callable(self._sub_style_provider):
            try:
                self.apply_subtitle_style(self._sub_style_provider())
            except Exception:
                pass

        # Register live VI/EN language updates
        register_language_listener(self.retranslate)
        self.retranslate(get_language())

    def _saved_volume_pref(self) -> float:
        """Read saved YouTube volume preserving exact 0.0 (0%) instead of resetting to 70%."""
        raw = self.profile.get_pref("volume", None)
        if raw is None:
            return 0.7
        try:
            v = float(raw)
            return max(0.0, min(1.0, v))
        except (TypeError, ValueError):
            return 0.7

    # =================================================================
    # UI CONSTRUCTION
    # =================================================================

    def _build_ui(self) -> None:
        self._rail_collapsed = False
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. COLLAPSIBLE LEFT NAVIGATION RAIL (reuses self.sub_nav so fullscreen hide/show stays seamless)
        self.sub_nav = QFrame()
        self.sub_nav.setObjectName("ytSubNav")
        self.sub_nav.setFixedWidth(214)
        rail_lay = QVBoxLayout(self.sub_nav)
        rail_lay.setContentsMargins(10, 12, 10, 12)
        rail_lay.setSpacing(4)

        # Brand Header inside Rail (Official YouTube Play Emblem + Wordmark + Subtle HI-FI Tag)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 2, 4, 8)
        brand_row.setSpacing(8)
        self._lbl_brand_icon = QLabel()
        self._lbl_brand_icon.setFixedSize(26, 20)
        self._lbl_brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_brand_icon.setPixmap(icon("youtube-play", TEXT).pixmap(QSize(24, 24)))
        self._lbl_brand_text = QLabel("YouTube")
        self._lbl_brand_text.setObjectName("ytBrandText")
        self._lbl_hifi_pill = QLabel("HI-FI")
        self._lbl_hifi_pill.setObjectName("ytHifiPill")
        self._lbl_hifi_pill.setFixedSize(38, 18)
        self._lbl_hifi_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_row.addWidget(self._lbl_brand_icon)
        brand_row.addWidget(self._lbl_brand_text)
        brand_row.addWidget(self._lbl_hifi_pill)
        brand_row.addStretch(1)
        rail_lay.addLayout(brand_row)

        # Back-to-BoTube / Online Sidebar Toggle button (distinct layout-grid icon avoids duplicate Home glyphs)
        self.btn_back_botube = QPushButton("BoTube")
        self.btn_back_botube.setObjectName("ytBackAppBtn")
        self.btn_back_botube.setFixedHeight(36)
        self.btn_back_botube.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_back_botube, "layout-grid", "BoTube", color=ACCENT, size=16, icon_only=False, set_tooltip=False)
        self.btn_back_botube.setToolTip("")
        self.btn_back_botube.clicked.connect(self.back_to_botube_requested.emit)
        rail_lay.addWidget(self.btn_back_botube)
        rail_lay.addSpacing(6)

        self._lbl_rail_discover = QLabel("KHÁM PHÁ")
        self._lbl_rail_discover.setObjectName("ytRailSection")
        rail_lay.addWidget(self._lbl_rail_discover)

        self.nav_buttons: dict[str, QPushButton] = {}
        self._nav_icon_map: dict[str, str] = {
            "home": "house",
            "music": "music",
            "subscriptions": "radio",
            "library": "list-music",
            "liked": "heart",
            "watch_later": "clock",
            "history": "history",
            "watch": "play",
        }
        for key in ("home", "music", "subscriptions"):
            btn = QPushButton()
            btn.setObjectName("ytNavTab")
            btn.setCheckable(True)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            button_icon(btn, self._nav_icon_map[key], key, color=MUTED, size=17, icon_only=False, set_tooltip=False)
            btn.setToolTip("")
            btn.clicked.connect(lambda _checked=False, k=key: self._on_subnav_clicked(k))
            self.nav_buttons[key] = btn
            rail_lay.addWidget(btn)

        div1 = QFrame()
        div1.setObjectName("ytRailDivider")
        rail_lay.addSpacing(4)
        rail_lay.addWidget(div1)
        rail_lay.addSpacing(2)

        self._lbl_rail_library = QLabel("THƯ VIỆN")
        self._lbl_rail_library.setObjectName("ytRailSection")
        rail_lay.addWidget(self._lbl_rail_library)

        for key in ("library", "liked", "watch_later", "history"):
            btn = QPushButton()
            btn.setObjectName("ytNavTab")
            btn.setCheckable(True)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            button_icon(btn, self._nav_icon_map[key], key, color=MUTED, size=17, icon_only=False, set_tooltip=False)
            btn.setToolTip("")
            btn.clicked.connect(lambda _checked=False, k=key: self._on_subnav_clicked(k))
            self.nav_buttons[key] = btn
            rail_lay.addWidget(btn)

        rail_lay.addSpacing(6)
        btn_watch = QPushButton()
        btn_watch.setObjectName("ytNavTabWatch")
        btn_watch.setCheckable(True)
        btn_watch.setFixedHeight(38)
        btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_watch, "play", "Now Watching", color=ACCENT, size=16, icon_only=False, set_tooltip=False)
        btn_watch.setToolTip("")
        btn_watch.clicked.connect(lambda _checked=False: self._on_subnav_clicked("watch"))
        btn_watch.hide()
        self.nav_buttons["watch"] = btn_watch
        rail_lay.addWidget(btn_watch)

        rail_lay.addStretch(1)

        div2 = QFrame()
        div2.setObjectName("ytRailDivider")
        rail_lay.addWidget(div2)
        rail_lay.addSpacing(6)

        # Pinned Account & DPAPI Vault Status Card at bottom of Rail
        self.btn_account = QPushButton()
        self.btn_account.setObjectName("ytAccountBtn")
        self.btn_account.setFixedHeight(40)
        self.btn_account.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_account.clicked.connect(self._open_account_dialog)
        rail_lay.addWidget(self.btn_account)

        root.addWidget(self.sub_nav)

        # 2. MAIN WORKSPACE COLUMN (Single Clean Top Command Bar + View Stack + Mini-Bar)
        main_col = QWidget()
        main_lay = QVBoxLayout(main_col)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        self.top_bar = QFrame()
        self.top_bar.setObjectName("ytTopBar")
        self.top_bar.setFixedHeight(60)
        top_lay = QHBoxLayout(self.top_bar)
        top_lay.setContentsMargins(16, 10, 16, 10)
        top_lay.setSpacing(8)

        self.btn_toggle_rail = QPushButton()
        self.btn_toggle_rail.setObjectName("ytIconBtn")
        self.btn_toggle_rail.setFixedSize(36, 36)
        self.btn_toggle_rail.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_toggle_rail, "panel-left", tr_pair("Thu gọn / Mở thanh điều hướng", "Toggle navigation rail"), color=MUTED, size=18)
        self.btn_toggle_rail.clicked.connect(self._toggle_rail_collapsed)

        self.btn_back = QPushButton()
        self.btn_back.setObjectName("ytIconBtn")
        self.btn_back.setFixedSize(34, 34)
        self.btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_back, "arrow-left", "Back", color=TEXT, size=17)
        self.btn_back.setEnabled(False)
        self.btn_back.clicked.connect(self._go_back)

        self.btn_forward = QPushButton()
        self.btn_forward.setObjectName("ytIconBtn")
        self.btn_forward.setFixedSize(34, 34)
        self.btn_forward.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_forward, "arrow-right", "Forward", color=TEXT, size=17)
        self.btn_forward.setEnabled(False)
        self.btn_forward.clicked.connect(self._go_forward)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setObjectName("ytIconBtn")
        self.btn_refresh.setFixedSize(34, 34)
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_refresh, "refresh-cw", "Refresh", color=TEXT, size=15)
        self.btn_refresh.clicked.connect(self._refresh_current_view)

        # Unified Centered Command Search Pill
        self.search_shell = QFrame()
        self.search_shell.setObjectName("ytSearchShell")
        self.search_shell.setFixedHeight(40)
        self.search_shell.setMinimumWidth(160)
        self.search_shell.setMaximumWidth(560)
        self.search_shell.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        s_lay = QHBoxLayout(self.search_shell)
        s_lay.setContentsMargins(0, 0, 0, 0)
        s_lay.setSpacing(0)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("ytSearchInput")
        self.search_input.setFixedHeight(38)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.returnPressed.connect(self._on_search_submitted)
        self.search_input.textEdited.connect(self._on_search_text_edited)
        self.search_input.installEventFilter(self)

        self.btn_search = QPushButton()
        self.btn_search.setObjectName("ytSearchBtn")
        self.btn_search.setFixedSize(46, 38)
        self.btn_search.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_search, "search", "Search", color=TEXT, size=16)
        self.btn_search.clicked.connect(self._on_search_submitted)

        s_lay.addWidget(self.search_input, 1)
        s_lay.addWidget(self.btn_search)

        self.lbl_busy = QLabel("")
        self.lbl_busy.setStyleSheet("color: #77E0BE; font-size: 12px; font-weight: 600; padding: 0 4px;")

        # Clean Restrained Right Studio Utilities (Uniform 36px height, 100% Lucide vector icons)
        self.btn_ultra_lite = QPushButton()
        self.btn_ultra_lite.setObjectName("ytLiteToggle")
        self.btn_ultra_lite.setCheckable(True)
        self.btn_ultra_lite.setFixedHeight(36)
        self.btn_ultra_lite.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_ultra_lite.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ultra_lite.toggled.connect(self._on_ultra_lite_btn_toggled)

        self.btn_audio_mode = QPushButton()
        self.btn_audio_mode.setObjectName("ytAudioToggle")
        self.btn_audio_mode.setCheckable(True)
        self.btn_audio_mode.setFixedHeight(36)
        self.btn_audio_mode.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_audio_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_audio_mode.toggled.connect(self._on_audio_only_toggled)

        self.btn_top_audio_fx = QPushButton()
        self.btn_top_audio_fx.setObjectName("ytToolBtn")
        self.btn_top_audio_fx.setFixedHeight(36)
        self.btn_top_audio_fx.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_top_audio_fx.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_top_audio_fx, "sliders-horizontal", "Audio Studio", color=ACCENT, size=16, icon_only=False)
        self.btn_top_audio_fx.clicked.connect(lambda: self._open_audio_studio(self.btn_top_audio_fx))

        self.btn_top_pill = QPushButton()
        self.btn_top_pill.setObjectName("ytToolBtn")
        self.btn_top_pill.setFixedHeight(36)
        self.btn_top_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_top_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_top_pill, "disc-3", "Dynamic Island Pill", color=MUTED, size=16, icon_only=False)
        self.btn_top_pill.clicked.connect(self.toggle_pill_mode)

        top_lay.addWidget(self.btn_toggle_rail)
        top_lay.addWidget(self.btn_back)
        top_lay.addWidget(self.btn_forward)
        top_lay.addWidget(self.btn_refresh)
        top_lay.addStretch(1)
        top_lay.addWidget(self.search_shell, 5)
        top_lay.addStretch(1)
        top_lay.addWidget(self.lbl_busy)
        top_lay.addWidget(self.btn_ultra_lite)
        top_lay.addWidget(self.btn_audio_mode)
        top_lay.addWidget(self.btn_top_audio_fx)
        top_lay.addWidget(self.btn_top_pill)
        main_lay.addWidget(self.top_bar)

        # 3. MAIN VIEW STACK
        self.stack = QStackedWidget()
        self._build_home_view()       # index 0
        self._build_watch_view()      # index 1
        self._build_channel_view()    # index 2
        self._build_playlist_view()   # index 3
        self._build_library_view()    # index 4
        self._build_fullscreen_view() # index 5 (True 100% Edge-to-Edge Video Fullscreen!)
        main_lay.addWidget(self.stack, 1)

        # 4. PERSISTENT IN-TAB MINI PLAYER BAR (when browsing while audio/video plays)
        self._build_mini_bar()
        main_lay.addWidget(self.mini_bar)
        root.addWidget(main_col, 1)

        # 5. FLOATING AUTOCOMPLETE POPUP
        self.suggest_popup = QListWidget(self)
        self.suggest_popup.setObjectName("ytSuggestPopup")
        self.suggest_popup.setWindowFlags(Qt.WindowType.SubWindow)
        self.suggest_popup.hide()
        self.suggest_popup.itemClicked.connect(self._on_suggestion_clicked)

    def _apply_rail_compact(self, compact: bool, *, animate: bool = True) -> None:
        self._rail_collapsed = bool(compact)
        target_w = 64 if compact else 214
        self._lbl_brand_text.setVisible(not compact)
        self._lbl_hifi_pill.setVisible(not compact)
        self._lbl_rail_discover.setVisible(not compact)
        self._lbl_rail_library.setVisible(not compact)
        self.retranslate(get_language())

        if self._rail_anim is not None and self._rail_anim.state() == QVariantAnimation.State.Running:
            self._rail_anim.stop()

        cur_w = self.sub_nav.width() if self.sub_nav.width() > 0 else target_w
        use_anim = bool(animate and not self._ultra_lite_mode and self.isVisible() and cur_w != target_w)
        if use_anim:
            anim = QVariantAnimation(self)
            anim.setDuration(180)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.setStartValue(cur_w)
            anim.setEndValue(target_w)
            anim.valueChanged.connect(lambda v: self.sub_nav.setFixedWidth(int(v)))

            def _on_done() -> None:
                self.sub_nav.setFixedWidth(target_w)
                self._finish_rail_layout_sync()

            anim.finished.connect(_on_done)
            self._rail_anim = anim
            anim.start()
        else:
            self.sub_nav.setFixedWidth(target_w)
            self._finish_rail_layout_sync()

    def _finish_rail_layout_sync(self) -> None:
        if getattr(self, "_shutting_down", False):
            return
        if self.stack.currentIndex() == self.VIEW_HOME and self._grid_items:
            self._grid_resize_timer.start()
        elif self.stack.currentIndex() == self.VIEW_WATCH:
            QTimer.singleShot(0, self, self._sync_stage_frame_geometry)

    def _toggle_rail_collapsed(self) -> None:
        nxt = not bool(getattr(self, "_rail_collapsed", False))
        self._rail_user_pref_collapsed = nxt
        self._apply_rail_compact(nxt)

    def _build_home_view(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(22, 14, 22, 8)
        lay.setSpacing(14)

        # Topic Chips Row (Crisp soft-square YouTube 2026 pills)
        self.chips_scroll = QScrollArea()
        self.chips_scroll.setFixedHeight(40)
        self.chips_scroll.setWidgetResizable(True)
        self.chips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        chips_host = QWidget()
        chips_host.setObjectName("ytScrollHost")
        self.chips_layout = QHBoxLayout(chips_host)
        self.chips_layout.setContentsMargins(0, 2, 0, 2)
        self.chips_layout.setSpacing(8)
        self.topic_buttons: dict[str, QPushButton] = {}
        for key, vi_lbl, _en_lbl, _q in TOPIC_CHIPS:
            btn = QPushButton(vi_lbl.replace("&", "&&"))
            btn.setObjectName("ytChipBtn")
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.setFixedHeight(34)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._select_topic(k))
            self.topic_buttons[key] = btn
            self.chips_layout.addWidget(btn)
        self.chips_layout.addStretch(1)
        self.chips_scroll.setWidget(chips_host)
        lay.addWidget(self.chips_scroll)

        # Search filter bar (shown only during active search)
        self.search_filter_bar = QWidget()
        sf_lay = QHBoxLayout(self.search_filter_bar)
        sf_lay.setContentsMargins(0, 2, 0, 2)
        sf_lay.setSpacing(8)
        self.lbl_search_heading = QLabel("")
        self.lbl_search_heading.setStyleSheet("font-size: 16px; font-weight: 700; color: #F4F5F7;")
        sf_lay.addWidget(self.lbl_search_heading)
        sf_lay.addSpacing(8)
        self.filter_buttons: dict[str, QPushButton] = {}
        for fkey in ("all", "videos", "playlists", "channels", "live"):
            fb = QPushButton()
            fb.setObjectName("ytChipBtn")
            fb.setCheckable(True)
            fb.setChecked(fkey == "all")
            fb.setFixedHeight(32)
            fb.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            fb.setCursor(Qt.CursorShape.PointingHandCursor)
            fb.clicked.connect(lambda _c=False, k=fkey: self._select_search_filter(k))
            self.filter_buttons[fkey] = fb
            sf_lay.addWidget(fb)
        sf_lay.addStretch(1)
        self.search_filter_bar.hide()
        lay.addWidget(self.search_filter_bar)

        # Responsive Fluid 16:9 Borderless Grid Scroll Area + Bottom Load More button
        self.home_scroll = QScrollArea()
        self.home_scroll.setWidgetResizable(True)
        self.home_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        home_scroll_wrap = QWidget()
        home_scroll_wrap.setObjectName("ytScrollHost")
        home_scroll_lay = QVBoxLayout(home_scroll_wrap)
        home_scroll_lay.setContentsMargins(0, 0, 0, 18)
        home_scroll_lay.setSpacing(14)

        self.home_grid_host = QWidget()
        self.home_grid_host.setObjectName("ytScrollHost")
        self.home_grid = QGridLayout(self.home_grid_host)
        self.home_grid.setContentsMargins(0, 4, 4, 8)
        self.home_grid.setHorizontalSpacing(18)
        self.home_grid.setVerticalSpacing(22)
        self.home_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        home_scroll_lay.addWidget(self.home_grid_host)

        lm_home_row = QHBoxLayout()
        lm_home_row.addStretch(1)
        self.btn_load_more_home = QPushButton(tr_pair("Tải thêm video", "Load more videos"))
        self.btn_load_more_home.setObjectName("ytLoadMoreBtn")
        self.btn_load_more_home.setFixedHeight(36)
        self.btn_load_more_home.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_load_more_home.clicked.connect(self._load_more_home_items)
        self.btn_load_more_home.hide()
        lm_home_row.addWidget(self.btn_load_more_home)
        lm_home_row.addStretch(1)
        home_scroll_lay.addLayout(lm_home_row)
        home_scroll_lay.addStretch(1)

        self.home_scroll.setWidget(home_scroll_wrap)
        self.home_scroll.verticalScrollBar().valueChanged.connect(self._on_home_scroll_changed)
        lay.addWidget(self.home_scroll, 1)

        self.stack.addWidget(page)

    def _build_watch_view(self) -> None:
        page = QWidget()
        outer = QHBoxLayout(page)
        outer.setContentsMargins(16, 12, 16, 10)
        outer.setSpacing(16)

        # LEFT COLUMN (Scrollable Watch Stage + Controls + Metadata + Description + Comments)
        self.watch_left_scroll = QScrollArea()
        self.watch_left_scroll.setWidgetResizable(True)
        self.watch_left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_host = QWidget()
        left_host.setObjectName("ytScrollHost")
        left_lay = QVBoxLayout(left_host)
        left_lay.setContentsMargins(0, 0, 6, 24)
        left_lay.setSpacing(10)
        self._watch_left_lay = left_lay

        # Locked Generous 16:9 Stage (Video + Audio-Only Art + Floating Subtitle Overlay + Buffering Pill)
        self.stage_frame = QFrame()
        self.stage_frame.setObjectName("ytStageFrame")
        self.stage_frame.setFixedHeight(480)
        self.stage_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        stage_grid = QGridLayout(self.stage_frame)
        stage_grid.setContentsMargins(0, 0, 0, 0)

        self.stage_stack = QStackedWidget()
        self.video_widget = OnlineVideoSurface()
        self.video_widget.clicked.connect(self.toggle_play_pause)
        self.video_widget.double_clicked.connect(self._toggle_fullscreen_stage)
        self.stage_stack.addWidget(self.video_widget)

        # Audio-Only Hi-Fi Ambient Artwork Stage (Spotify / Apple Music radial glow)
        self.audio_stage = _AmbientAudioStage()
        self.lbl_audio_art = self.audio_stage.lbl_audio_art
        self.lbl_audio_title = self.audio_stage.lbl_audio_title
        self.lbl_audio_artist = self.audio_stage.lbl_audio_artist
        self.stage_stack.addWidget(self.audio_stage)

        stage_grid.addWidget(self.stage_stack, 0, 0)

        # Floating YouTube CC Overlay (transparent frameless Tool window so it composites crisply over GPU video!)
        self.lbl_sub_overlay = QLabel("")
        self.lbl_sub_overlay.setObjectName("ytSubOverlay")
        self.lbl_sub_overlay.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.lbl_sub_overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.lbl_sub_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.lbl_sub_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_sub_overlay.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.lbl_sub_overlay.setStyleSheet(
            "QLabel { background: rgba(8, 11, 17, 232); color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 0.12); "
            "border-radius: 9px; padding: 7px 16px; font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; "
            "font-size: 16px; font-weight: 700; }"
        )
        self.lbl_sub_overlay.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_sub_overlay.setWordWrap(True)
        self.lbl_sub_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub_overlay.hide()

        # YouTube-style smooth centered circular loading spinner (visible in BOTH Watch & Fullscreen!)
        self.stage_spinner = _StageSpinnerOverlay(None)
        self.stage_spinner.set_ultra_lite(self._ultra_lite_mode)
        self._stage_loading_active = False

        # Translucent centered HUD pill for Seek / Volume / Hotkey visual feedback
        self.stage_hud = _StageHudOverlay(None)
        self.stage_hud.set_ultra_lite(self._ultra_lite_mode)

        self.watch_left_scroll.verticalScrollBar().valueChanged.connect(self.sync_floating_overlays)
        left_lay.addWidget(self.stage_frame)

        # Commercial Player Controls Bar (Compact fixed 84px height — never bloats vertically in Fullscreen!)
        ctrl_box = QFrame()
        self.ctrl_box = ctrl_box
        ctrl_box.setObjectName("ytWatchControls")
        ctrl_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        ctrl_box.setFixedHeight(84)
        ctrl_lay = QVBoxLayout(ctrl_box)
        ctrl_lay.setContentsMargins(12, 7, 12, 8)
        ctrl_lay.setSpacing(6)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self.lbl_pos_time = QLabel("0:00")
        self.lbl_pos_time.setFixedWidth(44)
        self.lbl_pos_time.setStyleSheet("color: #DCE6F2; font-size: 12px; font-family: Consolas;")
        self.seek_slider = _ClickSeekSlider()
        self.seek_slider.setRange(0, 0)
        self.seek_slider.drag_preview.connect(self._on_seek_drag_preview)
        self.seek_slider.seek_requested.connect(self._on_seek_requested)
        self.lbl_dur_time = QLabel("0:00")
        self.lbl_dur_time.setFixedWidth(44)
        self.lbl_dur_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_dur_time.setStyleSheet("color: #9AAABC; font-size: 12px; font-family: Consolas;")
        seek_row.addWidget(self.lbl_pos_time)
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.lbl_dur_time)
        ctrl_lay.addLayout(seek_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("ytIconBtn")
        self.btn_prev.setFixedSize(34, 34)
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_prev, "skip-back", "Previous", color=TEXT, size=17)
        self.btn_prev.clicked.connect(self.play_previous)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("ytPlayCircle")
        self.btn_play.setFixedSize(40, 40)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_play, "play", "Play / Pause", color=INK, size=18)
        self.btn_play.clicked.connect(self.toggle_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("ytIconBtn")
        self.btn_next.setFixedSize(34, 34)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_next, "skip-forward", "Next", color=TEXT, size=17)
        self.btn_next.clicked.connect(lambda *_a: self.play_next(force_related=True))

        self.btn_mute = QPushButton()
        self.btn_mute.setObjectName("ytIconBtn")
        self.btn_mute.setFixedSize(32, 32)
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_mute, "volume-2", "Mute", color=TEXT, size=16)
        self.btn_mute.clicked.connect(self._toggle_mute)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setObjectName("ytVolSlider")
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(int(round(self._saved_volume_pref() * 100)))
        self.vol_slider.setFixedWidth(58)
        self.vol_slider.valueChanged.connect(self._on_volume_changed)
        self.vol_slider.sliderReleased.connect(self._flush_volume_pref)

        # 3-Mode Subtitle Selector (Off / YouTube CC / AI BoTube controlled by BoTube Subtitle Studio!)
        self.combo_sub_mode = _CleanComboBox()
        self.combo_sub_mode.setObjectName("ytCombo")
        self.combo_sub_mode.setProperty("_i18n_safe_combo", True)
        self.combo_sub_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_sub_mode.addItem("Sub: Tắt", "off")
        self.combo_sub_mode.addItem("YouTube CC", "youtube_cc")
        self.combo_sub_mode.addItem("AI BoTube", "ai_botube")
        self.combo_sub_mode.currentIndexChanged.connect(self._on_sub_mode_changed)

        self.combo_sub_lang = _CleanComboBox()
        self.combo_sub_lang.setObjectName("ytCombo")
        self.combo_sub_lang.setProperty("_i18n_skip_combo", True)
        self.combo_sub_lang.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_sub_lang.setMaximumWidth(164)
        self.combo_sub_lang.hide()
        self.combo_sub_lang.currentIndexChanged.connect(self._on_sub_lang_changed)

        self.btn_sub_style = QPushButton()
        self.btn_sub_style.setObjectName("ytIconBtn")
        self.btn_sub_style.setFixedSize(28, 28)
        self.btn_sub_style.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_sub_style, "captions", tr_pair("Cài đặt giao diện Phụ đề BoTube", "BoTube Subtitle Style Settings"), color=ACCENT, size=15)
        self.btn_sub_style.clicked.connect(self._open_sub_settings)
        self.btn_sub_style.hide()

        # Quality Selector (Audio Hi-Fi + 4K/2K/1080p/720p/480p/360p — defaults to 1080p HD!)
        self.combo_quality = _CleanComboBox()
        self.combo_quality.setObjectName("ytCombo")
        self.combo_quality.setProperty("_i18n_safe_combo", True)
        self.combo_quality.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_quality.addItem("Audio Hi-Fi", "audio_only")
        self.combo_quality.addItem("1080p HD", "1080p")
        self.combo_quality.addItem("720p HD", "720p")
        self.combo_quality.setCurrentIndex(1)
        self.combo_quality.currentIndexChanged.connect(self._on_quality_changed)

        # Speed Selector
        self.combo_speed = _CleanComboBox()
        self.combo_speed.setObjectName("ytCombo")
        self.combo_speed.setProperty("_i18n_skip_combo", True)
        self.combo_speed.setFixedWidth(74)
        for sp in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0):
            self.combo_speed.addItem(f"{sp:g}x", sp)
        self.combo_speed.setCurrentIndex(2)
        self.combo_speed.currentIndexChanged.connect(self._on_speed_changed)

        self.btn_ctrl_audio_fx = QPushButton()
        self.btn_ctrl_audio_fx.setObjectName("ytIconBtn")
        self.btn_ctrl_audio_fx.setFixedSize(28, 28)
        self.btn_ctrl_audio_fx.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_ctrl_audio_fx, "sliders-horizontal", "Audio Studio (EQ / DAC)", color=ACCENT, size=15)
        self.btn_ctrl_audio_fx.clicked.connect(lambda: self._open_audio_studio(self.btn_ctrl_audio_fx))

        self.btn_pip_mini = QPushButton()
        self.btn_pip_mini.setObjectName("ytIconBtn")
        self.btn_pip_mini.setFixedSize(28, 28)
        self.btn_pip_mini.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_pip_mini, "picture-in-picture-2", tr_pair("Chế độ Mini-Player nổi", "Floating Mini-Player"), color=TEXT, size=15)
        self.btn_pip_mini.clicked.connect(self.toggle_mini_player)

        self.btn_cinema = QPushButton()
        self.btn_cinema.setObjectName("ytIconBtn")
        self.btn_cinema.setFixedSize(28, 28)
        self.btn_cinema.setCheckable(True)
        self.btn_cinema.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_cinema, "tv", "Cinema Mode", color=TEXT, size=15)
        self.btn_cinema.toggled.connect(self._toggle_cinema_mode)

        self.btn_fs = QPushButton()
        self.btn_fs.setObjectName("ytIconBtn")
        self.btn_fs.setFixedSize(28, 28)
        self.btn_fs.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_fs, "maximize", "Fullscreen", color=TEXT, size=15)
        self.btn_fs.clicked.connect(self._toggle_fullscreen_stage)

        btn_row.addWidget(self.btn_prev)
        btn_row.addWidget(self.btn_play)
        btn_row.addWidget(self.btn_next)
        btn_row.addSpacing(2)
        btn_row.addWidget(self.btn_mute)
        btn_row.addWidget(self.vol_slider)
        btn_row.addStretch(1)
        btn_row.addWidget(self.combo_sub_mode)
        btn_row.addWidget(self.combo_sub_lang)
        btn_row.addWidget(self.btn_sub_style)
        btn_row.addWidget(self.combo_quality)
        btn_row.addWidget(self.combo_speed)
        btn_row.addWidget(self.btn_ctrl_audio_fx)
        btn_row.addWidget(self.btn_pip_mini)
        btn_row.addWidget(self.btn_cinema)
        btn_row.addWidget(self.btn_fs)
        ctrl_lay.addLayout(btn_row)
        left_lay.addWidget(ctrl_box)

        # Optional Resume Suggestion Bar (ONLY for long 15m+ videos when manually opened — playback ALWAYS starts at 0:00!)
        self.resume_bar = QFrame()
        self.resume_bar.setObjectName("ytResumeBar")
        rb_lay = QHBoxLayout(self.resume_bar)
        rb_lay.setContentsMargins(12, 6, 10, 6)
        rb_lay.setSpacing(10)
        self._lbl_resume_ico = QLabel()
        self._lbl_resume_ico.setFixedSize(16, 16)
        self._lbl_resume_ico.setPixmap(icon("history", ACCENT).pixmap(QSize(15, 15)))
        self.lbl_resume_text = QLabel("")
        self.lbl_resume_text.setObjectName("ytResumeText")
        self.btn_resume_restart = QPushButton(tr_pair("Tiếp tục xem", "Resume"))
        self.btn_resume_restart.setObjectName("ytResumeResetBtn")
        self.btn_resume_restart.setFixedHeight(26)
        self.btn_resume_restart.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_resume_restart.clicked.connect(self._jump_to_saved_resume_position)
        self.btn_resume_dismiss = QPushButton()
        self.btn_resume_dismiss.setObjectName("ytIconBtn")
        self.btn_resume_dismiss.setFixedSize(26, 26)
        self.btn_resume_dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_resume_dismiss, "x", tr_pair("Đóng", "Dismiss"), color=MUTED, size=14)
        self.btn_resume_dismiss.clicked.connect(self._hide_resume_bar)
        rb_lay.addWidget(self._lbl_resume_ico)
        rb_lay.addWidget(self.lbl_resume_text, 1)
        rb_lay.addWidget(self.btn_resume_restart)
        rb_lay.addWidget(self.btn_resume_dismiss)
        self.resume_bar.hide()
        left_lay.addWidget(self.resume_bar)

        # Inline Isolated AI Subtitle Progress Strip (hidden when idle)
        self.ai_sub_bar = QFrame()
        self.ai_sub_bar.setObjectName("ytAiProgressBar")
        ai_lay = QHBoxLayout(self.ai_sub_bar)
        ai_lay.setContentsMargins(12, 6, 12, 6)
        ai_lay.setSpacing(10)
        self.lbl_ai_status = QLabel("")
        self.lbl_ai_status.setStyleSheet("color: #8DE7CA; font-size: 12px; font-weight: 600;")
        self.ai_progress = QProgressBar()
        self.ai_progress.setRange(0, 100)
        self.ai_progress.setFixedHeight(8)
        self.ai_progress.setFixedWidth(140)
        self.ai_progress.setTextVisible(False)
        self.ai_progress.setStyleSheet(
            "QProgressBar { background: #1B2D36; border: none; border-radius: 4px; }"
            "QProgressBar::chunk { background: #77E0BE; border-radius: 4px; }"
        )
        self.btn_ai_cancel = QPushButton("✕")
        self.btn_ai_cancel.setObjectName("ytIconBtn")
        self.btn_ai_cancel.setFixedSize(26, 26)
        self.btn_ai_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_cancel.clicked.connect(self._cancel_ai_subtitle_job)
        ai_lay.addWidget(self.lbl_ai_status, 1)
        ai_lay.addWidget(self.ai_progress)
        ai_lay.addWidget(self.btn_ai_cancel)
        self.ai_sub_bar.hide()
        left_lay.addWidget(self.ai_sub_bar)

        # Title + Buffering Pill + Active Hi-Fi Audio Status Badge (clean stacked layout so long titles never clip badges!)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 2, 0, 2)
        title_col.setSpacing(6)
        self.lbl_watch_title = QLabel("")
        self.lbl_watch_title.setWordWrap(True)
        self.lbl_watch_title.setStyleSheet("color: #F7F8FA; font-size: 19px; font-weight: 800; letter-spacing: -0.2px;")
        title_col.addWidget(self.lbl_watch_title)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(8)
        self.lbl_audio_badge = QLabel("Hi-Fi 64-bit · Ready")
        self.lbl_audio_badge.setObjectName("ytAudioBadge")
        self.lbl_audio_badge.setFixedHeight(26)
        self.lbl_audio_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_audio_badge.setToolTip(tr_pair("Bấm để mở BoTube Audio Studio (WASAPI Exclusive / EQ / DAC)", "Click to open BoTube Audio Studio (WASAPI Exclusive / EQ / DAC)"))
        self.lbl_audio_badge.installEventFilter(self)
        self.lbl_audio_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.lbl_buffering = QLabel("")
        self.lbl_buffering.setObjectName("ytBufferingPill")
        self.lbl_buffering.setFixedHeight(26)
        self.lbl_buffering.hide()
        badge_row.addWidget(self.lbl_audio_badge)
        badge_row.addWidget(self.lbl_buffering)
        badge_row.addStretch(1)
        title_col.addLayout(badge_row)
        left_lay.addLayout(title_col)

        # Channel Row + Unified Lucide-Icon Action Pills
        action_row = QHBoxLayout()
        action_row.setSpacing(5)

        self.lbl_ch_avatar = QLabel()
        self.lbl_ch_avatar.setFixedSize(40, 40)
        self.lbl_ch_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_ch_avatar.setStyleSheet("background: #1B322C; border-radius: 20px; color: #7AE5C4; font-size: 14px; font-weight: 800;")
        action_row.addWidget(self.lbl_ch_avatar)

        ch_col = QVBoxLayout()
        ch_col.setSpacing(1)
        self.btn_watch_channel = QPushButton("")
        self.btn_watch_channel.setObjectName("ytWatchChanBtn")
        self.btn_watch_channel.setMaximumWidth(185)
        self.btn_watch_channel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_watch_channel.clicked.connect(self._open_current_channel)
        self.lbl_watch_subs = QLabel("")
        self.lbl_watch_subs.setStyleSheet("color: #8D94A5; font-size: 12px;")
        ch_col.addWidget(self.btn_watch_channel)
        ch_col.addWidget(self.lbl_watch_subs)
        action_row.addLayout(ch_col)

        self.btn_subscribe = QPushButton()
        self.btn_subscribe.setObjectName("ytSubscribeBtn")
        self.btn_subscribe.setCheckable(True)
        self.btn_subscribe.setFixedHeight(34)
        self.btn_subscribe.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_subscribe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_subscribe.clicked.connect(self._toggle_subscribe_current)
        action_row.addSpacing(4)
        action_row.addWidget(self.btn_subscribe)
        action_row.addStretch(1)

        self.btn_like = QPushButton()
        self.btn_like.setObjectName("ytActionPill")
        self.btn_like.setCheckable(True)
        self.btn_like.setFixedHeight(34)
        self.btn_like.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_like.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_like.clicked.connect(self._toggle_like_current)

        self.btn_watch_later = QPushButton()
        self.btn_watch_later.setObjectName("ytActionPill")
        self.btn_watch_later.setCheckable(True)
        self.btn_watch_later.setFixedHeight(34)
        self.btn_watch_later.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_watch_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_watch_later.clicked.connect(self._toggle_watch_later_current)

        self.btn_save_pl = QPushButton()
        self.btn_save_pl.setObjectName("ytActionPill")
        self.btn_save_pl.setFixedHeight(34)
        self.btn_save_pl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_save_pl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save_pl.clicked.connect(self._open_save_playlist_menu)

        self.btn_ai_sub_gen = QPushButton()
        self.btn_ai_sub_gen.setObjectName("ytActionPill")
        self.btn_ai_sub_gen.setFixedHeight(34)
        self.btn_ai_sub_gen.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_ai_sub_gen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_sub_gen.clicked.connect(self._on_ai_sub_btn_clicked)

        self.btn_dl_video = QPushButton()
        self.btn_dl_video.setObjectName("ytDownloadPill")
        self.btn_dl_video.setFixedHeight(34)
        self.btn_dl_video.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_dl_video.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dl_video.clicked.connect(self._download_current_video)

        self.btn_copy_link = QPushButton()
        self.btn_copy_link.setObjectName("ytActionPill")
        self.btn_copy_link.setFixedHeight(34)
        self.btn_copy_link.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_copy_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_link.clicked.connect(self._copy_current_link)

        for b in (self.btn_like, self.btn_watch_later, self.btn_save_pl, self.btn_ai_sub_gen, self.btn_dl_video, self.btn_copy_link):
            action_row.addWidget(b)
        left_lay.addLayout(action_row)

        # Chapters Strip (hidden when video has no chapters)
        self.chapters_wrap = QFrame()
        self.chapters_wrap.setObjectName("ytPanel")
        ch_lay = QVBoxLayout(self.chapters_wrap)
        ch_lay.setContentsMargins(14, 10, 14, 10)
        ch_lay.setSpacing(6)
        self.lbl_chapters_hdr = QLabel()
        self.lbl_chapters_hdr.setStyleSheet("color: #98EED3; font-size: 12px; font-weight: 700;")
        ch_lay.addWidget(self.lbl_chapters_hdr)
        self.chapters_scroll = QScrollArea()
        self.chapters_scroll.setFixedHeight(36)
        self.chapters_scroll.setWidgetResizable(True)
        self.chapters_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chapters_row_host = QWidget()
        self.chapters_row_host.setObjectName("ytScrollHost")
        self.chapters_row = QHBoxLayout(self.chapters_row_host)
        self.chapters_row.setContentsMargins(0, 0, 0, 0)
        self.chapters_row.setSpacing(6)
        self.chapters_scroll.setWidget(self.chapters_row_host)
        ch_lay.addWidget(self.chapters_scroll)
        self.chapters_wrap.hide()
        left_lay.addWidget(self.chapters_wrap)

        # Collapsible Description Box with Clickable Timestamps
        self.desc_box = QFrame()
        self.desc_box.setObjectName("ytPanel")
        desc_lay = QVBoxLayout(self.desc_box)
        desc_lay.setContentsMargins(14, 12, 14, 10)
        desc_lay.setSpacing(6)
        self.lbl_watch_stats = QLabel("")
        self.lbl_watch_stats.setStyleSheet("color: #E3ECF7; font-size: 13px; font-weight: 700;")
        self.desc_browser = QTextBrowser()
        self.desc_browser.setOpenLinks(False)
        self.desc_browser.anchorClicked.connect(self._on_desc_link_clicked)
        self.desc_browser.setMaximumHeight(82)
        self.desc_browser.setStyleSheet(
            "QTextBrowser { background: transparent; border: none; color: #C2D0E0; font-size: 12px; }"
        )
        self.btn_toggle_desc = QPushButton()
        self.btn_toggle_desc.setObjectName("ytDescToggle")
        self.btn_toggle_desc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_desc.clicked.connect(self._toggle_description)
        desc_lay.addWidget(self.lbl_watch_stats)
        desc_lay.addWidget(self.desc_browser)
        desc_lay.addWidget(self.btn_toggle_desc)
        left_lay.addWidget(self.desc_box)

        # Comments Section (Clean cards, zero nested label borders!)
        self.comments_box = QFrame()
        self.comments_box.setObjectName("ytPanel")
        c_lay = QVBoxLayout(self.comments_box)
        c_lay.setContentsMargins(14, 12, 14, 14)
        c_lay.setSpacing(10)
        c_hdr = QHBoxLayout()
        self.lbl_comments_hdr = QLabel()
        self.lbl_comments_hdr.setStyleSheet("color: #EDF3FA; font-size: 14px; font-weight: 700;")
        self.btn_load_comments = QPushButton()
        self.btn_load_comments.setObjectName("ytActionPill")
        self.btn_load_comments.setFixedHeight(30)
        self.btn_load_comments.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_load_comments.clicked.connect(self._load_comments_async)
        c_hdr.addWidget(self.lbl_comments_hdr)
        c_hdr.addStretch(1)
        c_hdr.addWidget(self.btn_load_comments)
        c_lay.addLayout(c_hdr)
        self.comments_list_lay = QVBoxLayout()
        self.comments_list_lay.setSpacing(8)
        c_lay.addLayout(self.comments_list_lay)
        lm_c_row = QHBoxLayout()
        lm_c_row.addStretch(1)
        self.btn_load_more_comments = QPushButton(tr_pair("Xem thêm bình luận", "Load more comments"))
        self.btn_load_more_comments.setObjectName("ytLoadMoreBtn")
        self.btn_load_more_comments.setFixedHeight(34)
        self.btn_load_more_comments.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_load_more_comments.clicked.connect(self._load_more_comments_async)
        self.btn_load_more_comments.hide()
        lm_c_row.addWidget(self.btn_load_more_comments)
        lm_c_row.addStretch(1)
        c_lay.addLayout(lm_c_row)
        left_lay.addWidget(self.comments_box)
        left_lay.addStretch(1)

        self.watch_left_scroll.setWidget(left_host)
        outer.addWidget(self.watch_left_scroll, 7)

        # RIGHT COLUMN (Open Borderless Rail separated by subtle 1px hairline — zero box-in-box clutter!)
        self.watch_right_panel = QFrame()
        self.watch_right_panel.setObjectName("ytRightRail")
        self.watch_right_panel.setMinimumWidth(332)
        self.watch_right_panel.setMaximumWidth(392)
        right_lay = QVBoxLayout(self.watch_right_panel)
        right_lay.setContentsMargins(14, 4, 4, 8)
        right_lay.setSpacing(10)

        seg_wrap = QFrame()
        seg_wrap.setObjectName("ytRightSegWrap")
        seg_wrap.setFixedHeight(38)
        seg_lay = QHBoxLayout(seg_wrap)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(3)

        self.btn_right_tab_related = QPushButton()
        self.btn_right_tab_related.setObjectName("ytRightSegBtn")
        self.btn_right_tab_related.setCheckable(True)
        self.btn_right_tab_related.setChecked(True)
        self.btn_right_tab_related.setFixedHeight(30)
        self.btn_right_tab_related.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_tab_related.clicked.connect(lambda: self._set_right_tab("related"))

        self.btn_right_tab_queue = QPushButton()
        self.btn_right_tab_queue.setObjectName("ytRightSegBtn")
        self.btn_right_tab_queue.setCheckable(True)
        self.btn_right_tab_queue.setFixedHeight(30)
        self.btn_right_tab_queue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_tab_queue.clicked.connect(lambda: self._set_right_tab("queue"))

        seg_lay.addWidget(self.btn_right_tab_related, 1)
        seg_lay.addWidget(self.btn_right_tab_queue, 1)
        right_lay.addWidget(seg_wrap)

        self.right_stack = QStackedWidget()

        # Tab 0: Full-Height Related / Up Next
        rel_frame = QWidget()
        rf_lay = QVBoxLayout(rel_frame)
        rf_lay.setContentsMargins(0, 2, 0, 0)
        rf_lay.setSpacing(6)
        self.lbl_related_hdr = QLabel()
        self.lbl_related_hdr.setStyleSheet("color: #9DA3B2; font-size: 12px; font-weight: 600;")
        self.lbl_related_hdr.hide()
        rf_lay.addWidget(self.lbl_related_hdr)
        self.related_scroll = QScrollArea()
        self.related_scroll.setWidgetResizable(True)
        self.related_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.related_host = QWidget()
        self.related_host.setObjectName("ytScrollHost")
        self.related_lay = QVBoxLayout(self.related_host)
        self.related_lay.setContentsMargins(0, 0, 2, 0)
        self.related_lay.setSpacing(6)
        self.related_lay.addStretch(1)
        self.related_scroll.setWidget(self.related_host)
        rf_lay.addWidget(self.related_scroll, 1)
        self.right_stack.addWidget(rel_frame)

        # Tab 1: Full-Height Queue / Auto-Mix Panel
        self.queue_frame = QWidget()
        qf_lay = QVBoxLayout(self.queue_frame)
        qf_lay.setContentsMargins(0, 2, 0, 0)
        qf_lay.setSpacing(8)

        qh = QHBoxLayout()
        qh.setSpacing(6)
        self.lbl_queue_title = QLabel()
        self.lbl_queue_title.setStyleSheet("color: #F4F5F7; font-size: 13px; font-weight: 700;")
        self.btn_autoplay = QPushButton()
        self.btn_autoplay.setObjectName("ytChipBtn")
        self.btn_autoplay.setCheckable(True)
        self.btn_autoplay.setChecked(self._autoplay)
        self.btn_autoplay.setFixedHeight(28)
        self.btn_autoplay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_autoplay.toggled.connect(self._on_autoplay_toggled)
        qh.addWidget(self.lbl_queue_title, 1)
        qh.addWidget(self.btn_autoplay)
        qf_lay.addLayout(qh)

        q_ctrl = QHBoxLayout()
        q_ctrl.setSpacing(6)
        self.btn_q_shuffle = QPushButton()
        self.btn_q_shuffle.setObjectName("ytIconBtn")
        self.btn_q_shuffle.setCheckable(True)
        self.btn_q_shuffle.setFixedSize(32, 32)
        self.btn_q_shuffle.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_q_shuffle, "shuffle", "Shuffle", color=MUTED, size=15)
        self.btn_q_shuffle.toggled.connect(self._on_shuffle_toggled)

        self.btn_q_repeat = QPushButton()
        self.btn_q_repeat.setObjectName("ytIconBtn")
        self.btn_q_repeat.setCheckable(True)
        self.btn_q_repeat.setFixedSize(32, 32)
        self.btn_q_repeat.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_q_repeat, "repeat", "Repeat", color=MUTED, size=15)
        self.btn_q_repeat.toggled.connect(self._on_repeat_toggled)

        self.btn_start_mix = QPushButton()
        self.btn_start_mix.setObjectName("ytChipBtn")
        self.btn_start_mix.setFixedHeight(30)
        self.btn_start_mix.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start_mix.clicked.connect(self._start_radio_mix)

        q_ctrl.addWidget(self.btn_q_shuffle)
        q_ctrl.addWidget(self.btn_q_repeat)
        q_ctrl.addWidget(self.btn_start_mix)
        q_ctrl.addStretch(1)
        qf_lay.addLayout(q_ctrl)

        self.queue_scroll = QScrollArea()
        self.queue_scroll.setWidgetResizable(True)
        self.queue_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue_host = QWidget()
        self.queue_host.setObjectName("ytScrollHost")
        self.queue_lay = QVBoxLayout(self.queue_host)
        self.queue_lay.setContentsMargins(0, 0, 2, 0)
        self.queue_lay.setSpacing(5)
        self.queue_lay.addStretch(1)
        self.queue_scroll.setWidget(self.queue_host)
        qf_lay.addWidget(self.queue_scroll, 1)
        self.right_stack.addWidget(self.queue_frame)

        right_lay.addWidget(self.right_stack, 1)
        outer.addWidget(self.watch_right_panel, 3)
        self.stack.addWidget(page)

    def _set_right_tab(self, which: str) -> None:
        is_q = which == "queue"
        self.btn_right_tab_related.setChecked(not is_q)
        self.btn_right_tab_queue.setChecked(is_q)
        self.right_stack.setCurrentIndex(1 if is_q else 0)

    def _build_channel_view(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(12)

        hdr = QFrame()
        hdr.setObjectName("ytPanel")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(14)
        self.lbl_chan_page_avatar = QLabel()
        self.lbl_chan_page_avatar.setFixedSize(68, 68)
        self.lbl_chan_page_avatar.setStyleSheet("background: #1C2636; border-radius: 34px;")
        hl.addWidget(self.lbl_chan_page_avatar)

        ch_info = QVBoxLayout()
        ch_info.setSpacing(4)
        self.lbl_chan_page_name = QLabel("")
        self.lbl_chan_page_name.setStyleSheet("color: #EDF3FA; font-size: 20px; font-weight: 700;")
        self.lbl_chan_page_meta = QLabel("")
        self.lbl_chan_page_meta.setStyleSheet("color: #9AAABC; font-size: 12px;")
        ch_info.addWidget(self.lbl_chan_page_name)
        ch_info.addWidget(self.lbl_chan_page_meta)
        hl.addLayout(ch_info, 1)

        self.btn_chan_page_sub = QPushButton()
        self.btn_chan_page_sub.setObjectName("ytSubscribeBtn")
        self.btn_chan_page_sub.setCheckable(True)
        self.btn_chan_page_sub.setFixedHeight(36)
        self.btn_chan_page_sub.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_chan_page_sub.clicked.connect(self._toggle_subscribe_channel_page)
        hl.addWidget(self.btn_chan_page_sub)
        lay.addWidget(hdr)

        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)
        self.btn_chan_videos = QPushButton()
        self.btn_chan_videos.setObjectName("ytChipBtn")
        self.btn_chan_videos.setCheckable(True)
        self.btn_chan_videos.setChecked(True)
        self.btn_chan_videos.setFixedHeight(30)
        self.btn_chan_videos.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_chan_videos.clicked.connect(lambda: self._switch_channel_tab("videos"))
        self.btn_chan_playlists = QPushButton()
        self.btn_chan_playlists.setObjectName("ytChipBtn")
        self.btn_chan_playlists.setCheckable(True)
        self.btn_chan_playlists.setFixedHeight(30)
        self.btn_chan_playlists.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_chan_playlists.clicked.connect(lambda: self._switch_channel_tab("playlists"))
        tab_row.addWidget(self.btn_chan_videos)
        tab_row.addWidget(self.btn_chan_playlists)
        tab_row.addStretch(1)
        lay.addLayout(tab_row)

        self.channel_scroll = QScrollArea()
        self.channel_scroll.setWidgetResizable(True)
        self.channel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.channel_grid_host = QWidget()
        self.channel_grid_host.setObjectName("ytScrollHost")
        self.channel_grid = QGridLayout(self.channel_grid_host)
        self.channel_grid.setSpacing(14)
        self.channel_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.channel_scroll.setWidget(self.channel_grid_host)
        lay.addWidget(self.channel_scroll, 1)

        self.stack.addWidget(page)

    def _build_playlist_view(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(12)

        hdr = QFrame()
        hdr.setObjectName("ytPanel")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(10)
        col = QVBoxLayout()
        self.lbl_pl_page_title = QLabel("")
        self.lbl_pl_page_title.setStyleSheet("color: #EDF3FA; font-size: 19px; font-weight: 700;")
        self.lbl_pl_page_meta = QLabel("")
        self.lbl_pl_page_meta.setWordWrap(True)
        self.lbl_pl_page_meta.setStyleSheet("color: #9AAABC; font-size: 12px;")
        col.addWidget(self.lbl_pl_page_title)
        col.addWidget(self.lbl_pl_page_meta)
        hl.addLayout(col, 1)

        self.btn_pl_connect_cookie = QPushButton()
        self.btn_pl_connect_cookie.setObjectName("ytPrimaryPill")
        self.btn_pl_connect_cookie.setFixedHeight(34)
        self.btn_pl_connect_cookie.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pl_connect_cookie.clicked.connect(self._open_account_dialog)
        self.btn_pl_connect_cookie.hide()
        hl.addWidget(self.btn_pl_connect_cookie)

        self.btn_pl_play_all = QPushButton()
        self.btn_pl_play_all.setObjectName("ytPrimaryPill")
        self.btn_pl_play_all.setFixedHeight(34)
        self.btn_pl_play_all.clicked.connect(lambda: self._play_active_playlist(shuffle=False))
        self.btn_pl_shuffle = QPushButton()
        self.btn_pl_shuffle.setObjectName("ytActionPill")
        self.btn_pl_shuffle.setFixedHeight(34)
        self.btn_pl_shuffle.clicked.connect(lambda: self._play_active_playlist(shuffle=True))
        self.btn_pl_pin = QPushButton()
        self.btn_pl_pin.setObjectName("ytActionPill")
        self.btn_pl_pin.setFixedHeight(34)
        self.btn_pl_pin.clicked.connect(self._pin_active_playlist)
        for b in (self.btn_pl_play_all, self.btn_pl_shuffle, self.btn_pl_pin):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            hl.addWidget(b)
        lay.addWidget(hdr)

        self.pl_scroll = QScrollArea()
        self.pl_scroll.setWidgetResizable(True)
        self.pl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pl_list_host = QWidget()
        self.pl_list_host.setObjectName("ytScrollHost")
        self.pl_list_lay = QVBoxLayout(self.pl_list_host)
        self.pl_list_lay.setSpacing(6)
        self.pl_list_lay.addStretch(1)
        self.pl_scroll.setWidget(self.pl_list_host)
        lay.addWidget(self.pl_scroll, 1)

        self.stack.addWidget(page)

    def _build_library_view(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.lib_tab_btns: dict[str, QPushButton] = {}
        for k in ("playlists", "watch_later", "liked", "history", "subscriptions"):
            b = QPushButton()
            b.setObjectName("ytChipBtn")
            b.setCheckable(True)
            b.setChecked(k == "playlists")
            b.setFixedHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, key=k: self._render_library_section(key))
            self.lib_tab_btns[k] = b
            top.addWidget(b)
        top.addStretch(1)

        self.btn_lib_import_pl = QPushButton()
        self.btn_lib_import_pl.setObjectName("ytPrimaryPill")
        self.btn_lib_import_pl.setFixedHeight(32)
        self.btn_lib_import_pl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_import_pl.clicked.connect(self._prompt_import_playlist_url)
        self.btn_lib_new_pl = QPushButton()
        self.btn_lib_new_pl.setObjectName("ytActionPill")
        self.btn_lib_new_pl.setFixedHeight(32)
        self.btn_lib_new_pl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_new_pl.clicked.connect(self._prompt_new_playlist)
        self.btn_lib_clear_hist = QPushButton()
        self.btn_lib_clear_hist.setObjectName("ytActionPill")
        self.btn_lib_clear_hist.setFixedHeight(32)
        self.btn_lib_clear_hist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_clear_hist.clicked.connect(self._clear_online_history)
        self.btn_lib_clear_hist.hide()

        self.btn_lib_play_all = QPushButton()
        self.btn_lib_play_all.setObjectName("ytPrimaryPill")
        self.btn_lib_play_all.setFixedHeight(32)
        self.btn_lib_play_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_play_all.clicked.connect(lambda: self._play_active_lib_section(shuffle=False))
        self.btn_lib_play_all.hide()

        self.btn_lib_shuffle = QPushButton()
        self.btn_lib_shuffle.setObjectName("ytActionPill")
        self.btn_lib_shuffle.setFixedHeight(32)
        self.btn_lib_shuffle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_shuffle.clicked.connect(lambda: self._play_active_lib_section(shuffle=True))
        self.btn_lib_shuffle.hide()

        self.btn_lib_sync_yt_liked = QPushButton()
        self.btn_lib_sync_yt_liked.setObjectName("ytActionPill")
        self.btn_lib_sync_yt_liked.setFixedHeight(32)
        self.btn_lib_sync_yt_liked.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lib_sync_yt_liked.clicked.connect(self._refresh_active_cookie_section)
        self.btn_lib_sync_yt_liked.hide()

        top.addWidget(self.btn_lib_import_pl)
        top.addWidget(self.btn_lib_new_pl)
        top.addWidget(self.btn_lib_play_all)
        top.addWidget(self.btn_lib_shuffle)
        top.addWidget(self.btn_lib_sync_yt_liked)
        top.addWidget(self.btn_lib_clear_hist)
        lay.addLayout(top)

        self.lib_scroll = QScrollArea()
        self.lib_scroll.setWidgetResizable(True)
        self.lib_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lib_host = QWidget()
        self.lib_host.setObjectName("ytScrollHost")
        self.lib_lay = QVBoxLayout(self.lib_host)
        self.lib_lay.setSpacing(8)
        self.lib_lay.addStretch(1)
        self.lib_scroll.setWidget(self.lib_host)
        lay.addWidget(self.lib_scroll, 1)

        self.stack.addWidget(page)

    def _build_fullscreen_view(self) -> None:
        """Dedicated 100% Edge-to-Edge GPU Video Fullscreen Canvas with auto-hiding cinema control bar."""
        fs_page = QWidget()
        fs_page.setObjectName("ytFullscreenPage")
        fs_page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        fs_page.setMouseTracking(True)
        fs_page.installEventFilter(self)
        self.fullscreen_page = fs_page
        self.fullscreen_lay = QVBoxLayout(fs_page)
        self.fullscreen_lay.setContentsMargins(0, 0, 0, 0)
        self.fullscreen_lay.setSpacing(0)
        self.stack.addWidget(fs_page)

    def _build_mini_bar(self) -> None:
        self.mini_bar = QFrame()
        self.mini_bar.setObjectName("ytMiniBar")
        self.mini_bar.setFixedHeight(64)
        lay = QHBoxLayout(self.mini_bar)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(12)

        self.lbl_mini_thumb = QLabel()
        self.lbl_mini_thumb.setFixedSize(80, 45)
        self.lbl_mini_thumb.setStyleSheet("background: #141C27; border-radius: 6px;")
        lay.addWidget(self.lbl_mini_thumb)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.lbl_mini_title = QLabel("")
        self.lbl_mini_title.setStyleSheet("color: #F2F6FC; font-size: 13px; font-weight: 700;")
        self.lbl_mini_sub = QLabel("")
        self.lbl_mini_sub.setStyleSheet("color: #8DE7CA; font-size: 11px;")
        info.addWidget(self.lbl_mini_title)
        info.addWidget(self.lbl_mini_sub)
        lay.addLayout(info, 1)

        self.btn_mini_prev = QPushButton()
        self.btn_mini_prev.setObjectName("ytIconBtn")
        self.btn_mini_prev.setFixedSize(34, 34)
        self.btn_mini_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_mini_prev, "skip-back", "Previous", color=TEXT, size=16)
        self.btn_mini_prev.clicked.connect(self.play_previous)

        self.btn_mini_play = QPushButton()
        self.btn_mini_play.setObjectName("ytPlayCircle")
        self.btn_mini_play.setFixedSize(38, 38)
        self.btn_mini_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_mini_play, "play", "Play/Pause", color=INK, size=17)
        self.btn_mini_play.clicked.connect(self.toggle_play_pause)

        self.btn_mini_next = QPushButton()
        self.btn_mini_next.setObjectName("ytIconBtn")
        self.btn_mini_next.setFixedSize(34, 34)
        self.btn_mini_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_mini_next, "skip-forward", "Next", color=TEXT, size=16)
        self.btn_mini_next.clicked.connect(lambda *_a: self.play_next(force_related=True))

        self.btn_mini_open = QPushButton()
        self.btn_mini_open.setObjectName("ytPrimaryPill")
        self.btn_mini_open.setFixedHeight(34)
        self.btn_mini_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_open.clicked.connect(lambda: self._show_view(self.VIEW_WATCH))

        lay.addWidget(self.btn_mini_prev)
        lay.addWidget(self.btn_mini_play)
        lay.addWidget(self.btn_mini_next)
        lay.addSpacing(4)
        lay.addWidget(self.btn_mini_open)
        self.mini_bar.hide()

    # =================================================================
    # BILINGUAL I18N (100% VI/EN COVERAGE)
    # =================================================================

    def minimumSizeHint(self) -> QSize:
        # Keep MainWindow free to shrink to its original 1100x750 / compact 760px widths!
        return QSize(320, 240)

    def set_workspace_mode(self, mode: str) -> None:
        self._workspace_mode = str(mode or "both").strip().lower()
        self.retranslate(get_language())

    def retranslate(self, lang: str | None = None) -> None:
        lg = lang or get_language()
        compact = bool(getattr(self, "_rail_collapsed", False))
        self.search_input.setPlaceholderText(
            tr_pair("Tìm kiếm YouTube, bài hát, nghệ sĩ hoặc dán link...", "Search YouTube, songs, artists, or paste URL...", lg)
        )
        if getattr(self, "_workspace_mode", "both") == "online":
            back_txt = tr_pair("Menu", "Menu", lg)
            self.btn_back_botube.setText("" if compact else f"  {back_txt}")
            self.btn_back_botube.setAccessibleName(tr_pair("Mở thanh bên (YouTube · Tải về · Cài đặt)", "Toggle sidebar (YouTube · Downloads · Settings)", lg))
            self.btn_back_botube.setToolTip("")
        else:
            self.btn_back_botube.setText("" if compact else "  BoTube")
            self.btn_back_botube.setAccessibleName(tr_pair("Quay về Thư viện Offline BoTube", "Return to BoTube Offline Library", lg))
            self.btn_back_botube.setToolTip("")

        self._lbl_rail_discover.setText(tr_pair("KHÁM PHÁ", "DISCOVER", lg))
        self._lbl_rail_library.setText(tr_pair("THƯ VIỆN", "LIBRARY", lg))

        self.btn_top_pill.setText(tr_pair(" Viên thuốc", " Pill", lg))
        self.btn_top_pill.setToolTip(tr_pair("Chế độ Viên thuốc (Dynamic Island) độc quyền BoTube", "BoTube Signature Dynamic Island Pill Mode", lg))
        self.btn_top_audio_fx.setText(tr_pair(" Âm thanh", " Audio EQ", lg))
        self.btn_top_audio_fx.setToolTip(tr_pair("Chỉnh Âm thanh Hi-Fi, EQ & DAC BoTube", "BoTube Hi-Fi Audio Studio, EQ & DAC", lg))

        is_lite = bool(getattr(self, "_ultra_lite_mode", False))
        lite_lbl = tr_pair(" Siêu nhẹ", " Ultra-Lite", lg)
        button_icon(
            self.btn_ultra_lite,
            "zap",
            lite_lbl.strip(),
            color=ACCENT if is_lite else MUTED,
            size=15,
            icon_only=False,
        )
        self.btn_ultra_lite.setText(lite_lbl)
        self.btn_ultra_lite.setToolTip(
            tr_pair(
                "Chế độ Siêu nhẹ cho máy yếu / đời cũ (1 tích): bỏ bộ lọc DSP, ưu tiên H.264 720p đơn luồng, tắt hiệu ứng động, giảm tối đa RAM & CPU trên YouTube (không ảnh hưởng BoTube Offline).",
                "Ultra-Lite Mode for Older / Low-End PCs (1-click): bypasses DSP, prefers single-stream H.264 ≤720p, disables animations, and minimizes YouTube RAM & CPU (BoTube Offline stays untouched).",
                lg,
            )
        )

        is_audio = self.btn_audio_mode.isChecked()
        audio_lbl = tr_pair(" Chỉ nghe Nhạc", " Audio Only", lg) if is_audio else tr_pair(" Video + Hi-Fi", " Video + Hi-Fi", lg)
        button_icon(
            self.btn_audio_mode,
            "headphones" if is_audio else "video",
            audio_lbl.strip(),
            color=ACCENT if is_audio else TEXT,
            size=15,
            icon_only=False,
        )
        self.btn_audio_mode.setText(audio_lbl)

        has_ck = self._has_cookie_connected()
        acc_lbl = (
            tr_pair("Tài khoản YouTube", "YouTube Connected", lg)
            if has_ck
            else tr_pair("Kết nối Tài khoản", "Connect Account", lg)
        )
        button_icon(
            self.btn_account,
            "shield-check" if has_ck else "user",
            acc_lbl,
            color=ACCENT if has_ck else MUTED,
            size=16,
            icon_only=False,
            set_tooltip=False,
        )
        self.btn_account.setText("" if compact else f"  {acc_lbl}")
        self.btn_account.setProperty("connected", "true" if has_ck else "false")
        self.btn_account.style().unpolish(self.btn_account)
        self.btn_account.style().polish(self.btn_account)
        self.btn_account.setToolTip("")

        nav_labels = {
            "home": tr_pair("Trang chủ", "Home", lg),
            "music": tr_pair("Âm nhạc", "Music", lg),
            "subscriptions": tr_pair("Kênh đăng ký", "Subscriptions", lg),
            "library": tr_pair("Playlist", "Playlists", lg),
            "history": tr_pair("Lịch sử", "History", lg),
            "watch_later": tr_pair("Xem sau", "Watch Later", lg),
            "liked": tr_pair("Đã thích", "Liked", lg),
            "watch": tr_pair("Đang xem", "Now Watching", lg),
        }
        for k, txt in nav_labels.items():
            b = self.nav_buttons[k]
            ico_name = self._nav_icon_map.get(k, "house")
            ico_color = ACCENT if (k == "watch" or b.isChecked()) else MUTED
            button_icon(b, ico_name, txt, color=ico_color, size=17, icon_only=False, set_tooltip=False)
            b.setText("" if compact else f"  {txt}")
            b.setToolTip("")

        for key, vi_l, en_l, _q in TOPIC_CHIPS:
            if key in self.topic_buttons:
                self.topic_buttons[key].setText(tr_pair(vi_l, en_l, lg).replace("&", "&&"))

        flt_labels = {
            "all": tr_pair("Tất cả", "All", lg),
            "videos": tr_pair("Video", "Videos", lg),
            "playlists": tr_pair("Danh sách phát", "Playlists", lg),
            "channels": tr_pair("Kênh", "Channels", lg),
            "live": tr_pair("Trực tiếp", "Live", lg),
        }
        for k, txt in flt_labels.items():
            self.filter_buttons[k].setText(txt)

        # Watch controls (3 clean subtitle options: Off / YouTube CC / AI BoTube — zero emoji clutter)
        self.combo_sub_mode.setItemText(0, tr_pair("Sub: Tắt", "Sub: Off", lg))
        self.combo_sub_mode.setItemText(1, tr_pair("YouTube CC", "YouTube CC", lg))
        has_ai = bool(self._current_item and has_cached_ai_subtitles(self._current_item.video_id))
        ai_ok, _ai_reason = is_bo_ai_subtitle_available(self.profile)
        suffix_off = tr_pair(" (Tắt AI)", " (AI Off)", lg) if not ai_ok else ""
        self.combo_sub_mode.setItemText(
            2,
            tr_pair("AI BoTube (Đã lưu)" if has_ai else "AI BoTube", "BoTube AI (Saved)" if has_ai else "BoTube AI", lg) + suffix_off,
        )

        regen_lbl = tr_pair(" Tạo lại Sub", " Regen Sub", lg)
        button_icon(self.btn_ai_sub_gen, "sparkles", regen_lbl.strip(), color=ACCENT if ai_ok else MUTED, size=15, icon_only=False)
        self.btn_ai_sub_gen.setText(regen_lbl)
        self.btn_ai_sub_gen.setToolTip(
            tr_pair(
                "Tạo lại phụ đề AI Whisper cho video này (tự tải nền audio, lưu cache & xóa file tạm)"
                if ai_ok
                else "AI Whisper đang tắt hoặc chưa được cài trong Cài đặt BoTube",
                "Regenerate Whisper AI subtitles for this video (temp audio auto-deleted)"
                if ai_ok
                else "Whisper AI is disabled or not installed in BoTube Settings",
                lg,
            )
        )

        is_liked = self.btn_like.isChecked()
        like_lbl = tr_pair(" Đã thích", " Liked", lg) if is_liked else tr_pair(" Thích", " Like", lg)
        if hasattr(self, "btn_resume_restart"):
            button_icon(self.btn_resume_dismiss, "x", tr_pair("Đóng", "Dismiss"), color=MUTED, size=14)
            if not self.resume_bar.isHidden() and self._last_resumed_sec > 0:
                mmss = format_seconds_mmss(self._last_resumed_sec)
                self.lbl_resume_text.setText(
                    tr_pair(f"Đã xem dở tại {mmss}", f"Last watched at {mmss}", lg)
                )
                self.btn_resume_restart.setText(tr_pair(f"Tiếp tục từ {mmss}", f"Resume from {mmss}", lg))
            else:
                self.btn_resume_restart.setText(tr_pair("Tiếp tục xem", "Resume", lg))
        button_icon(self.btn_like, "heart-filled" if is_liked else "heart", like_lbl.strip(), color="#FF6B8B" if is_liked else TEXT, size=15, icon_only=False)
        self.btn_like.setText(like_lbl)

        is_wl = self.btn_watch_later.isChecked()
        wl_lbl = tr_pair(" Đã lưu", " Saved", lg) if is_wl else tr_pair(" Xem sau", " Later", lg)
        button_icon(self.btn_watch_later, "check" if is_wl else "clock", wl_lbl.strip(), color=ACCENT if is_wl else TEXT, size=15, icon_only=False)
        self.btn_watch_later.setText(wl_lbl)

        save_lbl = tr_pair(" Lưu", " Save", lg)
        button_icon(self.btn_save_pl, "bookmark-plus", save_lbl.strip(), color=TEXT, size=15, icon_only=False)
        self.btn_save_pl.setText(save_lbl)

        dl_lbl = tr_pair(" Tải về", " Download", lg)
        button_icon(self.btn_dl_video, "download", dl_lbl.strip(), color=ACCENT, size=15, icon_only=False)
        self.btn_dl_video.setText(dl_lbl)

        link_lbl = tr_pair(" Link", " Copy", lg)
        button_icon(self.btn_copy_link, "link-2", link_lbl.strip(), color=TEXT, size=15, icon_only=False)
        self.btn_copy_link.setText(link_lbl)
        self._refresh_subscribe_button_text(lg)

        self.lbl_chapters_hdr.setText(tr_pair("Phân đoạn (Chapters)", "Chapters", lg))
        self.btn_toggle_desc.setText(
            tr_pair("Thu gọn mô tả", "Show less", lg) if self._desc_expanded else tr_pair("Xem thêm mô tả", "Show more", lg)
        )
        self.lbl_comments_hdr.setText(tr_pair("Bình luận nổi bật", "Top Comments", lg))
        self.btn_load_comments.setText(tr_pair("Làm mới", "Refresh", lg))
        if hasattr(self, "btn_load_more_home"):
            self.btn_load_more_home.setText(
                tr_pair("Đang tải thêm…", "Loading more…", lg)
                if self._home_loading_more
                else tr_pair("Tải thêm video", "Load more videos", lg)
            )
        if hasattr(self, "btn_load_more_comments"):
            self.btn_load_more_comments.setText(
                tr_pair("Đang tải thêm…", "Loading more…", lg)
                if self._comments_loading_more
                else tr_pair("Xem thêm bình luận", "Load more comments", lg)
            )
        self.btn_autoplay.setText(tr_pair("Tự động phát", "Auto-Play", lg))
        mix_lbl = tr_pair(" Mix Radio", " Radio Mix", lg)
        button_icon(self.btn_start_mix, "radio", mix_lbl.strip(), color=ACCENT, size=14, icon_only=False)
        self.btn_start_mix.setText(mix_lbl)
        self.lbl_related_hdr.setText(tr_pair("Đề xuất tiếp theo", "Up Next", lg))
        self.btn_right_tab_related.setText(tr_pair("Đề xuất tiếp theo", "Up Next", lg))
        self._update_queue_header_text(lg)

        # Channel, Playlist, Library, Mini-bar
        self.btn_chan_videos.setText(tr_pair("Video", "Videos", lg))
        self.btn_chan_playlists.setText(tr_pair("Danh sách phát", "Playlists", lg))
        ck_lbl = tr_pair(" Kết nối Cookie / Tài khoản", " Connect Cookies / Account", lg)
        button_icon(self.btn_pl_connect_cookie, "key-round", ck_lbl.strip(), color=INK, size=15, icon_only=False)
        self.btn_pl_connect_cookie.setText(ck_lbl)

        play_all_lbl = tr_pair(" Phát tất cả", " Play All", lg)
        button_icon(self.btn_pl_play_all, "play", play_all_lbl.strip(), color=INK, size=14, icon_only=False)
        self.btn_pl_play_all.setText(play_all_lbl)
        shuf_lbl = tr_pair(" Trộn bài", " Shuffle", lg)
        button_icon(self.btn_pl_shuffle, "shuffle", shuf_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_pl_shuffle.setText(shuf_lbl)
        pin_lbl = tr_pair(" Lưu Thư viện", " Pin Playlist", lg)
        button_icon(self.btn_pl_pin, "pin", pin_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_pl_pin.setText(pin_lbl)

        lib_labels = {
            "playlists": tr_pair("Danh sách phát", "Playlists", lg),
            "watch_later": tr_pair("Xem sau", "Watch Later", lg),
            "liked": tr_pair("Đã thích", "Liked Videos", lg),
            "history": tr_pair("Lịch sử xem", "Watch History", lg),
            "subscriptions": tr_pair("Kênh đăng ký", "Subscriptions", lg),
        }
        for k, txt in lib_labels.items():
            self.lib_tab_btns[k].setText(txt)
        imp_lbl = tr_pair(" Nhập URL Playlist", " Import Playlist URL", lg)
        button_icon(self.btn_lib_import_pl, "plus", imp_lbl.strip(), color=INK, size=14, icon_only=False)
        self.btn_lib_import_pl.setText(imp_lbl)
        new_lbl = tr_pair(" Tạo Playlist", " New Playlist", lg)
        button_icon(self.btn_lib_new_pl, "folder-plus", new_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_lib_new_pl.setText(new_lbl)
        button_icon(self.btn_lib_play_all, "play", play_all_lbl.strip(), color=INK, size=14, icon_only=False)
        self.btn_lib_play_all.setText(play_all_lbl)
        button_icon(self.btn_lib_shuffle, "shuffle", shuf_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_lib_shuffle.setText(shuf_lbl)
        sync_lbl = tr_pair(" Làm mới từ YouTube", " Refresh from YouTube", lg)
        button_icon(self.btn_lib_sync_yt_liked, "refresh-cw", sync_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_lib_sync_yt_liked.setText(sync_lbl)
        clr_lbl = tr_pair(" Xóa lịch sử", " Clear History", lg)
        button_icon(self.btn_lib_clear_hist, "trash", clr_lbl.strip(), color=TEXT, size=14, icon_only=False)
        self.btn_lib_clear_hist.setText(clr_lbl)
        self.btn_toggle_rail.setToolTip("")
        self.btn_sub_style.setToolTip(tr_pair("Cài đặt giao diện Phụ đề BoTube", "BoTube Subtitle Appearance", lg))
        self.btn_pip_mini.setToolTip(
            tr_pair("Đang ở Mini-Player (bấm để thu về)", "In Mini-Player (click to restore)", lg)
            if self._pip_window is not None
            else tr_pair("Chế độ Mini-Player nổi", "Floating Mini-Player", lg)
        )
        self.lbl_audio_badge.setToolTip(
            tr_pair(
                "Bấm để mở BoTube Audio Studio (WASAPI Exclusive / EQ / DAC)",
                "Click to open BoTube Audio Studio (WASAPI Exclusive / EQ / DAC)",
                lg,
            )
        )
        self._refresh_passthrough_pill()
        self.btn_mini_open.setText(tr_pair("Mở trình phát", "Open Player", lg))
        if getattr(self, "_stage_loading_active", False):
            buf_txt = (
                tr_pair("Đang tải luồng…", "Buffering…", lg)
                if (hasattr(self, "player") and self.player.effective_direct_audio)
                else tr_pair("Đang nạp bộ đệm Hi-Fi…", "Buffering Hi-Fi…", lg)
            )
            self.lbl_buffering.setText(buf_txt)
        else:
            self.lbl_buffering.setText("")

    @staticmethod
    def _normalize_sub_mode(raw: str) -> str:
        val = str(raw or "off").strip().lower()
        if val in ("ai_botube", "ai_bilingual", "ai_vi", "ai_en"):
            return "ai_botube"
        if val == "youtube_cc":
            return "youtube_cc"
        return "off"

    def _sync_pref_controls(self) -> None:
        audio_only = bool(self.profile.get_pref("audio_only", False))
        self.btn_audio_mode.blockSignals(True)
        self.btn_audio_mode.setChecked(audio_only)
        self.btn_audio_mode.blockSignals(False)
        self.stage_stack.setCurrentIndex(1 if audio_only else 0)

        saved_vol = self._saved_volume_pref()
        saved_muted = bool(self.profile.get_pref("muted", False))
        self.vol_slider.blockSignals(True)
        self.vol_slider.setValue(int(round(saved_vol * 100)))
        self.vol_slider.blockSignals(False)
        self._update_mute_icon(saved_vol, saved_muted)

        saved_speed = float(self.profile.get_pref("speed", 1.0) or 1.0)
        sp_idx = self.combo_speed.findData(saved_speed)
        if sp_idx >= 0:
            self.combo_speed.blockSignals(True)
            self.combo_speed.setCurrentIndex(sp_idx)
            self.combo_speed.blockSignals(False)
            self.player.set_playback_rate(saved_speed)

        saved_cinema = bool(self.profile.get_pref("cinema_mode", False))
        self._cinema_mode = saved_cinema
        if hasattr(self, "btn_cinema"):
            self.btn_cinema.blockSignals(True)
            self.btn_cinema.setChecked(saved_cinema)
            self.btn_cinema.blockSignals(False)
        if hasattr(self, "watch_right_panel"):
            self.watch_right_panel.setVisible(not saved_cinema)

        self._ultra_lite_mode = bool(self.profile.get_pref("ultra_lite_mode", False))
        if hasattr(self, "btn_ultra_lite"):
            self.btn_ultra_lite.blockSignals(True)
            self.btn_ultra_lite.setChecked(self._ultra_lite_mode)
            self.btn_ultra_lite.blockSignals(False)
        if hasattr(self, "player"):
            self.player.set_ultra_lite_mode(self._ultra_lite_mode)
        if hasattr(self, "_thumbs"):
            self._thumbs.set_ultra_lite(self._ultra_lite_mode)
        if hasattr(self, "seek_slider"):
            self.seek_slider.set_ultra_lite(self._ultra_lite_mode)
        if hasattr(self, "audio_stage"):
            self.audio_stage.set_ultra_lite(self._ultra_lite_mode)

        self._refresh_passthrough_pill()

        sub_mode = self._normalize_sub_mode(str(self.profile.get_pref("subtitle_mode", "off") or "off"))
        idx = self.combo_sub_mode.findData(sub_mode)
        if idx >= 0:
            self.combo_sub_mode.blockSignals(True)
            self.combo_sub_mode.setCurrentIndex(idx)
            self.combo_sub_mode.blockSignals(False)
        self.combo_sub_lang.setVisible(sub_mode == "youtube_cc")
        self.btn_sub_style.setVisible(sub_mode == "ai_botube")

    def _update_mute_icon(self, vol: float, muted: bool) -> None:
        ico = "volume-x" if (muted or vol <= 0.001) else ("volume-1" if vol < 0.5 else "volume-2")
        button_icon(self.btn_mute, ico, "Mute", color=TEXT, size=16)

    def _refresh_passthrough_pill(self) -> None:
        lite = bool(getattr(self, "_ultra_lite_mode", False))
        direct = bool(self.profile.get_pref("audio_passthrough", False))
        eff_lite = lite or direct
        if hasattr(self, "_lbl_hifi_pill"):
            self._lbl_hifi_pill.setText("ULTRA" if lite else ("LITE" if direct else "HI-FI"))
            self._lbl_hifi_pill.setToolTip("")
        if hasattr(self, "lbl_audio_badge"):
            self.lbl_audio_badge.setProperty("lite", "true" if eff_lite else "false")
            self.lbl_audio_badge.style().unpolish(self.lbl_audio_badge)
            self.lbl_audio_badge.style().polish(self.lbl_audio_badge)
        self._update_audio_stage_badge()

    def _update_audio_stage_badge(self, custom_label: str = "") -> None:
        if not hasattr(self, "audio_stage"):
            return
        lite = bool(getattr(self, "_ultra_lite_mode", False))
        direct = bool(self.profile.get_pref("audio_passthrough", False))
        if lite:
            self.audio_stage.set_mode_badge("ULTRA-LITE · DIRECT AUDIO · LOW RAM")
        elif direct:
            self.audio_stage.set_mode_badge("DIRECT AUDIO · LITE · BYPASS DSP")
        elif custom_label:
            self.audio_stage.set_mode_badge(f"{custom_label.upper()} · AUDIO ONLY")
        else:
            self.audio_stage.set_mode_badge("HI-FI 64-BIT · WASAPI · AUDIO ONLY")

    def get_ultra_lite_mode(self) -> bool:
        return bool(getattr(self, "_ultra_lite_mode", False))

    def _on_ultra_lite_btn_toggled(self, checked: bool) -> None:
        self.set_ultra_lite_mode(bool(checked))

    def set_ultra_lite_mode(self, enabled: bool) -> None:
        """One-click master Ultra-Lite preset for older/low-end PCs (YouTube Online only; offline untouched)."""
        flag = bool(enabled)
        self._ultra_lite_mode = flag
        self.profile.set_pref("ultra_lite_mode", flag)
        if hasattr(self, "btn_ultra_lite"):
            self.btn_ultra_lite.blockSignals(True)
            self.btn_ultra_lite.setChecked(flag)
            self.btn_ultra_lite.blockSignals(False)
        if hasattr(self, "player"):
            self.player.set_ultra_lite_mode(flag)
        if hasattr(self, "_thumbs"):
            self._thumbs.set_ultra_lite(flag)
        if hasattr(self, "seek_slider"):
            self.seek_slider.set_ultra_lite(flag)
        if hasattr(self, "stage_spinner"):
            self.stage_spinner.set_ultra_lite(flag)
        if hasattr(self, "stage_hud") and self.stage_hud is not None:
            self.stage_hud.set_ultra_lite(flag)
        if hasattr(self, "_seek_coalesce_timer"):
            self._seek_coalesce_timer.setInterval(120 if flag else 110)
        if hasattr(self, "audio_stage"):
            self.audio_stage.set_ultra_lite(flag)
        if flag:
            if len(self._grid_items) > 20:
                self._grid_items = self._grid_items[:20]
                if self.stack.currentIndex() == self.VIEW_HOME:
                    self._last_grid_layout_sig = None
                    self._relayout_home_grid()
            if hasattr(self.client, "trim_caches"):
                self.client.trim_caches(keep_feeds=4, keep_streams=3)
            trim_process_memory()
        self._refresh_passthrough_pill()
        self.retranslate(get_language())
        win = self.window()
        fx = getattr(win, "audio_effects", None) if win is not None else None
        studio = getattr(fx, "settings_studio", None) if fx is not None else None
        if studio is not None and hasattr(studio, "_sync_yt_ultra_lite"):
            studio._sync_yt_ultra_lite()
        if fx is not None and getattr(fx, "panel", None) is not None and fx.panel.isVisible():
            self.sync_to_audio_panel(fx.panel)
        self.status_message.emit(
            tr_pair(
                "⚡ Đã bật Chế độ Siêu nhẹ cho máy yếu (bỏ DSP, H.264 720p đơn luồng, tối ưu tối đa RAM & CPU).",
                "⚡ Ultra-Lite Mode enabled (bypass DSP, single-stream H.264 ≤720p, minimum RAM & CPU).",
            )
            if flag
            else tr_pair(
                "Đã tắt Chế độ Siêu nhẹ — khôi phục giao diện mượt & âm thanh chuẩn YouTube.",
                "Ultra-Lite Mode disabled — restored full smooth animations and standard YouTube audio.",
            )
        )

    def get_audio_passthrough(self) -> bool:
        return bool(self.profile.get_pref("audio_passthrough", False))

    def set_audio_passthrough(self, enabled: bool) -> None:
        """Enable/disable YouTube Direct Audio (bypass app DSP/FFmpeg/WASAPI filter) live."""
        flag = bool(enabled)
        self.profile.set_pref("audio_passthrough", flag)
        self.player.set_audio_passthrough(flag)
        self._refresh_passthrough_pill()
        win = self.window()
        fx = getattr(win, "audio_effects", None) if win is not None else None
        studio = getattr(fx, "settings_studio", None) if fx is not None else None
        if studio is not None and hasattr(studio, "_sync_yt_audio_mode"):
            studio._sync_yt_audio_mode()
        if fx is not None and getattr(fx, "panel", None) is not None and fx.panel.isVisible():
            self.sync_to_audio_panel(fx.panel)

    def _sync_stage_frame_geometry(self) -> None:
        """Keep stage_frame at a generous, crisp, fixed proportional 16:9 size (zero collapse/jump!)."""
        if getattr(self, "_shutting_down", False) or self._is_fullscreen_stage or self._is_pip_mode:
            return
        if not hasattr(self, "stage_frame"):
            return
        vp_w = self.watch_left_scroll.viewport().width() if hasattr(self, "watch_left_scroll") else 0
        if vp_w < 320:
            rail_w = self.sub_nav.width() if (hasattr(self, "sub_nav") and self.sub_nav.isVisible()) else 64
            right_w = (
                self.watch_right_panel.width()
                if (hasattr(self, "watch_right_panel") and not self._cinema_mode)
                else 0
            )
            vp_w = max(560, self.width() - rail_w - right_w - 52)
        col_w = max(560, vp_w - 8)
        avail_h = max(540, self.height() - 60)
        ideal_h = int(round(col_w * 9.0 / 16.0))
        if self._cinema_mode:
            min_h = 540
            max_h = max(min_h, min(880, int(avail_h * 0.82)))
        else:
            min_h = 460
            max_h = max(min_h, min(780, int(avail_h * 0.76)))
        target_h = max(min_h, min(ideal_h, max_h))
        if abs(target_h - self._last_stage_target_h) >= 2 or self.stage_frame.height() != target_h:
            self._last_stage_target_h = target_h
            self.stage_frame.setFixedHeight(target_h)
            self._last_sub_anchor_rect = None

    # =================================================================
    # LIFECYCLE & WORKER RUNNER
    # =================================================================

    def on_tab_activated(self) -> None:
        """Called lazily when user clicks the YouTube Online sidebar tab."""
        self.retranslate(get_language())
        # Immediately warm VISIONOS watch session cookies in parallel so the 1st click resolves in ~100ms!
        if not self._ultra_lite_mode and not getattr(self.client, "_visitor_data", ""):
            self._run_async(
                "warm_visitor",
                lambda: self.client._ensure_visitor_session(),
                on_ok=lambda _v: None,
                on_err=lambda _m: None,
            )
        if not self._initialized_feed:
            self._initialized_feed = True
            self._show_view(self.VIEW_HOME, record_nav=True)
            QTimer.singleShot(40, self, self._deferred_initial_feed)
            if not self._ultra_lite_mode:
                QTimer.singleShot(350, self, self._warm_player_surface)

    def _warm_player_surface(self) -> None:
        if not self._shutting_down and self.isVisible() and not self._ultra_lite_mode:
            try:
                self.player._ensure_qt_player()
            except Exception:
                pass

    def _deferred_initial_feed(self) -> None:
        if self.isVisible() and not self._grid_items and not self._current_search_query:
            self._load_home_feed("all")

    def _run_async(
        self,
        slot_name: str,
        fn: Callable[..., Any],
        on_ok: Callable[[Any], None],
        on_err: Callable[[str], None] | None = None,
        *,
        pass_processes: bool = False,
        busy_text: str = "",
    ) -> None:
        prev = self._workers.get(slot_name)
        if prev is not None:
            prev.cancel()
        gen = self._gens.get(slot_name, 0) + 1
        self._gens[slot_name] = gen
        if busy_text:
            self.lbl_busy.setText(busy_text)

        worker = _TaskWorker(gen, fn, pass_processes=pass_processes, parent=self)
        self._live_workers.add(worker)

        def _handle_ok(g: int, result: Any) -> None:
            if self._shutting_down or g != self._gens.get(slot_name):
                return
            if self._workers.get(slot_name) is worker:
                self._workers.pop(slot_name, None)
            if busy_text and self.lbl_busy.text() == busy_text:
                self.lbl_busy.setText("")
            on_ok(result)

        def _handle_err(g: int, msg: str) -> None:
            if self._shutting_down or g != self._gens.get(slot_name):
                return
            if self._workers.get(slot_name) is worker:
                self._workers.pop(slot_name, None)
            if busy_text and self.lbl_busy.text() == busy_text:
                self.lbl_busy.setText("")
            if on_err is not None:
                on_err(msg)
            else:
                self.status_message.emit(f"YouTube Online: {msg}")

        def _handle_finished(w: _TaskWorker = worker, g: int = gen) -> None:
            self._live_workers.discard(w)
            if self._workers.get(slot_name) is w:
                self._workers.pop(slot_name, None)
            if not self._shutting_down and g == self._gens.get(slot_name) and busy_text and self.lbl_busy.text() == busy_text:
                self.lbl_busy.setText("")
            w.deleteLater()

        worker.finished_ok.connect(_handle_ok)
        worker.failed.connect(_handle_err)
        worker.finished.connect(_handle_finished)
        self._workers[slot_name] = worker
        worker.start()

    # =================================================================
    # NAVIGATION & SEARCH + AUTOCOMPLETE
    # =================================================================

    def _show_view(self, view_idx: int, *, record_nav: bool = False, nav_state: dict[str, Any] | None = None) -> None:
        prev_idx = self.stack.currentIndex()
        prev_updates = self.updatesEnabled()
        if prev_updates:
            self.setUpdatesEnabled(False)
        try:
            # Collapse left rail atomically (no mid-paint QVideoWidget stretch) when entering Watch View.
            user_pref = getattr(self, "_rail_user_pref_collapsed", None)
            if view_idx == self.VIEW_WATCH:
                if not getattr(self, "_rail_collapsed", False):
                    self._apply_rail_compact(True, animate=False)
            elif view_idx != self.VIEW_FULLSCREEN:
                want_compact = bool(user_pref) if user_pref is not None else False
                if getattr(self, "_rail_collapsed", False) != want_compact:
                    self._apply_rail_compact(want_compact, animate=False)

            self.stack.setCurrentIndex(view_idx)
            self.suggest_popup.hide()
            if self._ultra_lite_mode and prev_idx != view_idx:
                if prev_idx == self.VIEW_CHANNEL:
                    self._clear_layout(self.channel_grid)
                elif prev_idx == self.VIEW_PLAYLIST:
                    self._clear_layout(self.pl_list_lay)
                elif prev_idx == self.VIEW_LIBRARY:
                    self._clear_layout(self.lib_lay)
                self._thumbs.trim_memory(keep_base=14, keep_rendered=18)
                if hasattr(self.client, "trim_caches"):
                    self.client.trim_caches(keep_feeds=4, keep_streams=3)
                trim_process_memory()

            lib_nav_map = {
                "playlists": "library",
                "history": "history",
                "watch_later": "watch_later",
                "liked": "liked",
                "subscriptions": "subscriptions",
            }
            active_nav = {
                self.VIEW_HOME: "music" if (self._current_topic == "music" and not self._current_search_query) else "home",
                self.VIEW_WATCH: "watch",
                self.VIEW_CHANNEL: "subscriptions",
                self.VIEW_PLAYLIST: "library",
                self.VIEW_LIBRARY: lib_nav_map.get(self._active_lib_section, "library"),
            }.get(view_idx, "home")
            for k, b in self.nav_buttons.items():
                checked = k == active_nav
                b.setChecked(checked)
                ico_name = self._nav_icon_map.get(k, "house")
                button_icon(b, ico_name, b.accessibleName() or k, color=ACCENT if (k == "watch" or checked) else MUTED, size=17, icon_only=False, set_tooltip=False)
                b.setToolTip("")

            if record_nav:
                entry = dict(nav_state) if nav_state else {"view": view_idx}
                entry.setdefault("view", view_idx)
                if view_idx == self.VIEW_HOME:
                    entry.setdefault("topic", self._current_topic)
                    entry.setdefault("search_query", self._current_search_query)
                    entry.setdefault("search_filter", self._current_search_filter)
                elif view_idx == self.VIEW_LIBRARY:
                    entry.setdefault("lib_section", self._active_lib_section)
                elif view_idx == self.VIEW_CHANNEL and self._active_channel is not None:
                    entry.setdefault("channel_id", self._active_channel.channel_id)
                    entry.setdefault("channel_name", self._active_channel.name)
                elif view_idx == self.VIEW_PLAYLIST and self._active_playlist_url:
                    entry.setdefault("playlist_url", self._active_playlist_url)
                    entry.setdefault("playlist_title", self._active_playlist_title)
                self._nav_history = self._nav_history[: self._nav_index + 1]
                self._nav_history.append(entry)
                if len(self._nav_history) > 50:
                    self._nav_history = self._nav_history[-50:]
                self._nav_index = len(self._nav_history) - 1
                self.btn_back.setEnabled(self._nav_index > 0)
                self.btn_forward.setEnabled(False)

            self._update_mini_bar_visibility()
            if view_idx not in (self.VIEW_WATCH, self.VIEW_FULLSCREEN):
                if not self._is_pip_mode:
                    self.hide_floating_overlays()
            else:
                if view_idx == self.VIEW_WATCH:
                    self._thumbs.trim_memory(keep_base=24, keep_rendered=28)
                    self._sync_stage_frame_geometry()
                    QTimer.singleShot(0, self, self._sync_stage_frame_geometry)
                QTimer.singleShot(40, self, self.sync_floating_overlays)
        finally:
            if prev_updates:
                self.setUpdatesEnabled(True)

    def _go_back(self) -> None:
        if self._nav_index <= 0:
            return
        self._nav_index -= 1
        self._restore_nav_entry(self._nav_history[self._nav_index])

    def _go_forward(self) -> None:
        if self._nav_index + 1 >= len(self._nav_history):
            return
        self._nav_index += 1
        self._restore_nav_entry(self._nav_history[self._nav_index])

    def _restore_nav_entry(self, entry: dict[str, Any]) -> None:
        self.btn_back.setEnabled(self._nav_index > 0)
        self.btn_forward.setEnabled(self._nav_index + 1 < len(self._nav_history))
        view = int(entry.get("view", self.VIEW_HOME))
        if view == self.VIEW_HOME:
            q = str(entry.get("search_query") or "")
            topic = str(entry.get("topic") or "all")
            sfilter = str(entry.get("search_filter") or "all")
            if q:
                self._current_search_query = q
                self._current_search_filter = sfilter
                self.search_input.setText(q)
                for k, b in self.filter_buttons.items():
                    b.setChecked(k == sfilter)
                self._perform_search(q, sfilter, record_nav=False)
            else:
                self._current_search_query = ""
                self.search_input.blockSignals(True)
                self.search_input.clear()
                self.search_input.blockSignals(False)
                self.search_filter_bar.hide()
                self.chips_scroll.show()
                self._current_topic = topic
                for k, b in self.topic_buttons.items():
                    b.setChecked(k == topic)
                self._show_view(self.VIEW_HOME, record_nav=False)
                self._load_home_feed(topic, force_refresh=False)
        elif view == self.VIEW_LIBRARY:
            sec = str(entry.get("lib_section") or self._active_lib_section or "playlists")
            self._active_lib_section = sec
            self._show_view(self.VIEW_LIBRARY, record_nav=False)
            self._render_library_section(sec)
        elif view == self.VIEW_CHANNEL:
            cid = str(entry.get("channel_id") or "").strip()
            cname = str(entry.get("channel_name") or "").strip()
            ctab = str(entry.get("channel_tab") or "videos").strip() or "videos"
            if cid:
                self.open_channel(cid, cname, tab=ctab, record_nav=False)
            else:
                self._show_view(view, record_nav=False)
        elif view == self.VIEW_PLAYLIST:
            purl = str(entry.get("playlist_url") or "").strip()
            ptitle = str(entry.get("playlist_title") or "").strip()
            pseed = str(entry.get("seed_video_id") or "").strip()
            if purl:
                self.open_playlist(purl, title_hint=ptitle, seed_video_id=pseed, record_nav=False)
            else:
                self._show_view(view, record_nav=False)
        else:
            self._show_view(view, record_nav=False)
        self.sync_floating_overlays()

    def _on_subnav_clicked(self, key: str) -> None:
        if key == "home":
            self._current_search_query = ""
            self.search_filter_bar.hide()
            self.chips_scroll.show()
            self._select_topic("all")
        elif key == "music":
            self._current_search_query = ""
            self.search_filter_bar.hide()
            self.chips_scroll.show()
            self._select_topic("music")
        elif key in ("subscriptions", "library", "history", "watch_later", "liked"):
            sec = "playlists" if key == "library" else key
            self._active_lib_section = sec
            self._show_view(self.VIEW_LIBRARY, record_nav=True)
            self._render_library_section(sec)
        elif key == "watch":
            self._show_view(self.VIEW_WATCH, record_nav=True)

    def _refresh_current_view(self) -> None:
        idx = self.stack.currentIndex()
        if idx == self.VIEW_HOME:
            if self._current_search_query:
                self._perform_search(self._current_search_query, self._current_search_filter, record_nav=False)
            else:
                self._load_home_feed(self._current_topic, force_refresh=True)
        elif idx == self.VIEW_WATCH and self._current_item is not None:
            self._start_watching_item(self._current_item, force_refresh_stream=True)
        elif idx == self.VIEW_CHANNEL and self._active_channel is not None:
            self.open_channel(self._active_channel.channel_id, self._active_channel.name, record_nav=False)
        elif idx == self.VIEW_PLAYLIST and self._active_playlist_url:
            self.open_playlist(self._active_playlist_url, title_hint=self._active_playlist_title, record_nav=False)
        elif idx == self.VIEW_LIBRARY:
            active_lib = next((k for k, b in self.lib_tab_btns.items() if b.isChecked()), "playlists")
            if active_lib in self._COOKIE_SECTION_TARGETS and self._has_cookie_connected():
                self._ensure_cookie_section_loaded(active_lib, force=True)
            self._render_library_section(active_lib, trigger_cookie_sync=False)

    def _on_search_text_edited(self, text: str) -> None:
        q = text.strip()
        if not q or parse_youtube_input(q) is not None:
            self.suggest_popup.hide()
            return
        self._suggest_timer.start()

    def _fetch_suggestions_async(self) -> None:
        q = self.search_input.text().strip()
        if not q or parse_youtube_input(q) is not None:
            self.suggest_popup.hide()
            return
        lang = get_language()
        self._run_async(
            "suggest",
            lambda: self.client.fetch_suggestions(q, lang=lang),
            on_ok=lambda items: self._show_suggestions(q, items),
            on_err=lambda _m: None,
        )

    def _show_suggestions(self, query: str, suggestions: list[str]) -> None:
        if self.search_input.text().strip() != query or not self.search_input.hasFocus():
            self.suggest_popup.hide()
            return
        hist = [h for h in self.profile.list_search_history() if query.lower() in h.lower()][:3]
        merged: list[tuple[str, bool]] = []
        seen: set[str] = set()
        for h in hist:
            seen.add(h.lower())
            merged.append((h, True))
        for s in suggestions:
            if s.lower() not in seen:
                seen.add(s.lower())
                merged.append((s, False))
        if not merged:
            self.suggest_popup.hide()
            return
        self.suggest_popup.clear()
        for text, is_hist in merged[:10]:
            it = QListWidgetItem(icon("history" if is_hist else "search", MUTED), f"  {text}")
            it.setData(Qt.ItemDataRole.UserRole, text)
            self.suggest_popup.addItem(it)
        anchor = getattr(self, "search_shell", self.search_input)
        pos = anchor.mapTo(self, QPoint(0, anchor.height() + 6))
        self.suggest_popup.setGeometry(pos.x(), pos.y(), anchor.width(), min(340, len(merged) * 36 + 14))
        self.suggest_popup.raise_()
        self.suggest_popup.show()

    def _on_suggestion_clicked(self, item: QListWidgetItem) -> None:
        text = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        self.suggest_popup.hide()
        if text:
            self.search_input.setText(text)
            self._on_search_submitted()

    def _on_search_submitted(self) -> None:
        raw = self.search_input.text().strip()
        self.suggest_popup.hide()
        if not raw:
            return
        direct = parse_youtube_input(raw)
        if direct is not None:
            kind = direct.get("kind")
            if kind == "video":
                vid = direct["video_id"]
                item = OnlineVideoItem(
                    video_id=vid,
                    title=vid,
                    thumbnail_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    playlist_id=direct.get("playlist_id", ""),
                )
                self.play_video_item(item)
                return
            if kind == "playlist":
                self.open_playlist(direct.get("url") or direct.get("playlist_id", ""))
                return
            if kind == "channel" and direct.get("channel_id"):
                self.open_channel(direct["channel_id"], "")
                return

        self.profile.record_search(raw)
        self._current_search_query = raw
        self._current_search_filter = "all"
        for k, b in self.filter_buttons.items():
            b.setChecked(k == "all")
        self._perform_search(raw, "all")

    def _select_search_filter(self, fkey: str) -> None:
        self._current_search_filter = fkey
        for k, b in self.filter_buttons.items():
            b.setChecked(k == fkey)
        if self._current_search_query:
            self._perform_search(self._current_search_query, fkey)

    def _perform_search(self, query: str, filter_key: str, *, record_nav: bool = True) -> None:
        self._show_view(self.VIEW_HOME, record_nav=record_nav)
        self.chips_scroll.hide()
        self.search_filter_bar.show()
        self.lbl_search_heading.setText(tr_pair(f"Kết quả: “{query}”", f"Results: “{query}”"))
        self._home_next_token = ""
        self._home_next_endpoint = "search"
        self._home_loading_more = False
        if hasattr(self, "btn_load_more_home"):
            self.btn_load_more_home.hide()
        lang = get_language()

        def _fetch():
            if hasattr(self.client, "search_page"):
                items, tok = self.client.search_page(query, filter_key=filter_key, lang=lang)
                return (items, tok, "search")
            return (self.client.search(query, filter_key=filter_key, lang=lang), "", "search")

        self._run_async(
            "feed",
            _fetch,
            on_ok=self._populate_home_grid,
            on_err=self._on_feed_error,
            busy_text=tr_pair("Đang tìm kiếm YouTube…", "Searching YouTube…"),
        )

    # =================================================================
    # HOME / TOPIC DISCOVERY FEED (FLUID GRID)
    # =================================================================

    def _select_topic(self, topic_key: str) -> None:
        self._current_topic = topic_key
        self._current_search_query = ""
        self.search_filter_bar.hide()
        self.chips_scroll.show()
        for k, b in self.topic_buttons.items():
            b.setChecked(k == topic_key)
        self._show_view(self.VIEW_HOME, record_nav=True)
        self._load_home_feed(topic_key)

    def _load_home_feed(self, topic_key: str, *, force_refresh: bool = False) -> None:
        lang = get_language()
        cookies_br, cookies_file = self._cookie_creds()
        self._home_next_token = ""
        self._home_next_endpoint = "search"
        self._home_loading_more = False
        if hasattr(self, "btn_load_more_home"):
            self.btn_load_more_home.hide()

        def _fetch(procs):
            if hasattr(self.client, "fetch_home_page"):
                return self.client.fetch_home_page(
                    topic_key,
                    lang=lang,
                    force_refresh=force_refresh,
                    cookies_browser=cookies_br,
                    cookies_file=cookies_file,
                    processes=procs,
                )
            items = self.client.fetch_home_feed(
                topic_key,
                lang=lang,
                force_refresh=force_refresh,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
            )
            return (items, "", "search")

        self._run_async(
            "feed",
            _fetch,
            on_ok=self._populate_home_grid,
            on_err=self._on_feed_error,
            pass_processes=True,
            busy_text=tr_pair("Đang tải đề xuất YouTube…", "Loading YouTube feed…"),
        )

    def _on_feed_error(self, msg: str) -> None:
        self._home_next_token = ""
        self._home_loading_more = False
        if hasattr(self, "btn_load_more_home"):
            self.btn_load_more_home.hide()
        self._clear_layout(self.home_grid)
        lbl = QLabel(tr_pair(f"Không thể kết nối YouTube: {msg}", f"Could not reach YouTube: {msg}"))
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #F09595; font-size: 13px; padding: 24px;")
        self.home_grid.addWidget(lbl, 0, 0)

    def _home_max_cards_cap(self) -> int:
        return 48 if self._ultra_lite_mode else 96

    def _update_load_more_home_btn(self) -> None:
        btn = getattr(self, "btn_load_more_home", None)
        if btn is None:
            return
        can_more = bool(self._home_next_token) and len(self._grid_items) < self._home_max_cards_cap()
        btn.setVisible(can_more)
        btn.setEnabled(not self._home_loading_more)
        btn.setText(
            tr_pair("Đang tải thêm…", "Loading more…")
            if self._home_loading_more
            else tr_pair("Tải thêm video", "Load more videos")
        )

    def _on_home_scroll_changed(self, value: int) -> None:
        if (
            self._shutting_down
            or self._ultra_lite_mode
            or self._home_loading_more
            or not self._home_next_token
            or self._grid_pending_items
            or self.stack.currentIndex() != self.VIEW_HOME
        ):
            return
        sb = self.home_scroll.verticalScrollBar()
        if sb.maximum() > 120 and value >= (sb.maximum() - 180):
            self._load_more_home_items()

    def _load_more_home_items(self) -> None:
        tok = str(self._home_next_token or "").strip()
        if not tok or self._home_loading_more or len(self._grid_items) >= self._home_max_cards_cap():
            self._update_load_more_home_btn()
            return
        if not hasattr(self.client, "fetch_continuation_items"):
            return
        self._home_loading_more = True
        self._update_load_more_home_btn()
        lang = get_language()
        ep = self._home_next_endpoint or "search"
        flt = self._current_search_filter if self._current_search_query else "all"
        self._run_async(
            "feed_more",
            lambda: self.client.fetch_continuation_items(tok, endpoint=ep, filter_key=flt, lang=lang, limit=24),
            on_ok=self._on_more_home_loaded,
            on_err=self._on_more_home_error,
        )

    def _on_more_home_loaded(self, payload: tuple[list[OnlineVideoItem], str]) -> None:
        self._home_loading_more = False
        new_items, next_tok = payload if isinstance(payload, tuple) and len(payload) >= 2 else ([], "")
        self._home_next_token = str(next_tok or "").strip()
        seen = {
            f"{it.item_type}:{it.video_id or it.playlist_id or it.channel_id}"
            for it in self._grid_items
        }
        max_cap = self._home_max_cards_cap()
        start_idx = len(self._grid_items)
        added: list[OnlineVideoItem] = []
        for it in (new_items or []):
            if len(self._grid_items) >= max_cap:
                break
            dk = f"{it.item_type}:{it.video_id or it.playlist_id or it.channel_id}"
            if dk in seen:
                continue
            seen.add(dk)
            self._grid_items.append(it)
            added.append(it)
        if added:
            if not self._grid_batch_cols:
                cols, card_w = self._compute_fluid_grid_metrics(self.home_scroll)
                self._grid_batch_cols = cols
                self._grid_batch_card_w = card_w
            self._watch_progress_cache = self.profile.get_watch_progress_map() if hasattr(self.profile, "get_watch_progress_map") else {}
            for offset, it in enumerate(added):
                self._grid_pending_items.append((start_idx + offset, it))
            item_sig = tuple((it.video_id or it.playlist_id or it.channel_id or it.title) for it in self._grid_items)
            self._last_grid_layout_sig = (item_sig, self._grid_batch_cols, self._grid_batch_card_w)
            self.home_grid_host.setUpdatesEnabled(False)
            try:
                self._insert_home_grid_slice(limit=10)
            finally:
                self.home_grid_host.setUpdatesEnabled(True)
            if self._grid_pending_items:
                self._grid_batch_timer.start()
        elif not self._home_next_token:
            pass
        if len(self._grid_items) >= max_cap:
            self._home_next_token = ""
        self._update_load_more_home_btn()

    def _on_more_home_error(self, _msg: str) -> None:
        self._home_loading_more = False
        self._update_load_more_home_btn()

    def _populate_home_grid(self, items: Any) -> None:
        next_tok = ""
        cont_ep = "search"
        if isinstance(items, tuple):
            raw_items = list(items[0] or [])
            next_tok = str(items[1] or "") if len(items) >= 2 else ""
            cont_ep = str(items[2] or "search") if len(items) >= 3 else "search"
        else:
            raw_items = list(items or [])
        cap = 20 if self._ultra_lite_mode else 36
        self._grid_items = raw_items[:cap]
        self._home_next_token = next_tok.strip()
        self._home_next_endpoint = cont_ep
        self._home_loading_more = False
        self._relayout_home_grid()
        self._update_load_more_home_btn()
        # Quietly warm VISIONOS session cookies once so the very first video click starts in ~0.14s!
        if not self._ultra_lite_mode and self._grid_items and not getattr(self.client, "_visitor_data", ""):
            first_vid = next((it.video_id for it in self._grid_items if it.video_id), "")
            if first_vid:
                self._run_async(
                    "warm_visitor",
                    lambda: self.client._ensure_visitor_session(first_vid),
                    on_ok=lambda _v: None,
                    on_err=lambda _m: None,
                )

    def _compute_fluid_grid_metrics(self, scroll_area: QScrollArea) -> tuple[int, int]:
        avail = max(320, scroll_area.viewport().width() - 16)
        cols = max(1, min(5, avail // 324))
        spacing = 18
        card_w = max(280, (avail - (cols - 1) * spacing) // cols)
        return cols, card_w

    def _relayout_home_grid(self) -> None:
        if not self._grid_items:
            self._grid_batch_timer.stop()
            self._grid_pending_items.clear()
            self._last_grid_layout_sig = None
            self._clear_layout(self.home_grid)
            lbl = QLabel(tr_pair("Chưa có kết quả nào. Thử từ khóa khác hoặc bấm làm mới.", "No results yet. Try another query or click refresh."))
            lbl.setStyleSheet("color: #8EA0B5; font-size: 13px; padding: 24px;")
            self.home_grid.addWidget(lbl, 0, 0)
            return
        cols, card_w = self._compute_fluid_grid_metrics(self.home_scroll)
        item_sig = tuple((it.video_id or it.playlist_id or it.channel_id or it.title) for it in self._grid_items)
        prev = self._last_grid_layout_sig
        if (
            prev is not None
            and prev[0] == item_sig
            and prev[1] == cols
            and abs(prev[2] - card_w) < 18
            and not self._grid_pending_items
        ):
            return
        self._last_grid_layout_sig = (item_sig, cols, card_w)
        self._grid_batch_timer.stop()
        self._watch_progress_cache = self.profile.get_watch_progress_map() if hasattr(self.profile, "get_watch_progress_map") else {}
        self._grid_pending_items = list(enumerate(self._grid_items))
        self._grid_batch_cols = cols
        self._grid_batch_card_w = card_w
        self.home_grid_host.setUpdatesEnabled(False)
        try:
            self._clear_layout(self.home_grid)
            self._insert_home_grid_slice(limit=10)
        finally:
            self.home_grid_host.setUpdatesEnabled(True)
        if self._grid_pending_items:
            self._grid_batch_timer.start()

    def _insert_home_grid_slice(self, *, limit: int = 8) -> None:
        if not self._grid_pending_items:
            return
        cols = max(1, self._grid_batch_cols)
        card_w = max(240, self._grid_batch_card_w)
        chunk = self._grid_pending_items[:limit]
        del self._grid_pending_items[:limit]
        for idx, item in chunk:
            prog = self._watch_progress_cache.get(item.video_id, 0.0)
            card = _OnlineVideoCard(item, self._thumbs, card_width=card_w, progress_ratio=prog)
            card.clicked.connect(self._on_card_clicked)
            card.channel_clicked.connect(self.open_channel)
            card.queue_clicked.connect(self._append_to_queue)
            card.download_clicked.connect(self._emit_download_item)
            self.home_grid.addWidget(card, idx // cols, idx % cols)

    def _drain_home_grid_batch(self) -> None:
        if getattr(self, "_shutting_down", False) or not self._grid_pending_items:
            return
        self.home_grid_host.setUpdatesEnabled(False)
        try:
            self._insert_home_grid_slice(limit=8)
        finally:
            self.home_grid_host.setUpdatesEnabled(True)
        if self._grid_pending_items:
            self._grid_batch_timer.start()

    def _on_card_clicked(self, item: OnlineVideoItem) -> None:
        if item.item_type == "playlist" and item.playlist_id:
            self.open_playlist(item.playlist_id, title_hint=item.title, seed_video_id=item.video_id)
        elif item.item_type == "channel" and item.channel_id:
            self.open_channel(item.channel_id, item.channel_name or item.title)
        elif item.video_id:
            self.play_video_item(item)

    # =================================================================
    # WATCH PAGE & STREAM PLAYBACK
    # =================================================================

    def play_video_item(
        self,
        item: OnlineVideoItem,
        *,
        queue: list[OnlineVideoItem] | None = None,
        queue_index: int | None = None,
        queue_title: str = "",
    ) -> None:
        if not item or not item.video_id:
            return
        if queue is not None:
            self._queue = [x for x in queue if x.video_id]
            self._queue_index = queue_index if queue_index is not None else 0
            self._queue_title = queue_title
        elif not self._queue or all(q.video_id != item.video_id for q in self._queue):
            self._queue = [item]
            self._queue_index = 0
            self._queue_title = tr_pair("Hàng đợi phát", "Now Playing Queue")
        else:
            for i, q in enumerate(self._queue):
                if q.video_id == item.video_id:
                    self._queue_index = i
                    break

        self.nav_buttons["watch"].show()
        self._set_right_tab("queue" if len(self._queue) > 1 else "related")
        self._show_view(self.VIEW_WATCH, record_nav=True)
        self._start_watching_item(item)

    _LONG_VIDEO_RESUME_MIN_SEC = 900.0  # 15+ minutes only (podcasts/concerts/mixes); music always plays from 0:00!

    def _show_resume_bar(self, resumed_sec: float) -> None:
        sec = max(0.0, float(resumed_sec or 0.0))
        if sec < 30.0 or not hasattr(self, "resume_bar"):
            return
        self._last_resumed_sec = sec
        mmss = format_seconds_mmss(sec)
        self.lbl_resume_text.setText(
            tr_pair(f"Đã xem dở tại {mmss}", f"Last watched at {mmss}")
        )
        self.btn_resume_restart.setText(
            tr_pair(f"Tiếp tục từ {mmss}", f"Resume from {mmss}")
        )
        self.resume_bar.show()
        self._resume_bar_timer.start()

    def _hide_resume_bar(self) -> None:
        self._resume_bar_timer.stop()
        self._last_resumed_sec = 0.0
        if hasattr(self, "resume_bar"):
            self.resume_bar.hide()

    def _jump_to_saved_resume_position(self) -> None:
        target_sec = max(0.0, float(self._last_resumed_sec or 0.0))
        self._hide_resume_bar()
        if target_sec >= 1.0:
            self.player.seek(int(round(target_sec * 1000.0)))

    def _restart_current_from_beginning(self) -> None:
        self._hide_resume_bar()
        self._pending_smart_resume_vid = ""
        self._pending_smart_resume_sec = 0.0
        if self._current_item is not None and self._current_item.video_id:
            if hasattr(self.profile, "clear_watch_position"):
                self.profile.clear_watch_position(self._current_item.video_id)
        self.player.seek(0)

    def _persist_current_watch_position(self) -> None:
        """Save live YouTube watch timestamp into local watch_history (instead of leaving 0.0)."""
        item = self._current_item
        if item is None or not item.video_id:
            return
        pos_s = max(0.0, float(self.player.position_ms()) / 1000.0)
        dur_s = max(float(item.duration_sec or 0), float(self.player.duration_ms()) / 1000.0)
        if dur_s > 0 and item.duration_sec <= 0:
            item.duration_sec = int(round(dur_s))
        if dur_s > 30.0 and pos_s >= (dur_s - 10.0):
            self.profile.record_watch(item, position_sec=0.0)
        elif pos_s >= 3.0:
            self.profile.record_watch(item, position_sec=pos_s)

    def _start_watching_item(
        self,
        item: OnlineVideoItem,
        *,
        force_refresh_stream: bool = False,
        allow_resume_prompt: bool = True,
    ) -> None:
        cached_stream = (
            self.client.get_cached_stream(item.video_id)
            if (not force_refresh_stream and hasattr(self.client, "get_cached_stream"))
            else None
        )
        if self._current_item is not None and self._current_item.video_id != item.video_id:
            self._persist_current_watch_position()
            # Silence/freeze the previous track immediately (0ms non-blocking) only when waiting for async resolve
            if cached_stream is None:
                self.player.pause_if_playing()
        self._seek_coalesce_timer.stop()
        self._pending_seek_target = None
        self._related_batch_timer.stop()
        self._related_pending_items.clear()
        self._hide_resume_bar()
        saved_pos_sec = 0.0
        if (
            allow_resume_prompt
            and not force_refresh_stream
            and item.video_id
            and hasattr(self.profile, "get_watch_position")
        ):
            saved_pos_sec = float(self.profile.get_watch_position(item.video_id) or 0.0)
        self._pending_smart_resume_vid = item.video_id if saved_pos_sec >= 30.0 else ""
        self._pending_smart_resume_sec = saved_pos_sec if saved_pos_sec >= 30.0 else 0.0
        self._current_item = item
        self._current_watch = None
        self._current_stream = None
        self._ai_cues = []
        self._ai_cues_vid = ""
        self._preresolved_vid = ""
        self._stream_recovery_vid = ""
        self._stream_recovery_resume_ms = 0
        self._stream_recovery_mono = 0.0
        self._desc_expanded = False
        self._last_pos_label_text = ""
        self._last_sub_anchor_rect = None
        if getattr(self, "yt_sub_layer", None) is not None:
            try:
                self.yt_sub_layer.enable_render = False
                self.yt_sub_layer.hide()
                self.yt_sub_layer.set_subtitles([])
                if hasattr(self.yt_sub_layer, "_render_cache"):
                    self.yt_sub_layer._render_cache.clear()
            except Exception:
                pass
        bridge = getattr(self, "_yt_sub_bridge", None)
        if bridge is not None and hasattr(bridge, "notify_source"):
            try:
                bridge.notify_source(item.video_id)
            except Exception:
                pass
        self.desc_browser.setMaximumHeight(82)
        if self._pip_window is not None:
            self._pip_window.set_title(item.title or item.video_id)

        self.lbl_watch_title.setText(item.title or item.video_id)
        self.lbl_watch_title.setToolTip(item.title or item.video_id)
        self.lbl_audio_title.setText(item.title or item.video_id)
        self.lbl_audio_title.setToolTip(item.title or item.video_id)
        self.lbl_audio_artist.setText(item.channel_name or "YouTube Hi-Fi")
        self.btn_watch_channel.setText(item.channel_name or "YouTube")
        self.lbl_ch_avatar.setText((item.channel_name or "Y")[:1].upper())
        av_bg, av_fg = _avatar_palette(item.channel_name or item.title)
        self.lbl_ch_avatar.setStyleSheet(
            f"background: {av_bg}; border-radius: 20px; color: {av_fg}; font-size: 14px; font-weight: 800;"
        )
        self.lbl_watch_subs.setText("")
        self.lbl_watch_stats.setText(" · ".join(p for p in (item.views_text, item.published_text) if p))
        self.desc_browser.setHtml("")
        self.chapters_wrap.hide()
        self._clear_layout(self.comments_list_lay)
        self._comments_next_token = ""
        self._comments_loading_more = False
        self._comments_seen_ids.clear()
        if hasattr(self, "btn_load_more_comments"):
            self.btn_load_more_comments.hide()
        self.lbl_sub_overlay.hide()
        self.lbl_audio_badge.setObjectName("ytAudioBadge")
        self.lbl_audio_badge.setText(tr_pair("Đang kết nối…", "Connecting…"))
        self.lbl_audio_badge.style().polish(self.lbl_audio_badge)
        self._stage_loading_active = True
        self.lbl_buffering.setText(tr_pair("Đang kết nối luồng Hi-Fi…", "Resolving Hi-Fi stream…"))
        self.lbl_buffering.show()
        self._position_stage_loading_overlay()
        self.btn_like.setChecked(self.profile.is_liked(item.video_id))
        self.btn_watch_later.setChecked(self.profile.is_in_watch_later(item.video_id))
        self.btn_subscribe.setChecked(self.profile.is_subscribed(item.channel_id))
        self.refresh_ai_availability()
        self.retranslate(get_language())

        if item.thumbnail_url:
            self._thumbs.load(
                item.thumbnail_url,
                self.lbl_audio_art,
                QSize(356, 200),
                radius=14,
                on_loaded=self.audio_stage.set_ambient_from_pixmap,
            )
            self._thumbs.load(item.thumbnail_url, self.lbl_mini_thumb, QSize(80, 45), radius=6)
        else:
            self.audio_stage.set_ambient_from_pixmap(None)
        if item.channel_avatar:
            self._thumbs.load(item.channel_avatar, self.lbl_ch_avatar, QSize(40, 40), radius=20)
        self.lbl_mini_title.setText(item.title)
        self.lbl_mini_title.setToolTip(item.title or "")
        self.lbl_mini_sub.setText(item.channel_name or "YouTube")
        self.lbl_mini_sub.setToolTip(item.channel_name or "YouTube")

        self._render_queue_list()
        self.profile.record_watch(item, position_sec=saved_pos_sec)

        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        lang = get_language()

        # 1. Resolve audio + video + subtitle streams (0ms instant hit if pre-resolved/cached!)
        if cached_stream is not None:
            prev_w = self._workers.get("stream")
            if prev_w is not None:
                prev_w.cancel()
            self._gens["stream"] = self._gens.get("stream", 0) + 1
            if self.lbl_busy.text():
                self.lbl_busy.setText("")
            self._on_stream_resolved(cached_stream)
        else:
            self._run_async(
                "stream",
                lambda procs: self.client.resolve_stream(
                    item.video_id,
                    cookies_browser=cookies_br,
                    cookies_file=cookies_file,
                    processes=procs,
                    force_refresh=force_refresh_stream,
                ),
                on_ok=self._on_stream_resolved,
                on_err=self._on_stream_error,
                pass_processes=True,
                busy_text=tr_pair("Đang kết nối luồng YouTube…", "Connecting to YouTube stream…"),
            )

        # 2. Fetch full YouTube Watch details (description, channel, related videos, comments token)
        self._run_async(
            "watch_meta",
            lambda: self.client.fetch_watch_info(item.video_id, playlist_id=item.playlist_id, lang=lang),
            on_ok=self._on_watch_info_ready,
            on_err=lambda _m: None,
        )

    def _on_stream_resolved(self, stream: ResolvedStream) -> None:
        if self._current_item is None or stream.video_id != self._current_item.video_id:
            return
        self._current_stream = stream
        self.lbl_buffering.hide()

        if stream.title and self._current_item.title == self._current_item.video_id:
            self._current_item.title = stream.title
            self.lbl_watch_title.setText(stream.title)
            self.lbl_watch_title.setToolTip(stream.title)
            self.lbl_audio_title.setText(stream.title)
            self.lbl_audio_title.setToolTip(stream.title)
            self.lbl_mini_title.setText(stream.title)
            self.lbl_mini_title.setToolTip(stream.title)
        if stream.duration_sec > 0 and self._current_item.duration_sec <= 0:
            self._current_item.duration_sec = int(stream.duration_sec)
        if stream.channel_name and not self._current_item.channel_name:
            self._current_item.channel_name = stream.channel_name
            self._current_item.channel_id = stream.channel_id
            self.btn_watch_channel.setText(stream.channel_name)
            self.lbl_audio_artist.setText(stream.channel_name)
            self.lbl_mini_sub.setText(stream.channel_name)
            keep_pos = self._pending_smart_resume_sec if self._pending_smart_resume_vid == stream.video_id else 0.0
            self.profile.record_watch(self._current_item, position_sec=keep_pos)

        # Populate available Quality choices cleanly (including CinemaScope 4K/2K/1080p!)
        self.combo_quality.blockSignals(True)
        self.combo_quality.clear()
        self.combo_quality.addItem("Audio Hi-Fi", "audio_only")
        for q_label in ("2160p", "1440p", "1080p", "720p", "480p", "360p"):
            if q_label in stream.video_streams:
                pretty = {"2160p": "4K · 2160p", "1440p": "2K · 1440p", "1080p": "1080p HD", "720p": "720p HD"}.get(q_label, q_label)
                self.combo_quality.addItem(pretty, q_label)
        audio_only = self.btn_audio_mode.isChecked()
        pref_q = "audio_only" if audio_only else str(self.profile.get_pref("quality", "1080p") or "1080p")
        if self._ultra_lite_mode and not audio_only and pref_q in ("2160p", "1440p", "1080p"):
            pref_q = "720p"
        q_idx = self.combo_quality.findData(pref_q)
        if q_idx < 0 and self._ultra_lite_mode and not audio_only:
            for fallback_q in ("720p", "480p", "360p"):
                fi = self.combo_quality.findData(fallback_q)
                if fi >= 0:
                    q_idx = fi
                    break
        if q_idx < 0:
            q_idx = 1 if self.combo_quality.count() > 1 and not audio_only else 0
        self.combo_quality.setCurrentIndex(q_idx)
        self.combo_quality.blockSignals(False)

        # Populate YouTube CC subtitle tracks (smart fallback: saved lang -> vi -> en -> first)
        self.combo_sub_lang.blockSignals(True)
        self.combo_sub_lang.clear()
        for track in stream.subtitles:
            self.combo_sub_lang.addItem(track.label, track)
        pref_sub_lang = str(self.profile.get_pref("subtitle_lang", "vi") or "vi").strip().lower()
        picked_sub_idx = 0
        matched_lang = False
        for want_lang in (pref_sub_lang, "vi", "en"):
            if not want_lang:
                continue
            for i, trk in enumerate(stream.subtitles):
                code = str(trk.lang_code or "").strip().lower()
                if code == want_lang or code.startswith(want_lang + "-"):
                    picked_sub_idx = i
                    matched_lang = True
                    break
            if matched_lang:
                break
        if stream.subtitles:
            self.combo_sub_lang.setCurrentIndex(picked_sub_idx)
        self.combo_sub_lang.blockSignals(False)
        if self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off")) == "youtube_cc":
            self.combo_sub_lang.setVisible(self.combo_sub_lang.count() > 0)

        if stream.chapters:
            self._render_chapters(stream.chapters)

        # Begin playback: ALWAYS start from 0:00 by default (never jump mid-song on track switch!).
        # Preserve live timestamp ONLY during mid-stream CDN recovery, and offer a non-intrusive
        # opt-in Resume suggestion bar ONLY for long 15+ minute videos manually opened by the user.
        chosen_q = str(self.combo_quality.currentData() or "1080p")
        resume_ms = 0
        suggest_resume_sec = 0.0
        if self._stream_recovery_vid == stream.video_id and self._stream_recovery_resume_ms > 0:
            live_pos = int(self.player.position_ms()) if (self.player._stream and self.player._stream.video_id == stream.video_id) else 0
            resume_ms = max(int(self._stream_recovery_resume_ms), live_pos)
            self._stream_recovery_resume_ms = 0
        elif (
            self._pending_smart_resume_vid == stream.video_id
            and self._pending_smart_resume_sec >= 30.0
            and not stream.is_live
            and stream.duration_sec >= self._LONG_VIDEO_RESUME_MIN_SEC
            and self._pending_smart_resume_sec < (stream.duration_sec - 15.0)
        ):
            suggest_resume_sec = float(self._pending_smart_resume_sec)
        self._pending_smart_resume_vid = ""
        self._pending_smart_resume_sec = 0.0
        self.player.load_and_play(
            stream,
            audio_only=audio_only or (chosen_q == "audio_only"),
            quality="1080p" if chosen_q == "audio_only" else chosen_q,
            start_ms=resume_ms,
        )
        if suggest_resume_sec >= 30.0:
            self._show_resume_bar(suggest_resume_sec)
        self.stage_stack.setCurrentIndex(1 if (audio_only or chosen_q == "audio_only") else 0)

        # Auto-load cached AI subtitles from isolated disk cache (<2ms); if AI mode is active & uncached, auto-run AI!
        self._ai_cues = []
        self._ai_cues_vid = ""
        cached_ai = load_cached_ai_subtitles(stream.video_id)
        if cached_ai:
            self._ai_cues = cached_ai
            self._ai_cues_vid = stream.video_id
        self.refresh_ai_availability()
        self.retranslate(get_language())

        cur_sub_mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
        ai_ok, _reason = is_bo_ai_subtitle_available(self.profile)
        if cur_sub_mode == "youtube_cc":
            self.yt_sub_layer.enable_render = False
            self.yt_sub_layer.hide()
            self._load_selected_youtube_cc()
        elif cur_sub_mode == "ai_botube" and ai_ok:
            self.lbl_sub_overlay.hide()
            self.player.set_subtitles([], enabled=False)
            if self._ai_cues:
                self._apply_ai_cues_for_mode("ai_botube")
            elif not stream.is_live:
                # User chose ✨ AI BoTube -> automatically generate for every new video (no manual click needed!)
                self.yt_sub_layer.enable_render = False
                self.yt_sub_layer.hide()
                self._start_ai_subtitle_generation(force_regen=False)
            else:
                self.yt_sub_layer.enable_render = False
                self.yt_sub_layer.hide()
        else:
            self.player.set_subtitles([], enabled=False)
            self.yt_sub_layer.enable_render = False
            self.yt_sub_layer.hide()
            self.lbl_sub_overlay.hide()

        if not self._ultra_lite_mode and not self._shutting_down and len(self._queue) > 1:
            QTimer.singleShot(2500, self, self._maybe_preresolve_next)

    def _on_stream_recovery_needed(self, video_id: str) -> None:
        """Auto-recover via bundled yt-dlp.exe while preserving exact playback position (never restart from 0:00!)."""
        if self._current_item is None or self._current_item.video_id != video_id:
            return
        if hasattr(self.client, "invalidate_cached_stream"):
            self.client.invalidate_cached_stream(video_id)
        now_m = time.monotonic()
        if self._stream_recovery_vid == video_id and (now_m - float(getattr(self, "_stream_recovery_mono", 0.0) or 0.0)) < 30.0:
            if hasattr(self.player, "cancel_stream_recovery"):
                self.player.cancel_stream_recovery()
            self._on_buffering_changed(False)
            return
        self._stream_recovery_vid = video_id
        self._stream_recovery_mono = now_m
        self._stream_recovery_resume_ms = max(
            0,
            int(self.player.position_ms()),
            int(getattr(self.player, "_last_pos_ms", 0) or 0),
        )
        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        self.lbl_buffering.setText(tr_pair("Đang làm mới luồng phát…", "Refreshing video stream…"))
        self.lbl_buffering.show()
        self._run_async(
            "stream",
            lambda procs: self.client.resolve_stream(
                video_id,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
                force_refresh=True,
                prefer_ytdlp=True,
            ),
            on_ok=self._on_stream_resolved,
            on_err=self._on_stream_error,
            pass_processes=True,
        )

    def _on_stream_error(self, msg: str) -> None:
        if hasattr(self.player, "cancel_stream_recovery"):
            self.player.cancel_stream_recovery()
        if self._current_stream is None:
            try:
                self.player.stop(release_exclusive=False, clear_sources=True)
            except TypeError:
                self.player.stop(release_exclusive=False)
            except Exception:
                pass
            if hasattr(self.player, "_stream"):
                self.player._stream = None
        self._on_buffering_changed(False)
        self.lbl_audio_badge.style().unpolish(self.lbl_audio_badge)
        self.lbl_audio_badge.setObjectName("ytErrorBadge")
        self.lbl_audio_badge.setText(tr_pair("Lỗi kết nối luồng", "Stream Error"))
        self.lbl_audio_badge.style().polish(self.lbl_audio_badge)
        self.status_message.emit(tr_pair(f"Không phát được video: {msg}", f"Playback failed: {msg}"))

    def _on_watch_info_ready(self, info: OnlineWatchInfo) -> None:
        if self._current_item is None or info.video_id != self._current_item.video_id:
            return
        self._current_watch = info
        if info.title:
            self.lbl_watch_title.setText(info.title)
            self.lbl_audio_title.setText(info.title)
            self.lbl_mini_title.setText(info.title)
            self._current_item.title = info.title
        if info.channel_name:
            self.btn_watch_channel.setText(info.channel_name)
            self.lbl_audio_artist.setText(info.channel_name)
            self.lbl_mini_sub.setText(info.channel_name)
            self._current_item.channel_name = info.channel_name
        if info.channel_id:
            self._current_item.channel_id = info.channel_id
            self.btn_subscribe.setChecked(self.profile.is_subscribed(info.channel_id))
            self._refresh_subscribe_button_text()
        if info.channel_avatar:
            self._thumbs.load(info.channel_avatar, self.lbl_ch_avatar, QSize(36, 36), radius=18)
        if info.subscriber_text:
            self.lbl_watch_subs.setText(info.subscriber_text)
        stats = " • ".join(p for p in (info.views_text, info.published_text) if p)
        if stats:
            self.lbl_watch_stats.setText(stats)
        if info.description:
            self.desc_browser.setHtml(self._format_description_html(info.description))
        if info.chapters and (self._current_stream is None or not self._current_stream.chapters):
            self._render_chapters(info.chapters)

        self._render_related_list(info.related)
        if info.comment_token and not self._ultra_lite_mode:
            self._load_comments_async()
        self._emit_media_state(self.player.is_playing)
        # Proactively pre-resolve the #1 next track via fast 0.25s InnerTube IOS (skipped in Ultra-Lite to save RAM/CPU!)
        if not self._ultra_lite_mode and not self._shutting_down:
            QTimer.singleShot(1200, self, self._maybe_preresolve_next)

    def _format_description_html(self, desc: str) -> str:
        escaped = html.escape(desc)
        linked = _RE_DESC_TS.sub(
            r'<a href="ts:\1" style="color:#77E0BE;text-decoration:none;font-weight:600;">\1</a>',
            escaped,
        )
        return linked.replace("\n", "<br>")

    def _on_desc_link_clicked(self, url: QUrl) -> None:
        raw = url.toString()
        if raw.startswith("ts:"):
            sec = parse_duration_text(raw[3:])
            self.player.seek(sec * 1000)

    def _toggle_description(self) -> None:
        self._desc_expanded = not self._desc_expanded
        self.desc_browser.setMaximumHeight(420 if self._desc_expanded else 82)
        self.retranslate(get_language())

    def _render_chapters(self, chapters: list[OnlineChapter]) -> None:
        self.seek_slider.set_chapters(chapters)
        self._clear_layout(self.chapters_row)
        if not chapters:
            self.chapters_wrap.hide()
            return
        for ch in chapters[:24]:
            btn = QPushButton(f"{format_seconds_mmss(ch.start_sec)}  {ch.title[:28]}")
            btn.setObjectName("ytChipBtn")
            btn.setFixedHeight(28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"{format_seconds_mmss(ch.start_sec)} — {ch.title}")
            btn.clicked.connect(lambda _c=False, s=ch.start_sec: self.player.seek(int(s * 1000)))
            self.chapters_row.addWidget(btn)
        self.chapters_row.addStretch(1)
        self.chapters_wrap.show()

    def _render_related_list(self, items: list[OnlineVideoItem]) -> None:
        self._related_batch_timer.stop()
        self._related_pending_items = list((items or [])[:20])
        self._clear_layout(self.related_lay)
        if not self._related_pending_items:
            self.related_lay.addStretch(1)
            return
        self._insert_related_slice(limit=6)
        if self._related_pending_items:
            self._related_batch_timer.start()
        else:
            self.related_lay.addStretch(1)

    def _insert_related_slice(self, *, limit: int = 7) -> None:
        chunk = self._related_pending_items[:limit]
        del self._related_pending_items[:limit]
        cur_vid = self._current_item.video_id if self._current_item is not None else ""
        for it in chunk:
            row = _CompactRelatedRow(it, self._thumbs, is_active=(bool(cur_vid) and it.video_id == cur_vid))
            row.clicked.connect(self._on_card_clicked)
            self.related_lay.addWidget(row)

    def _drain_related_batch(self) -> None:
        if getattr(self, "_shutting_down", False) or not self._related_pending_items:
            return
        self._insert_related_slice(limit=7)
        if self._related_pending_items:
            self._related_batch_timer.start()
        else:
            self.related_lay.addStretch(1)

    def _render_queue_list(self) -> None:
        self._clear_layout(self.queue_lay)
        self._update_queue_header_text()
        for idx, it in enumerate(self._queue):
            row = _CompactRelatedRow(
                it,
                self._thumbs,
                is_active=(idx == self._queue_index),
                index_num=idx + 1,
            )
            row.clicked.connect(lambda item_obj, i=idx: self._jump_queue_index(i))
            self.queue_lay.addWidget(row)
        self.queue_lay.addStretch(1)

    def _update_queue_header_text(self, lang: str | None = None) -> None:
        base = self._queue_title or tr_pair("Hàng đợi phát", "Up Next Queue", lang)
        tab_base = tr_pair("Hàng đợi", "Queue", lang)
        if self._queue:
            cur = max(1, self._queue_index + 1)
            self.lbl_queue_title.setText(f"{base} ({cur}/{len(self._queue)})")
            if hasattr(self, "btn_right_tab_queue"):
                self.btn_right_tab_queue.setText(f"{tab_base} ({cur}/{len(self._queue)})")
        else:
            self.lbl_queue_title.setText(base)
            if hasattr(self, "btn_right_tab_queue"):
                self.btn_right_tab_queue.setText(tab_base)

    def _jump_queue_index(self, idx: int) -> None:
        if 0 <= idx < len(self._queue):
            self._queue_index = idx
            self._start_watching_item(self._queue[idx])

    def _append_to_queue(self, item: OnlineVideoItem) -> None:
        if not item or not item.video_id:
            return
        if all(q.video_id != item.video_id for q in self._queue):
            self._queue.append(item)
            if len(self._queue) > 200:
                drop = len(self._queue) - 200
                self._queue = self._queue[drop:]
                self._queue_index = max(0, self._queue_index - drop)
            self._render_queue_list()
            self.status_message.emit(tr_pair(f"Đã thêm vào hàng đợi: {item.title}", f"Added to queue: {item.title}"))

    def _start_radio_mix(self) -> None:
        if self._current_item is None:
            return
        vid = self._current_item.video_id
        lang = get_language()
        self._run_async(
            "mix",
            lambda: self.client.fetch_auto_mix(vid, lang=lang),
            on_ok=self._on_mix_loaded,
            busy_text=tr_pair("Đang tạo danh sách Mix Radio…", "Building YouTube Radio Mix…"),
        )

    def _on_mix_loaded(self, items: list[OnlineVideoItem]) -> None:
        if not items or self._current_item is None:
            return
        cur_vid = self._current_item.video_id
        merged = [self._current_item] + [it for it in items if it.video_id != cur_vid]
        self._queue = merged
        self._queue_index = 0
        self._queue_title = tr_pair("Mix Radio đề xuất", "YouTube Radio Mix")
        self._render_queue_list()
        self._set_right_tab("queue")
        self.status_message.emit(tr_pair(f"Đã tạo Mix Radio ({len(merged)} bài).", f"Radio Mix ready ({len(merged)} tracks)."))

    # =================================================================
    # COMMENTS (CLEAN BORDERLESS INNER TYPOGRAPHY + CIRCULAR AVATARS)
    # =================================================================

    def _update_load_more_comments_btn(self) -> None:
        btn = getattr(self, "btn_load_more_comments", None)
        if btn is None:
            return
        btn.setVisible(bool(self._comments_next_token))
        btn.setEnabled(not self._comments_loading_more)
        btn.setText(
            tr_pair("Đang tải thêm…", "Loading more…")
            if self._comments_loading_more
            else tr_pair("Xem thêm bình luận", "Load more comments")
        )

    def _load_comments_async(self) -> None:
        tok = self._current_watch.comment_token if self._current_watch else ""
        if not tok:
            return
        self._comments_next_token = ""
        self._comments_loading_more = False
        self._comments_seen_ids.clear()
        self._update_load_more_comments_btn()
        lang = get_language()

        def _fetch():
            if hasattr(self.client, "fetch_comments_page"):
                return self.client.fetch_comments_page(tok, lang=lang, limit=20)
            return (self.client.fetch_comments(tok, lang=lang, limit=20), "")

        self._run_async(
            "comments",
            _fetch,
            on_ok=self._render_comments,
            on_err=lambda _m: None,
        )

    def _load_more_comments_async(self) -> None:
        tok = str(self._comments_next_token or "").strip()
        if not tok or self._comments_loading_more:
            self._update_load_more_comments_btn()
            return
        self._comments_loading_more = True
        self._update_load_more_comments_btn()
        lang = get_language()

        def _fetch():
            if hasattr(self.client, "fetch_comments_page"):
                return self.client.fetch_comments_page(tok, lang=lang, limit=20)
            return (self.client.fetch_comments(tok, lang=lang, limit=20), "")

        self._run_async(
            "comments_more",
            _fetch,
            on_ok=self._on_more_comments_loaded,
            on_err=self._on_more_comments_error,
        )

    def _on_more_comments_loaded(self, payload: Any) -> None:
        self._comments_loading_more = False
        if isinstance(payload, tuple) and len(payload) >= 2:
            comments, next_tok = payload[0], str(payload[1] or "").strip()
        else:
            comments, next_tok = list(payload or []), ""
        self._comments_next_token = next_tok
        self._append_comment_cards(list(comments or []))
        self._update_load_more_comments_btn()

    def _on_more_comments_error(self, _msg: str) -> None:
        self._comments_loading_more = False
        self._update_load_more_comments_btn()

    def _render_comments(self, payload: Any) -> None:
        if isinstance(payload, tuple) and len(payload) >= 2:
            comments, next_tok = list(payload[0] or []), str(payload[1] or "").strip()
        else:
            comments, next_tok = list(payload or []), ""
        self._clear_layout(self.comments_list_lay)
        self._comments_seen_ids.clear()
        self._comments_next_token = next_tok
        self._comments_loading_more = False
        if not comments:
            lbl = QLabel(tr_pair("Chưa có bình luận hiển thị.", "No comments available."))
            lbl.setStyleSheet("color: #7D8FA3; font-size: 12px;")
            self.comments_list_lay.addWidget(lbl)
            self._update_load_more_comments_btn()
            return
        self._append_comment_cards(comments)
        self._update_load_more_comments_btn()

    def _append_comment_cards(self, comments: list[OnlineComment]) -> None:
        for c in comments:
            cid = str(c.comment_id or f"{c.author}:{c.text[:40]}")
            if cid in self._comments_seen_ids:
                continue
            self._comments_seen_ids.add(cid)
            card = QFrame()
            card.setObjectName("ytCommentCard")
            outer = QHBoxLayout(card)
            outer.setContentsMargins(12, 10, 12, 10)
            outer.setSpacing(10)

            av = QLabel((c.author.lstrip("@") or "U")[:1].upper())
            av.setFixedSize(34, 34)
            av.setAlignment(Qt.AlignmentFlag.AlignCenter)
            c_bg, c_fg = _avatar_palette(c.author)
            av.setStyleSheet(f"background: {c_bg}; color: {c_fg}; border-radius: 17px; font-size: 12.5px; font-weight: 800;")
            if c.avatar_url:
                self._thumbs.load(c.avatar_url, av, QSize(34, 34), radius=17)
            outer.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)

            cl = QVBoxLayout()
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(4)
            hdr = QHBoxLayout()
            hdr.setSpacing(8)
            author_lbl = QLabel(c.author + ("  · Creator" if c.is_creator else ""))
            author_lbl.setStyleSheet(f"color: {'#77E0BE' if c.is_creator else '#F2F4F8'}; font-size: 12.5px; font-weight: 700;")
            time_lbl = QLabel(c.published_text)
            time_lbl.setStyleSheet("color: #747B8B; font-size: 11.5px;")
            hdr.addWidget(author_lbl)
            hdr.addWidget(time_lbl)
            hdr.addStretch(1)
            if c.likes_text:
                lk_ico = QLabel()
                lk_ico.setFixedSize(13, 13)
                lk_ico.setPixmap(icon("thumbs-up", MUTED).pixmap(QSize(13, 13)))
                lk = QLabel(str(c.likes_text))
                lk.setStyleSheet("color: #8E95A5; font-size: 11.5px; font-weight: 600;")
                hdr.addWidget(lk_ico)
                hdr.addWidget(lk)
            cl.addLayout(hdr)

            txt = QLabel(c.text)
            txt.setWordWrap(True)
            txt.setStyleSheet("color: #D2D6E0; font-size: 13px;")
            cl.addWidget(txt)
            outer.addLayout(cl, 1)
            self.comments_list_lay.addWidget(card)

    # =================================================================
    # TRANSPORT, SUBTITLES, QUALITY, PRE-RESOLVE & HARDWARE KEYS
    # =================================================================

    def _show_stage_hud(self, icon_name: str, text: str) -> None:
        hud = getattr(self, "stage_hud", None)
        if self._shutting_down or hud is None:
            return
        if not self._can_show_floating_subtitle():
            return
        hud.show_feedback(icon_name, text, self._stage_global_rect())

    def _cycle_subtitle_mode_hotkey(self) -> None:
        cur = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
        has_cc = self.combo_sub_lang.count() > 0
        has_ai_cache = bool(self._current_item and has_cached_ai_subtitles(self._current_item.video_id))
        ai_ok, _r = is_bo_ai_subtitle_available(self.profile)
        candidates = ["off"]
        if has_cc:
            candidates.append("youtube_cc")
        if ai_ok or has_ai_cache:
            candidates.append("ai_botube")
        if len(candidates) <= 1:
            self._show_stage_hud("captions", tr_pair("Không có phụ đề", "No Subtitles"))
            return
        idx = (candidates.index(cur) + 1) % len(candidates) if cur in candidates else 0
        nxt = candidates[idx]
        c_idx = self.combo_sub_mode.findData(nxt)
        if c_idx >= 0:
            self.combo_sub_mode.setCurrentIndex(c_idx)
        lbl_map = {
            "off": tr_pair("Phụ đề: Tắt", "Subtitles: Off"),
            "youtube_cc": "YouTube CC",
            "ai_botube": tr_pair("Phụ đề AI BoTube", "BoTube AI Sub"),
        }
        self._show_stage_hud("captions", lbl_map.get(nxt, nxt))

    def handle_shortcut_key(self, key: int, modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier) -> bool:
        """Handle standard YouTube player hotkeys (K/J/L/M/0-9/C/T/I) safely when no text input or modal is active."""
        blocked_mods = (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        )
        if modifiers & blocked_mods:
            return False
        if QApplication.activeModalWidget() is not None:
            return False
        if self.stack.currentIndex() not in (self.VIEW_WATCH, self.VIEW_FULLSCREEN):
            return False
        if self._current_item is None:
            return False

        if key == Qt.Key.Key_K:
            self.toggle_play_pause()
            return True
        if key == Qt.Key.Key_J:
            self.seek_relative(-10000)
            return True
        if key == Qt.Key.Key_L:
            self.seek_relative(10000)
            return True
        if key == Qt.Key.Key_M:
            self._toggle_mute()
            return True
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            digit = int(key - Qt.Key.Key_0)
            dur_ms = int(self.player.duration_ms())
            if dur_ms > 0:
                target_ms = int(round(dur_ms * (digit / 10.0)))
                self.player.seek(target_ms)
                self._show_stage_hud("play", f"{digit * 10}% · {format_seconds_mmss(target_ms / 1000.0)}")
            return True
        if key == Qt.Key.Key_C:
            self._cycle_subtitle_mode_hotkey()
            return True
        if key == Qt.Key.Key_T:
            if not self._is_fullscreen_stage:
                new_state = not self.btn_cinema.isChecked()
                self.btn_cinema.setChecked(new_state)
                self._show_stage_hud(
                    "tv",
                    tr_pair("Rạp chiếu" if new_state else "Chế độ mặc định", "Theater Mode" if new_state else "Default View"),
                )
            return True
        if key == Qt.Key.Key_I:
            self.toggle_mini_player()
            return True
        return False

    def keyPressEvent(self, event) -> None:
        fw = QApplication.focusWidget()
        if not isinstance(fw, (QLineEdit, QTextBrowser)) and self.handle_shortcut_key(event.key(), event.modifiers()):
            event.accept()
            return
        super().keyPressEvent(event)

    def toggle_play_pause(self) -> None:
        was_playing = bool(self.player.is_playing)
        self.player.toggle_play_pause()
        now_playing = not was_playing if self._current_stream is not None else bool(self.player.is_playing)
        self._show_stage_hud(
            "play" if now_playing else "pause",
            tr_pair("Đang phát" if now_playing else "Tạm dừng", "Playing" if now_playing else "Paused"),
        )

    def pause_if_playing(self) -> None:
        self.player.pause_if_playing()

    def is_playing_active(self) -> bool:
        return self.player.is_playing

    def _pick_next_related_item(self) -> OnlineVideoItem | None:
        """Pick the best unplayed next video from Watch related (or Home/Search fallback) without A<->B loops."""
        cur_vid = self._current_item.video_id if self._current_item is not None else ""
        recent_ids = {q.video_id for q in self._queue[-12:] if getattr(q, "video_id", "")}
        if cur_vid:
            recent_ids.add(cur_vid)

        related = list(self._current_watch.related) if (self._current_watch and self._current_watch.related) else []
        candidates = [r for r in related if r.item_type == "video" and r.video_id]
        for r in candidates:
            if r.video_id not in recent_ids:
                return r
        for r in candidates:
            if r.video_id != cur_vid:
                return r

        # Fallback when Watch related hasn't arrived yet or was empty: pick next unplayed Home/Search video
        grid_cands = [g for g in (self._grid_items or []) if g.item_type == "video" and g.video_id]
        for g in grid_cands:
            if g.video_id not in recent_ids:
                return g
        for g in grid_cands:
            if g.video_id != cur_vid:
                return g
        return None

    def play_next(self, *, force_related: bool = False) -> None:
        if self._repeat_mode and not force_related and self._current_item is not None:
            self.player.seek(0)
            self.player.play()
            return
        if self._queue and len(self._queue) > 1:
            if self._shuffle_queue:
                choices = [i for i in range(len(self._queue)) if i != self._queue_index]
                nxt = random.choice(choices) if choices else 0
            else:
                nxt = self._queue_index + 1
            if nxt < len(self._queue):
                self._queue_index = nxt
                self._start_watching_item(self._queue[nxt], allow_resume_prompt=False)
                return
        if self._autoplay or force_related:
            nxt_item = self._pick_next_related_item()
            if nxt_item is not None:
                self._queue.append(nxt_item)
                if len(self._queue) > 200:
                    drop = len(self._queue) - 200
                    self._queue = self._queue[drop:]
                self._queue_index = len(self._queue) - 1
                self._start_watching_item(nxt_item, allow_resume_prompt=False)

    def play_previous(self) -> None:
        if self.player.position_ms() > 4000:
            self.player.seek(0)
            return
        if self._queue and self._queue_index > 0:
            self._queue_index -= 1
            self._start_watching_item(self._queue[self._queue_index], allow_resume_prompt=False)

    def _on_track_ended(self) -> None:
        self._hide_resume_bar()
        if self._current_item is not None and self._current_item.video_id:
            if hasattr(self.profile, "clear_watch_position"):
                self.profile.clear_watch_position(self._current_item.video_id)
        if self._repeat_mode or self._autoplay or (self._queue_index + 1 < len(self._queue)):
            self.play_next()

    def _emit_media_state(self, playing: bool) -> None:
        item = self._current_item
        title = (item.title or item.video_id) if item is not None else ""
        artist = (item.channel_name or "YouTube") if item is not None else "YouTube"
        self.media_state_changed.emit(str(title), str(artist), bool(playing))

    def _on_player_state_changed(self, playing: bool) -> None:
        if not playing:
            self._persist_current_watch_position()
        bridge = getattr(self, "_yt_sub_bridge", None)
        if bridge is not None:
            bridge.notify_state(bool(playing))
        ico = "pause" if playing else "play"
        button_icon(self.btn_play, ico, "Play / Pause", color=INK, size=18)
        button_icon(self.btn_mini_play, ico, "Play / Pause", color=INK, size=17)
        if self._pip_window is not None:
            self._pip_window.set_playing(playing)
        self._sync_pill_meta()
        self._update_mini_bar_visibility()
        self._emit_media_state(playing)

    def seek_relative(self, delta_ms: int) -> None:
        self.player.seek_relative(delta_ms)
        sec = int(round(abs(delta_ms) / 1000.0))
        if sec > 0:
            if delta_ms >= 0:
                self._show_stage_hud("skip-forward", f"+{sec}s")
            else:
                self._show_stage_hud("skip-back", f"-{sec}s")

    def adjust_volume(self, delta: float) -> None:
        cur = int(self.vol_slider.value())
        nxt = max(0, min(100, int(round(cur + float(delta) * 100))))
        self.vol_slider.setValue(nxt)
        ico = "volume-x" if (nxt <= 0 or self.player._muted) else ("volume-1" if nxt < 45 else "volume-2")
        self._show_stage_hud(ico, f"{nxt}%")

    def _on_player_position_changed(self, pos_ms: int, dur_ms: int) -> None:
        self._last_seek_ms = pos_ms
        if dur_ms > 0 and self.seek_slider.maximum() != dur_ms:
            self.seek_slider.setRange(0, dur_ms)
            self.lbl_dur_time.setText(format_seconds_mmss(dur_ms / 1000.0))
        if not self._user_dragging_seek:
            self.seek_slider.set_playback_value(pos_ms)
        pos_txt = format_seconds_mmss(pos_ms / 1000.0)
        if pos_txt != self._last_pos_label_text:
            self._last_pos_label_text = pos_txt
            self.lbl_pos_time.setText(pos_txt)

        # Drive BoTube's real SubtitleLayer live when '✨ AI BoTube' mode is active
        ai_sub_mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off")) == "ai_botube"
        ai_sub_active = bool(ai_sub_mode and self._ai_cues)
        if hasattr(self.player, "set_clock_fast"):
            self.player.set_clock_fast(ai_sub_active)
        if ai_sub_active:
            if self._can_show_floating_subtitle():
                self._sync_yt_sub_layer_anchor()
                self.yt_sub_layer.enable_render = True
                self.yt_sub_layer.update_position(pos_ms)
            else:
                self.yt_sub_layer.enable_render = False
                if not self.yt_sub_layer.isHidden():
                    self.yt_sub_layer.hide()

        # Pre-resolve next track 18 seconds before EOF for instant zero-wait transitions!
        if dur_ms > 25000 and (dur_ms - pos_ms) <= 18000:
            self._maybe_preresolve_next()

    def _maybe_preresolve_next(self) -> None:
        if self._shutting_down or self._ultra_lite_mode:
            return
        nxt_item: OnlineVideoItem | None = None
        if self._queue and (self._queue_index + 1) < len(self._queue):
            nxt_item = self._queue[self._queue_index + 1]
        elif self._autoplay:
            nxt_item = self._pick_next_related_item()
        if nxt_item is None or not nxt_item.video_id or nxt_item.video_id == self._preresolved_vid:
            return
        if hasattr(self.client, "get_cached_stream") and self.client.get_cached_stream(nxt_item.video_id) is not None:
            self._preresolved_vid = nxt_item.video_id
            return
        self._preresolved_vid = nxt_item.video_id
        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        self._run_async(
            "preresolve",
            lambda procs: self.client.resolve_stream(
                nxt_item.video_id,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
            ),
            on_ok=lambda _r: None,
            on_err=lambda _m: None,
            pass_processes=True,
        )

    def _on_seek_drag_preview(self, pos_ms: int) -> None:
        self._user_dragging_seek = True
        self.lbl_pos_time.setText(format_seconds_mmss(max(0, int(pos_ms)) / 1000.0))

    def _on_seek_requested(self, pos_ms: int) -> None:
        self._user_dragging_seek = False
        target = max(0, int(pos_ms))
        self._pending_seek_target = target
        self.lbl_pos_time.setText(format_seconds_mmss(target / 1000.0))
        if self.player.is_playing:
            self._on_buffering_changed(True)
        self._seek_coalesce_timer.start()

    def _flush_coalesced_seek(self) -> None:
        target = self._pending_seek_target
        self._pending_seek_target = None
        if target is not None:
            self.player.seek(target)

    def _on_volume_changed(self, value: int) -> None:
        vol = max(0.0, min(1.0, value / 100.0))
        self.player.set_volume(vol)
        self._pending_vol_save = vol
        self._vol_save_timer.start()
        self._update_mute_icon(vol, self.player._muted)

    def _flush_volume_pref(self) -> None:
        self._vol_save_timer.stop()
        if self._pending_vol_save is not None:
            vol = self._pending_vol_save
            self._pending_vol_save = None
            self.profile.set_pref("volume", vol)

    def _toggle_mute(self) -> None:
        muted = not self.player._muted
        self.player.set_muted(muted)
        self.profile.set_pref("muted", muted)
        self._update_mute_icon(self.player._volume, muted)
        pct = int(round(self.player._volume * 100))
        if muted:
            self._show_stage_hud("volume-x", tr_pair("Tắt tiếng", "Muted"))
        else:
            self._show_stage_hud("volume-2", f"{pct}%")

    def _on_audio_only_toggled(self, checked: bool) -> None:
        self.profile.set_pref("audio_only", bool(checked))
        self.player.set_audio_only(bool(checked))
        self.stage_stack.setCurrentIndex(1 if checked else 0)
        self.retranslate(get_language())

    def _on_quality_changed(self) -> None:
        q = str(self.combo_quality.currentData() or "1080p")
        is_audio = (q == "audio_only")
        self.btn_audio_mode.blockSignals(True)
        self.btn_audio_mode.setChecked(is_audio)
        self.btn_audio_mode.blockSignals(False)
        self.profile.set_pref("audio_only", is_audio)
        if not is_audio:
            self.profile.set_pref("quality", q)
        self.player.set_quality(q)
        self.stage_stack.setCurrentIndex(1 if is_audio else 0)
        self.retranslate(get_language())

    def _on_speed_changed(self) -> None:
        sp = float(self.combo_speed.currentData() or 1.0)
        self.profile.set_pref("speed", sp)
        self.player.set_playback_rate(sp)
        bridge = getattr(self, "_yt_sub_bridge", None)
        if bridge is not None and hasattr(bridge, "notify_rate"):
            try:
                bridge.notify_rate(sp)
            except Exception:
                pass

    def _open_audio_studio(self, anchor_widget: QWidget) -> None:
        if callable(self._audio_panel_opener):
            self._audio_panel_opener(anchor_widget)

    def _open_sub_settings(self) -> None:
        if callable(self._sub_settings_opener):
            self._sub_settings_opener()

    def _stage_global_rect(self) -> QRect | None:
        """Compute the visible on-screen global rectangle of stage_frame for floating subtitles over GPU video."""
        if not self.stage_frame.isVisible() or self.stage_frame.width() < 80 or self.stage_frame.height() < 60:
            return None
        tl = self.stage_frame.mapToGlobal(QPoint(0, 0))
        rect = QRect(tl.x(), tl.y(), self.stage_frame.width(), self.stage_frame.height())
        if not self._is_fullscreen_stage and not self._is_pip_mode:
            vp = self.watch_left_scroll.viewport()
            if vp is not None and vp.isVisible():
                v_tl = vp.mapToGlobal(QPoint(0, 0))
                v_rect = QRect(v_tl.x(), v_tl.y(), vp.width(), vp.height())
                rect = rect.intersected(v_rect)
                if rect.height() < 90 or rect.width() < 120:
                    return None
        return rect

    def _sync_floating_overlay_owners(self, host_win: QWidget | None = None) -> None:
        """Bind floating Tool overlays to their host window (GWLP_HWNDPARENT) so clicks never bury subtitles."""
        if getattr(self, "_shutting_down", False):
            return
        target = host_win
        if target is None:
            target = self._pip_window if (self._is_pip_mode and self._pip_window is not None) else self.window()
        if target is None or not target.isWindow():
            return
        want_top = bool(self._is_pip_mode and target is self._pip_window)
        base_flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if want_top:
            base_flags |= Qt.WindowType.WindowStaysOnTopHint
        overlays = (
            (getattr(self, "yt_sub_layer", None), False),
            (getattr(self, "lbl_sub_overlay", None), True),
            (getattr(self, "stage_spinner", None), True),
            (getattr(self, "stage_hud", None), True),
        )
        for ov, click_through in overlays:
            if ov is None:
                continue
            try:
                cur_has_top = bool(ov.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
                if ov.parentWidget() is target and cur_has_top == want_top:
                    continue
                was_visible = ov.isVisible()
                ov.setParent(target, base_flags)
                ov.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                ov.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
                if click_through:
                    ov.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                else:
                    ov.setAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                        bool(getattr(ov, "is_locked", False)),
                    )
                if was_visible:
                    ov.show()
            except RuntimeError:
                pass

    def _can_show_floating_subtitle(self) -> bool:
        if self._is_pill_mode:
            return False
        if self._is_pip_mode:
            return self._pip_window is not None and self._pip_window.isVisible() and self.stage_frame.isVisible()
        if not self.isVisible():
            return False
        if self.stack.currentIndex() not in (self.VIEW_WATCH, self.VIEW_FULLSCREEN):
            return False
        win = self.window()
        if win is not None and (not win.isVisible() or win.isMinimized()):
            return False
        if win is not None and not win.isActiveWindow():
            active = QApplication.activeWindow()
            popup = QApplication.activePopupWidget()
            sub_panel = getattr(win, "subsettings_panel", None)
            fx = getattr(win, "audio_effects", None)
            audio_panel = getattr(fx, "panel", None) if fx is not None else None
            eq_dialog = getattr(fx, "eq_dialog", None) if fx is not None else None
            allowed = (win, self.yt_sub_layer, self.lbl_sub_overlay, sub_panel, audio_panel, eq_dialog)

            def _is_owned_by_allowed(widget: QWidget | None) -> bool:
                cur = widget
                hops = 0
                while cur is not None and hops < 12:
                    if cur in allowed:
                        return True
                    cur = cur.parentWidget()
                    hops += 1
                return False

            if popup is not None and (_is_owned_by_allowed(popup) or popup.windowType() == Qt.WindowType.Popup):
                pass
            elif active is not None:
                if not (_is_owned_by_allowed(active) or active.windowType() == Qt.WindowType.Popup):
                    return False
            else:
                # Active window is None: hide when user switched away to another OS app (keep offscreen tests active).
                try:
                    plat = str(QGuiApplication.platformName() or "").strip().lower()
                except Exception:
                    plat = ""
                if plat != "offscreen" and QApplication.applicationState() != Qt.ApplicationState.ApplicationActive:
                    return False
        return self._stage_global_rect() is not None

    def _sync_yt_sub_layer_anchor(self, *, force: bool = False) -> None:
        rect = self._stage_global_rect()
        if rect is None:
            return
        margin = 22 if self._is_fullscreen_stage else (10 if self._is_pip_mode else 16)
        if not force and self._last_sub_anchor_rect == rect and getattr(self.yt_sub_layer, "_current_margin", None) == margin:
            return
        self._last_sub_anchor_rect = QRect(rect)
        self.yt_sub_layer._current_margin = margin
        self.yt_sub_layer.set_anchor_rect(rect)
        if not self.yt_sub_layer.isHidden():
            self.yt_sub_layer._ensure_within_bounds_global()
            if QApplication.activePopupWidget() is None:
                self.yt_sub_layer.raise_()

    def _position_cc_overlay(self) -> None:
        rect = self._stage_global_rect()
        if rect is None or self.lbl_sub_overlay.isHidden():
            return
        max_w = max(280, int(rect.width() * 0.88))
        self.lbl_sub_overlay.setMaximumWidth(max_w)
        self.lbl_sub_overlay.adjustSize()
        margin = 24 if self._is_fullscreen_stage else (10 if self._is_pip_mode else 16)
        x = rect.left() + max(0, (rect.width() - self.lbl_sub_overlay.width()) // 2)
        y = max(rect.top() + 8, rect.bottom() - self.lbl_sub_overlay.height() - margin)
        self.lbl_sub_overlay.move(int(x), int(y))
        if QApplication.activePopupWidget() is None:
            self.lbl_sub_overlay.raise_()

    def _position_stage_loading_overlay(self) -> None:
        sp = getattr(self, "stage_spinner", None)
        if sp is None:
            return
        if not getattr(self, "_stage_loading_active", False) or not self._can_show_floating_subtitle():
            sp.stop_spinning()
            return
        rect = self._stage_global_rect()
        if rect is None:
            sp.stop_spinning()
            return
        x = rect.left() + (rect.width() - sp.width()) // 2
        y = rect.top() + (rect.height() - sp.height()) // 2
        sp.move(int(x), int(y))
        sp.start_spinning()

    def sync_floating_overlays(self, *_args) -> None:
        if getattr(self, "_shutting_down", False) or getattr(self, "yt_sub_layer", None) is None:
            return
        try:
            self._position_stage_loading_overlay()
            mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
            if not self._can_show_floating_subtitle() or mode == "off":
                self.yt_sub_layer.enable_render = False
                self.yt_sub_layer.hide()
                if self.lbl_sub_overlay is not None:
                    self.lbl_sub_overlay.hide()
                return
            if mode == "ai_botube":
                if self.lbl_sub_overlay is not None:
                    self.lbl_sub_overlay.hide()
                if self._ai_cues:
                    self._sync_yt_sub_layer_anchor()
                    self.yt_sub_layer.enable_render = True
                    self.yt_sub_layer.update_position(self.player.position_ms())
            elif mode == "youtube_cc":
                self.yt_sub_layer.enable_render = False
                self.yt_sub_layer.hide()
                if self.lbl_sub_overlay is not None and self.lbl_sub_overlay.text().strip():
                    self.lbl_sub_overlay.show()
                    self._position_cc_overlay()
        except RuntimeError:
            pass

    def hide_floating_overlays(self) -> None:
        layer = getattr(self, "yt_sub_layer", None)
        if layer is not None:
            try:
                layer.enable_render = False
                layer.hide()
            except RuntimeError:
                pass
        lbl = getattr(self, "lbl_sub_overlay", None)
        if lbl is not None:
            try:
                lbl.hide()
            except RuntimeError:
                pass
        sp = getattr(self, "stage_spinner", None)
        if sp is not None:
            try:
                sp.stop_spinning()
            except RuntimeError:
                pass
        hud = getattr(self, "stage_hud", None)
        if hud is not None:
            try:
                hud.dismiss()
            except RuntimeError:
                pass

    def apply_subtitle_style(self, config: dict[str, Any] | None = None) -> None:
        """Sync 100% of BoTube's Subtitle Appearance Studio settings live onto YouTube's SubtitleLayer."""
        layer = getattr(self, "yt_sub_layer", None)
        if self._shutting_down or layer is None:
            return
        cfg = dict(config or {})
        self._sub_style_cfg = cfg

        # Resolve BoTube SubtitleMode (JP / EN / VI / JP_VI / JP_EN / EN_VI / JP_EN_VI / OFF)
        raw_mode = str(cfg.get("mode") or "en_vi").strip().lower()
        try:
            sub_mode = SubtitleMode(raw_mode)
        except Exception:
            sub_mode = SubtitleMode.EN_VI
        # On first sync (before user explicitly toggles OFF inside BoTube's panel), avoid silent blank when AI BoTube is chosen
        if not self._sub_style_initialized and sub_mode == SubtitleMode.OFF:
            sub_mode = SubtitleMode.EN_VI
        self._sub_style_initialized = True

        base_px = max(14, min(56, int(cfg.get("font_size", 24) or 24)))
        if self._is_pip_mode:
            eff_px = max(12, min(20, int(round(base_px * 0.56))))
        elif self._is_fullscreen_stage:
            eff_px = base_px
        else:
            eff_px = max(14, min(32, int(round(base_px * 0.84))))

        layer = self.yt_sub_layer
        if layer.mode != sub_mode:
            layer.set_mode(sub_mode)
        layer.apply_style(
            font_size=eff_px,
            color=str(cfg.get("font_color", "#FFFF00") or "#FFFF00"),
            bg_color=str(cfg.get("bg_color", "#000000") or "#000000"),
            bg_opacity=float(cfg.get("bg_opacity", 0.5) if cfg.get("bg_opacity") is not None else 0.5),
            outline_enabled=bool(cfg.get("outline_enabled", True)),
            outline_width=int(cfg.get("outline_width", 4) or 4),
            outline_color=str(cfg.get("outline_color", "#000000") or "#000000"),
            shadow_enabled=bool(cfg.get("shadow_enabled", True)),
            shadow_alpha=int(cfg.get("shadow_alpha", 160) if cfg.get("shadow_alpha") is not None else 160),
        )
        layer.set_fade_enabled(bool(cfg.get("fade_enabled", True)))
        layer.set_phonetic_enabled(bool(cfg.get("phonetic_enabled", False)))
        layer.set_word_karaoke_enabled(bool(cfg.get("word_karaoke_enabled", False)))
        layer.set_locked(bool(cfg.get("lock_position", False)))
        if hasattr(layer, "_subtitle_effects"):
            layer._subtitle_effects.configure(cfg.get("subtitle_effects"))

        # Update YouTube CC overlay font size proportionally for Watch / Fullscreen / PiP
        cc_px = 24 if self._is_fullscreen_stage else (13 if self._is_pip_mode else 16)
        cc_pad = "10px 22px" if self._is_fullscreen_stage else ("5px 11px" if self._is_pip_mode else "7px 16px")
        self.lbl_sub_overlay.setStyleSheet(
            f"QLabel {{ background: rgba(8, 11, 17, 224); color: #FFFFFF; border: none; border-radius: 9px; "
            f"padding: {cc_pad}; font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; font-size: {cc_px}px; font-weight: 700; }}"
        )
        self.sync_floating_overlays()

    def refresh_ai_availability(self) -> None:
        """Gray out ✨ AI BoTube mode & Regen button whenever Whisper AI is disabled or not installed."""
        ai_ok, _reason = is_bo_ai_subtitle_available(self.profile)
        model = self.combo_sub_mode.model()
        if model is not None:
            for idx in range(self.combo_sub_mode.count()):
                val = str(self.combo_sub_mode.itemData(idx) or "")
                if val == "ai_botube":
                    item = model.item(idx) if hasattr(model, "item") else None
                    if item is not None:
                        item.setEnabled(bool(ai_ok))
        self.btn_ai_sub_gen.setEnabled(bool(ai_ok))
        if not ai_ok:
            cur = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
            if cur == "ai_botube":
                idx_off = self.combo_sub_mode.findData("off")
                if idx_off >= 0:
                    self.combo_sub_mode.blockSignals(True)
                    self.combo_sub_mode.setCurrentIndex(idx_off)
                    self.combo_sub_mode.blockSignals(False)
                self.player.set_subtitles_enabled(False)
                self.hide_floating_overlays()
        cur_after = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
        self.btn_sub_style.setVisible(bool(ai_ok and cur_after == "ai_botube"))

    def sync_to_audio_panel(self, panel) -> None:
        """Display YouTube Online's live Hi-Fi / WASAPI Exclusive status inside BoTube's Audio Studio panel."""
        if panel is None:
            return
        try:
            info = self.player.live_signal_path_info()
            if hasattr(panel, "set_signal_path"):
                panel.set_signal_path(info["source"], info["dsp"], info["output"])
            if hasattr(panel, "set_status"):
                panel.set_status(info["status"], busy=False)
        except Exception:
            pass

    def prepare_benchmark_audio_for(self, benchmark_page) -> None:
        """Fetch lossless audio sample of the active YouTube song so Benchmark Lab measures THIS exact track."""
        stream = self._current_stream
        item = self._current_item
        if benchmark_page is None or stream is None or item is None or not item.video_id:
            return
        # Cancel any stale offline benchmark worker before loading our YouTube audio
        old_w = getattr(benchmark_page, "_worker", None)
        if old_w is not None and hasattr(old_w, "stop"):
            try:
                old_w.stop()
            except Exception:
                pass
            benchmark_page._worker = None
        benchmark_page._generation = int(getattr(benchmark_page, "_generation", 0)) + 1

        self._cleanup_bench_temp_dir()
        tmp_dir = tempfile.mkdtemp(prefix=f"botube-yt-bench-{item.video_id}-")
        self._bench_temp_dir = tmp_dir
        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        vid = item.video_id
        title = item.title or vid
        dur_s = float(stream.duration_sec or item.duration_sec or 0.0)
        # Full track for normal songs <= 8 min; instant 45s lossless excerpt for multi-hour mixes!
        cap_s = 45.0 if dur_s > 480.0 else 0.0
        start_s = min(90.0, dur_s * 0.20) if cap_s > 0.0 else 0.0

        if hasattr(benchmark_page, "lbl_source"):
            benchmark_page.lbl_source.setText(
                tr_pair(f"Đang nạp âm thanh YouTube: {title}…", f"Loading YouTube audio: {title}…")
            )
        if hasattr(benchmark_page, "busy_bar"):
            benchmark_page.busy_bar.show()
        if hasattr(benchmark_page, "btn_run"):
            benchmark_page.btn_run.setEnabled(False)

        def _on_bench_audio_ready(audio_path: Any) -> None:
            p = str(audio_path or "").strip()
            if p and hasattr(benchmark_page, "set_source_file"):
                benchmark_page.set_source_file(p, auto_run=True)

        def _on_bench_audio_err(msg: str) -> None:
            if hasattr(benchmark_page, "busy_bar"):
                benchmark_page.busy_bar.hide()
            if hasattr(benchmark_page, "btn_run"):
                benchmark_page.btn_run.setEnabled(True)
            if hasattr(benchmark_page, "lbl_verdict_headline"):
                benchmark_page.lbl_verdict_headline.setText(
                    tr_pair(f"Không nạp được luồng YouTube để đo kiểm: {msg}", f"Failed to fetch YouTube audio for benchmark: {msg}")
                )

        self._run_async(
            "bench_audio",
            lambda procs: self.client.download_temp_audio_for_ai(
                vid,
                stream,
                tmp_dir,
                title=title,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
                max_duration_sec=cap_s,
                start_sec=start_s,
            ),
            on_ok=_on_bench_audio_ready,
            on_err=_on_bench_audio_err,
            pass_processes=True,
        )

    def _cleanup_bench_temp_dir(self) -> None:
        tmp = self._bench_temp_dir
        self._bench_temp_dir = None
        if tmp:
            try:
                shutil.rmtree(tmp, ignore_errors=True)
            except Exception:
                pass

    def on_audio_profile_changed(self) -> None:
        """Seamlessly re-apply live BoTube Audio Studio profile (EQ / Preset / DAC / Exclusive)."""
        self.player.reapply_audio_profile()

    def _on_sub_mode_changed(self) -> None:
        mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
        ai_ok, _reason = is_bo_ai_subtitle_available(self.profile)
        if mode == "ai_botube" and not ai_ok:
            self.refresh_ai_availability()
            self.status_message.emit(
                tr_pair(
                    "AI Whisper đang tắt hoặc chưa được cài trong Cài đặt BoTube / Tài khoản YouTube.",
                    "Whisper AI is disabled or not installed in BoTube Settings / YouTube Account.",
                )
            )
            return
        self.profile.set_pref("subtitle_mode", mode)
        self.btn_sub_style.setVisible(mode == "ai_botube")
        if mode == "off":
            self.combo_sub_lang.hide()
            self.player.set_subtitles_enabled(False)
            self.hide_floating_overlays()
        elif mode == "youtube_cc":
            self.yt_sub_layer.enable_render = False
            self.yt_sub_layer.hide()
            self.combo_sub_lang.setVisible(self.combo_sub_lang.count() > 0)
            self._load_selected_youtube_cc()
        elif mode == "ai_botube":
            self.combo_sub_lang.hide()
            self.lbl_sub_overlay.hide()
            self.player.set_subtitles([], enabled=False)
            if self._current_item is None:
                return
            vid = self._current_item.video_id
            if self._ai_cues and self._ai_cues_vid == vid:
                self._apply_ai_cues_for_mode("ai_botube")
            else:
                cached = load_cached_ai_subtitles(vid)
                if cached:
                    self._ai_cues = cached
                    self._ai_cues_vid = vid
                    self._apply_ai_cues_for_mode("ai_botube")
                else:
                    self._start_ai_subtitle_generation(force_regen=False)

    def _apply_ai_cues_for_mode(self, _mode: str = "ai_botube") -> None:
        """Load AI cues into BoTube's real SubtitleLayer so 100% of BoTube Subtitle Studio controls display."""
        self._sync_floating_overlay_owners()
        if callable(self._sub_style_provider):
            try:
                self.apply_subtitle_style(self._sub_style_provider())
            except Exception:
                pass
        segments = [
            {
                "start": int(c.start_ms),
                "end": int(c.end_ms),
                "orig": c.orig or c.text,
                "en": c.en,
                "vi": c.vi,
            }
            for c in (self._ai_cues or [])
        ]
        self.lbl_sub_overlay.hide()
        self.player.set_subtitles([], enabled=False)
        self.yt_sub_layer.load_subtitles(segments)
        if self.yt_sub_layer.mode == SubtitleMode.OFF:
            self.yt_sub_layer.set_mode(SubtitleMode.EN_VI)
        self.sync_floating_overlays()

    def _on_ai_sub_btn_clicked(self) -> None:
        """Regenerate Whisper AI subtitles on demand (always force_regen when AI is available)."""
        ai_ok, _reason = is_bo_ai_subtitle_available(self.profile)
        if not ai_ok or self._current_item is None or not self._current_item.video_id:
            return
        self._start_ai_subtitle_generation(force_regen=True)

    def _start_ai_subtitle_generation(self, *, force_regen: bool = False) -> None:
        """Download ONLY compact temp audio, reuse BoTube AIWorker, cache JSON to disk & delete temp audio!"""
        if self._current_item is None or not self._current_item.video_id:
            return
        vid = self._current_item.video_id
        title = self._current_item.title or vid

        if not force_regen:
            cached = load_cached_ai_subtitles(vid)
            if cached:
                self._ai_cues = cached
                self._ai_cues_vid = vid
                mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "ai_botube"))
                if mode != "ai_botube":
                    idx = self.combo_sub_mode.findData("ai_botube")
                    if idx >= 0:
                        self.combo_sub_mode.blockSignals(True)
                        self.combo_sub_mode.setCurrentIndex(idx)
                        self.combo_sub_mode.blockSignals(False)
                self.btn_sub_style.setVisible(True)
                self._apply_ai_cues_for_mode("ai_botube")
                self.retranslate(get_language())
                self.status_message.emit(tr_pair("⚡ Đã nạp AI Sub từ bộ nhớ đệm ổ cứng!", "⚡ Loaded cached AI Subtitles from disk!"))
                return

        self._cancel_ai_subtitle_job()
        self._ai_gen_vid = vid
        self._ai_gen_title = title
        self._ai_temp_dir = tempfile.mkdtemp(prefix=f"botube-yt-ai-{vid}-")

        self.ai_progress.setValue(8)
        self.lbl_ai_status.setText(tr_pair("🤖 Bước 1/2: Đang tải audio nền (tự xóa sau khi xong)…", "🤖 Step 1/2: Fetching temp audio (auto-deleted after)…"))
        self.ai_sub_bar.show()

        stream = self._current_stream if (self._current_stream and self._current_stream.video_id == vid) else None
        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        tmp_dir = self._ai_temp_dir

        self._run_async(
            "ai_audio_dl",
            lambda procs: self.client.download_temp_audio_for_ai(
                vid,
                stream,
                tmp_dir,
                title=title,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
            ),
            on_ok=lambda audio_path: self._run_bo_ai_worker_on_temp_audio(vid, title, str(audio_path)),
            on_err=self._on_ai_sub_failed,
            pass_processes=True,
        )

    def _run_bo_ai_worker_on_temp_audio(self, vid: str, title: str, temp_audio_path: str) -> None:
        if vid != self._ai_gen_vid:
            self._cleanup_ai_temp_dir()
            return
        skip_tr = not bool(self.profile.get_pref("allow_ai_translate", True))
        self.ai_progress.setValue(20)
        self.lbl_ai_status.setText(
            tr_pair(
                "🤖 Bước 2/2: Đang nhận diện lời gốc bằng Whisper (không gọi dịch AI)…"
                if skip_tr
                else "🤖 Bước 2/2: Đang tách lời & dịch song ngữ AI…",
                "🤖 Step 2/2: Transcribing original lyrics with Whisper (no AI translate)…"
                if skip_tr
                else "🤖 Step 2/2: Generating & translating AI subtitles…",
            )
        )
        try:
            out_dir = str(self._ai_temp_dir or online_ai_sub_cache_dir())
            worker = create_youtube_ai_worker(
                media_id=f"yt_{vid}",
                input_path=temp_audio_path,
                output_dir=out_dir,
                skip_translate=skip_tr,
                parent=self,
            )
            worker._ai_temp_dir = self._ai_temp_dir
            worker.progress.connect(lambda p, m, w=worker: self._on_ai_sub_progress(p, m, w))
            worker.data_ready.connect(lambda _mid, segs, v=vid, t=title, w=worker: self._on_ai_sub_finished(v, t, segs, w))
            worker.failed.connect(lambda _mid, err, w=worker: self._on_ai_sub_failed(err, w))
            worker.finished.connect(lambda w=worker: self._on_ai_worker_thread_exited(w))
            self._ai_worker = worker
            self._retiring_ai_workers.add(worker)
            worker.start()
            # Keep Whisper/NLLB at BELOW_NORMAL CPU priority so live 1080p GPU video + WASAPI audio stay silky smooth!
            QTimer.singleShot(450, self, lambda w=worker: self._lower_ai_worker_priority(w))
        except Exception as err:
            self._on_ai_sub_failed(str(err))

    def _on_ai_worker_thread_exited(self, worker) -> None:
        """Reclaim AI worker refs cleanly once the isolated child OS process has exited."""
        self._retiring_ai_workers.discard(worker)
        if self._ai_worker is worker:
            self._ai_worker = None
        w_tmp = getattr(worker, "_ai_temp_dir", None)
        if w_tmp and w_tmp != self._ai_temp_dir:
            self._cleanup_ai_temp_dir(w_tmp)
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        trim_process_memory()

    @staticmethod
    def _lower_ai_worker_priority(worker) -> None:
        try:
            proc = getattr(worker, "_process", None)
            pid = getattr(proc, "pid", None)
            if pid:
                import psutil
                psutil.Process(int(pid)).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass

    def _on_ai_sub_progress(self, percent: int, message: str, worker=None) -> None:
        if worker is not None and worker is not self._ai_worker:
            return
        pct = max(20, min(99, int(percent or 20)))
        self.ai_progress.setValue(pct)
        if message:
            self.lbl_ai_status.setText(f"🤖 {message} ({pct}%)")
        if not self.ai_sub_bar.isVisible():
            self.ai_sub_bar.show()

    def _on_ai_sub_finished(self, vid: str, title: str, segments: list[Any], worker=None) -> None:
        if worker is not None and worker is not self._ai_worker:
            # Stale cancelled worker: clean ONLY its own temp dir; never touch the active job's bar or dir!
            self._cleanup_ai_temp_dir(getattr(worker, "_ai_temp_dir", None))
            return
        self._ai_worker = None
        self._cleanup_ai_temp_dir(getattr(worker, "_ai_temp_dir", None) or self._ai_temp_dir)
        self.ai_sub_bar.hide()

        cues = serialize_ai_segments_to_cues(segments)
        del segments
        if not cues:
            trim_process_memory()
            self.status_message.emit(tr_pair("AI không phát hiện lời thoại/ca từ trong video này.", "AI detected no lyrics or speech in this video."))
            return

        save_cached_ai_subtitles(vid, cues, title=title)
        if self._current_item is not None and self._current_item.video_id == vid:
            self._ai_cues = cues
            self._ai_cues_vid = vid
            cur_mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
            if cur_mode != "ai_botube":
                idx = self.combo_sub_mode.findData("ai_botube")
                if idx >= 0:
                    self.combo_sub_mode.blockSignals(True)
                    self.combo_sub_mode.setCurrentIndex(idx)
                    self.combo_sub_mode.blockSignals(False)
                self.profile.set_pref("subtitle_mode", "ai_botube")
            self.combo_sub_lang.hide()
            self.btn_sub_style.setVisible(True)
            self._apply_ai_cues_for_mode("ai_botube")
            self.retranslate(get_language())
        trim_process_memory()
        self.status_message.emit(
            tr_pair(
                f"✅ Đã tạo & lưu AI Sub ({len(cues)} câu) — đã giải phóng RAM & dọn file tạm!",
                f"✅ Saved AI Subtitles ({len(cues)} cues) — RAM released & temp audio cleaned!",
            )
        )

    def _on_ai_sub_failed(self, err_msg: str, worker=None) -> None:
        if worker is not None and worker is not self._ai_worker:
            self._cleanup_ai_temp_dir(getattr(worker, "_ai_temp_dir", None))
            return
        self._ai_worker = None
        self._cleanup_ai_temp_dir(getattr(worker, "_ai_temp_dir", None) or self._ai_temp_dir)
        self.ai_sub_bar.hide()
        trim_process_memory()
        first_line = str(err_msg or "").strip().splitlines()
        short = first_line[-1][:140] if first_line else "AI Error"
        self.status_message.emit(tr_pair(f"⚠️ Không tạo được AI Sub: {short}", f"⚠️ AI Subtitle failed: {short}"))

    def _cancel_ai_subtitle_job(self, *, blocking: bool = False) -> None:
        self._ai_gen_vid = ""
        prev_dl = self._workers.pop("ai_audio_dl", None)
        if prev_dl is not None:
            prev_dl.cancel()
        workers_to_stop = list(self._retiring_ai_workers)
        if self._ai_worker is not None and self._ai_worker not in workers_to_stop:
            workers_to_stop.append(self._ai_worker)
        self._ai_worker = None
        for w in workers_to_stop:
            try:
                if blocking:
                    if hasattr(w, "stop"):
                        w.stop()
                    else:
                        w.requestInterruption()
                        w.wait(1500)
                else:
                    if hasattr(w, "cancel"):
                        w.cancel()
                    else:
                        w.requestInterruption()
            except Exception:
                pass
        if blocking:
            for w in workers_to_stop:
                self._cleanup_ai_temp_dir(getattr(w, "_ai_temp_dir", None))
            self._retiring_ai_workers.clear()
            self._cleanup_ai_temp_dir()
        else:
            # Detach current temp dir reference so a newly started job creates a fresh one safely
            if not workers_to_stop:
                self._cleanup_ai_temp_dir()
            else:
                self._ai_temp_dir = None
        self.ai_sub_bar.hide()
        trim_process_memory()

    def _cleanup_ai_temp_dir(self, target_dir: str | None = None) -> None:
        tmp = target_dir if target_dir is not None else self._ai_temp_dir
        if tmp and tmp == self._ai_temp_dir:
            self._ai_temp_dir = None
        if tmp:
            try:
                shutil.rmtree(tmp, ignore_errors=True)
            except Exception:
                pass

    def _on_sub_lang_changed(self) -> None:
        trk = self.combo_sub_lang.currentData()
        if isinstance(trk, OnlineSubtitleTrack):
            self.profile.set_pref("subtitle_lang", trk.lang_code)
            if self.combo_sub_mode.currentData() == "youtube_cc":
                self._load_selected_youtube_cc()

    def _load_selected_youtube_cc(self) -> None:
        trk = self.combo_sub_lang.currentData()
        if not isinstance(trk, OnlineSubtitleTrack):
            self.player.set_subtitles([], enabled=False)
            self.lbl_sub_overlay.hide()
            if self._current_stream is not None:
                self.status_message.emit(tr_pair("Video này chưa có phụ đề CC — hãy chọn ✨ AI BoTube để tự tạo!", "No YouTube CC — select ✨ BoTube AI to auto-generate!"))
            return
        def _on_cc_ready(cues: list[OnlineSubtitleCue]) -> None:
            if cues:
                self.player.set_subtitles(cues, enabled=True, display_mode="orig_only")
            else:
                self.player.set_subtitles([], enabled=False)
                self.status_message.emit(
                    tr_pair(
                        "Không tải được phụ đề CC từ YouTube — hãy thử chọn ✨ AI BoTube.",
                        "Could not load YouTube CC captions — try ✨ BoTube AI instead.",
                    )
                )

        def _on_cc_err(_m: str) -> None:
            self.player.set_subtitles([], enabled=False)
            self.status_message.emit(
                tr_pair(
                    "Không tải được phụ đề CC từ YouTube — hãy thử chọn ✨ AI BoTube.",
                    "Could not load YouTube CC captions — try ✨ BoTube AI instead.",
                )
            )

        self._run_async(
            "subtitle_cc",
            lambda: self.client.fetch_subtitle_cues(trk),
            on_ok=_on_cc_ready,
            on_err=_on_cc_err,
        )

    def _on_subtitle_text_changed(self, text: str) -> None:
        if getattr(self, "_shutting_down", False) or getattr(self, "lbl_sub_overlay", None) is None:
            return
        clean = str(text or "").strip()
        mode = self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off"))
        if clean and mode == "youtube_cc":
            plain_lines = re.sub(r"<[^>]+>", "", clean.replace("<br>", "\n")).splitlines()
            longest = max((len(ln.strip()) for ln in plain_lines), default=0)
            wrap_threshold = 72 if self._is_fullscreen_stage else 56
            self.lbl_sub_overlay.setWordWrap(longest > wrap_threshold)
            self.lbl_sub_overlay.setText(clean)
            if self._can_show_floating_subtitle():
                self.lbl_sub_overlay.show()
                self._position_cc_overlay()
            else:
                self.lbl_sub_overlay.hide()
        else:
            self.lbl_sub_overlay.setText("")
            self.lbl_sub_overlay.hide()

    def _on_audio_status_changed(self, label: str) -> None:
        self.lbl_audio_badge.setObjectName("ytAudioBadge")
        eff_lite = bool(self._ultra_lite_mode or self.profile.get_pref("audio_passthrough", False))
        self.lbl_audio_badge.setProperty("lite", "true" if eff_lite else "false")
        self.lbl_audio_badge.setText(label)
        self.lbl_audio_badge.style().unpolish(self.lbl_audio_badge)
        self.lbl_audio_badge.style().polish(self.lbl_audio_badge)
        self._update_audio_stage_badge(label)
        if self._current_item is not None:
            self.lbl_mini_sub.setText(f"{self._current_item.channel_name or 'YouTube'} · {label}")
        self._sync_pill_meta()

    def _on_buffering_changed(self, buffering: bool) -> None:
        self._stage_loading_active = bool(buffering)
        bridge = getattr(self, "_yt_sub_bridge", None)
        if bridge is not None and hasattr(bridge, "notify_buffering"):
            try:
                bridge.notify_buffering(bool(buffering))
            except Exception:
                pass
        if buffering:
            txt = (
                tr_pair("Đang tải luồng…", "Buffering…")
                if self.player.effective_direct_audio
                else tr_pair("Đang nạp bộ đệm Hi-Fi…", "Buffering Hi-Fi…")
            )
            self.lbl_buffering.setText(txt)
            self.lbl_buffering.show()
            self._position_stage_loading_overlay()
        else:
            self.lbl_buffering.hide()
            sp = getattr(self, "stage_spinner", None)
            if sp is not None:
                sp.stop_spinning()

    def _on_player_error(self, msg: str) -> None:
        self.status_message.emit(f"YouTube Online: {msg}")

    def _on_autoplay_toggled(self, checked: bool) -> None:
        self._autoplay = bool(checked)
        self.profile.set_pref("autoplay", self._autoplay)

    def _on_shuffle_toggled(self, checked: bool) -> None:
        self._shuffle_queue = bool(checked)
        button_icon(self.btn_q_shuffle, "shuffle", "Shuffle", color=ACCENT if checked else MUTED, size=15)

    def _on_repeat_toggled(self, checked: bool) -> None:
        self._repeat_mode = bool(checked)
        button_icon(self.btn_q_repeat, "repeat", "Repeat", color=ACCENT if checked else MUTED, size=15)

    def _toggle_cinema_mode(self, checked: bool) -> None:
        self._cinema_mode = bool(checked)
        self.profile.set_pref("cinema_mode", self._cinema_mode)
        self.watch_right_panel.setVisible(not checked)
        self._last_stage_target_h = 0
        self._sync_stage_frame_geometry()
        QTimer.singleShot(0, self, self._sync_stage_frame_geometry)

    def _sync_pill_meta(self) -> None:
        if self._pill_window is None:
            return
        title = self._current_item.title if self._current_item else "YouTube Hi-Fi"
        badge = self.lbl_audio_badge.text() or (self._current_item.channel_name if self._current_item else "YouTube")
        self._pill_window.update_meta(title, badge, self.player.is_playing)
        if self._current_item and self._current_item.thumbnail_url:
            self._thumbs.load(self._current_item.thumbnail_url, self._pill_window.lbl_art, QSize(42, 42), radius=21)

    def toggle_pill_mode(self) -> None:
        """Toggle BoTube's signature Dynamic Island Pill (Viên thuốc) for YouTube Online."""
        if self._is_pill_mode:
            self.exit_pill_mode()
            return
        if self._is_fullscreen_stage:
            self.exit_fullscreen_stage()
        if self._is_pip_mode:
            self.exit_mini_player()
        if self._pill_window is None:
            pill = _YouTubePillWindow(None)
            pill.prev_requested.connect(self.play_previous)
            pill.play_pause_requested.connect(self.toggle_play_pause)
            pill.next_requested.connect(lambda *_a: self.play_next(force_related=True))
            pill.pip_switch_requested.connect(self._switch_pill_to_pip)
            pill.restore_requested.connect(self.exit_pill_mode)
            self._pill_window = pill

        self._is_pill_mode = True
        self.hide_floating_overlays()
        self._sync_pill_meta()
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            self._pill_window.move(
                geo.left() + (geo.width() - self._pill_window.width()) // 2,
                geo.top() + 14,
            )
        win = self.window()
        self._pre_pill_was_maximized = bool(win.isMaximized()) if win is not None else False
        if win is not None and win.isVisible():
            win.hide()
        self._pill_window.show()
        self._pill_window.raise_()

    def _switch_pill_to_pip(self) -> None:
        self.exit_pill_mode()
        self.toggle_mini_player()

    def exit_pill_mode(self) -> None:
        if not self._is_pill_mode:
            return
        self._is_pill_mode = False
        if self._pill_window is not None:
            self._pill_window.hide()
        if not self._shutting_down:
            win = self.window()
            if win is not None:
                if getattr(self, "_pre_pill_was_maximized", False):
                    win.showMaximized()
                else:
                    win.show()
                    if win.isMinimized():
                        win.showNormal()
                win.unsetCursor()
                win.setCursor(Qt.CursorShape.ArrowCursor)
                win.raise_()
                win.activateWindow()
            QTimer.singleShot(0, self, self._sync_stage_frame_geometry)
            QTimer.singleShot(60, self, self.sync_floating_overlays)
            if not self.isVisible() and self._window_filter_host is not None:
                try:
                    self._window_filter_host.removeEventFilter(self)
                except Exception:
                    pass
                self._window_filter_host = None

    def toggle_mini_player(self) -> None:
        """Toggle isolated floating always-on-top YouTube PiP Mini-Player (zero video/audio drop!)."""
        if self._is_pip_mode:
            self.exit_mini_player()
            return
        if self._is_pill_mode:
            self.exit_pill_mode()
        if self._is_fullscreen_stage:
            self.exit_fullscreen_stage()
        if self._pip_window is None:
            pip = _YouTubeMiniPlayerWindow(None)
            pip.prev_requested.connect(self.play_previous)
            pip.play_pause_requested.connect(self.toggle_play_pause)
            pip.next_requested.connect(lambda *_a: self.play_next(force_related=True))
            pip.restore_requested.connect(self.exit_mini_player)
            self._pip_window = pip

        self._is_pip_mode = True
        self._watch_left_lay.removeWidget(self.stage_frame)
        self.stage_frame.setMinimumHeight(0)
        self.stage_frame.setMaximumHeight(16777215)
        self._pip_window.stage_lay.addWidget(self.stage_frame)
        self.stage_frame.show()
        if self._current_item is not None:
            self._pip_window.set_title(self._current_item.title or self._current_item.video_id)
        self._pip_window.set_playing(self.player.is_playing)
        # Position cleanly at bottom-right of primary screen
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            self._pip_window.move(
                geo.right() - self._pip_window.width() - 20,
                geo.bottom() - self._pip_window.height() - 20,
            )
        self._pip_window.installEventFilter(self)
        self._pip_window.show()
        self._pip_window.raise_()
        self._sync_floating_overlay_owners(self._pip_window)
        self.apply_subtitle_style(self._sub_style_cfg)
        button_icon(self.btn_pip_mini, "picture-in-picture-2", tr_pair("Đang ở Mini-Player (bấm để thu về)", "In Mini-Player (click to restore)"), color=ACCENT, size=15)

    def exit_mini_player(self) -> None:
        if not self._is_pip_mode:
            return
        self._is_pip_mode = False
        if self._pip_window is not None:
            try:
                self._pip_window.removeEventFilter(self)
            except Exception:
                pass
            self._pip_window.stage_lay.removeWidget(self.stage_frame)
            self._pip_window.hide()
        self.stage_frame.setStyleSheet("")
        self._watch_left_lay.insertWidget(0, self.stage_frame)
        self.stage_frame.show()
        self._last_stage_target_h = 0
        if not self._shutting_down:
            self._sync_stage_frame_geometry()
            self._sync_floating_overlay_owners(self.window())
            self.apply_subtitle_style(self._sub_style_cfg)
            button_icon(self.btn_pip_mini, "picture-in-picture-2", tr_pair("Chế độ Mini-Player nổi", "Floating Mini-Player"), color=TEXT, size=15)
            win = self.window()
            if win is not None:
                if win.isMinimized():
                    if bool(win.windowState() & Qt.WindowState.WindowMaximized):
                        win.showMaximized()
                    else:
                        win.showNormal()
                win.raise_()
                win.activateWindow()
            QTimer.singleShot(0, self, self._sync_stage_frame_geometry)
            QTimer.singleShot(60, self, self.sync_floating_overlays)
            if not self.isVisible() and self._window_filter_host is not None:
                try:
                    self._window_filter_host.removeEventFilter(self)
                except Exception:
                    pass
                self._window_filter_host = None

    def _toggle_fullscreen_stage(self) -> None:
        win = self.window()
        if win is None:
            return
        if self._is_pip_mode:
            self.exit_mini_player()
        if self._is_fullscreen_stage:
            self.exit_fullscreen_stage()
        else:
            # Never enter blank black fullscreen when browsing Home / Library / Channel without an active watch view
            if self._current_item is None or self.stack.currentIndex() not in (self.VIEW_WATCH, self.VIEW_FULLSCREEN):
                return
            self._is_fullscreen_stage = True
            self._pre_fs_view_idx = self.stack.currentIndex()
            self._pre_fs_was_maximized = bool(win.isMaximized())
            if hasattr(win, "mouse_hide_timer") and win.mouse_hide_timer.isActive():
                win.mouse_hide_timer.stop()
            win.unsetCursor()
            self.top_bar.hide()
            self.sub_nav.hide()
            self.mini_bar.hide()

            # Reparent ONLY stage_frame (100% GPU full screen) + compact 84px auto-hiding ctrl_box below!
            self._watch_left_lay.removeWidget(self.stage_frame)
            self._watch_left_lay.removeWidget(self.ctrl_box)
            self.stage_frame.setMinimumHeight(0)
            self.stage_frame.setMaximumHeight(16777215)
            self.stage_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.stage_frame.setStyleSheet("QFrame#ytStageFrame { background: #000000; border: none; border-radius: 0px; }")
            self.ctrl_box.setObjectName("ytWatchControlsFS")
            self.ctrl_box.setFixedHeight(84)
            self.ctrl_box.style().unpolish(self.ctrl_box)
            self.ctrl_box.style().polish(self.ctrl_box)

            self.fullscreen_lay.addWidget(self.stage_frame, 1)
            self.fullscreen_lay.addWidget(self.ctrl_box, 0)
            self.ctrl_box.show()
            self.video_widget.setMouseTracking(True)
            self.video_widget.installEventFilter(self)
            if hasattr(self.video_widget, "videoWidget"):
                self.video_widget.videoWidget().installEventFilter(self)

            self.lbl_sub_overlay.setObjectName("ytSubOverlayFS")
            self.player.set_subtitle_fullscreen(True)
            self.apply_subtitle_style(self._sub_style_cfg)

            self.stack.setCurrentIndex(self.VIEW_FULLSCREEN)
            if hasattr(win, "sidebar_container"):
                win.sidebar_container.hide()
            if hasattr(win, "playback_bar"):
                win.playback_bar.hide()
            win.showFullScreen()
            button_icon(self.btn_fs, "minimize", "Exit Fullscreen", color=ACCENT, size=15)
            self._fs_hide_timer.start()
            QTimer.singleShot(80, self, self.sync_floating_overlays)

    def _wake_fs_controls(self) -> None:
        if not self._is_fullscreen_stage:
            return
        was_hidden = self.ctrl_box.isHidden()
        self.ctrl_box.show()
        self.ctrl_box.raise_()
        self.unsetCursor()
        self.video_widget.unsetCursor()
        if hasattr(self.video_widget, "videoWidget"):
            self.video_widget.videoWidget().setCursor(Qt.CursorShape.PointingHandCursor)
        win = self.window()
        if win is not None:
            win.unsetCursor()
            bar = getattr(win, "ai_progress_bar", None)
            if bar is not None and bar._state != "idle":
                bar.resume_with_controls(animate=True)
        if was_hidden:
            self.sync_floating_overlays()
        self._fs_hide_timer.start()

    def _hide_fs_controls_if_idle(self) -> None:
        if not self._is_fullscreen_stage:
            return
        win = self.window()
        bar = getattr(win, "ai_progress_bar", None) if win is not None else None
        if (
            self.ctrl_box.underMouse()
            or QApplication.activePopupWidget() is not None
            or (bar is not None and bar.isVisible() and bar.underMouse())
        ):
            self._fs_hide_timer.start()
            return
        if bar is not None:
            bar.suspend_for_controls_hide()
        self.ctrl_box.hide()
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.video_widget.setCursor(Qt.CursorShape.BlankCursor)
        if hasattr(self.video_widget, "videoWidget"):
            self.video_widget.videoWidget().setCursor(Qt.CursorShape.BlankCursor)
        self.sync_floating_overlays()

    def exit_fullscreen_stage(self) -> None:
        if not self._is_fullscreen_stage:
            return
        self._is_fullscreen_stage = False
        self._fs_hide_timer.stop()
        self.unsetCursor()
        self.video_widget.unsetCursor()
        if hasattr(self.video_widget, "videoWidget"):
            self.video_widget.videoWidget().setCursor(Qt.CursorShape.PointingHandCursor)
        try:
            self.video_widget.removeEventFilter(self)
            if hasattr(self.video_widget, "videoWidget"):
                self.video_widget.videoWidget().removeEventFilter(self)
        except Exception:
            pass
        win = self.window()

        # Restore stage_frame + ctrl_box back into Watch column
        self.fullscreen_lay.removeWidget(self.stage_frame)
        self.fullscreen_lay.removeWidget(self.ctrl_box)
        self.stage_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stage_frame.setStyleSheet("")
        self.ctrl_box.setObjectName("ytWatchControls")
        self.ctrl_box.setFixedHeight(84)
        self.ctrl_box.style().unpolish(self.ctrl_box)
        self.ctrl_box.style().polish(self.ctrl_box)
        self._watch_left_lay.insertWidget(0, self.stage_frame)
        self._watch_left_lay.insertWidget(1, self.ctrl_box)
        self.ctrl_box.show()

        if getattr(self, "lbl_sub_overlay", None) is not None:
            self.lbl_sub_overlay.setObjectName("ytSubOverlay")
            self.lbl_sub_overlay.style().polish(self.lbl_sub_overlay)
        self.player.set_subtitle_fullscreen(False)
        if not self._shutting_down:
            self.apply_subtitle_style(self._sub_style_cfg)

        self.top_bar.show()
        self.sub_nav.show()
        self.watch_right_panel.setVisible(not self._cinema_mode)
        self.stack.setCurrentIndex(self.VIEW_WATCH)
        if win is not None and not self._shutting_down:
            if hasattr(win, "mouse_hide_timer") and win.mouse_hide_timer.isActive():
                win.mouse_hide_timer.stop()
            if win.isFullScreen():
                if getattr(self, "_pre_fs_was_maximized", False):
                    win.showMaximized()
                else:
                    win.showNormal()
            if hasattr(win, "playback_bar"):
                win.playback_bar.hide()
            win.unsetCursor()
            win.setCursor(Qt.CursorShape.ArrowCursor)
            bar = getattr(win, "ai_progress_bar", None)
            if bar is not None and bar._state != "idle":
                bar.resume_with_controls(animate=False)
        self._last_stage_target_h = 0
        if not self._shutting_down:
            self._sync_stage_frame_geometry()
            QTimer.singleShot(0, self, self._sync_stage_frame_geometry)
            QTimer.singleShot(60, self, self.sync_floating_overlays)
            if not self.isVisible() and self._window_filter_host is not None:
                try:
                    self._window_filter_host.removeEventFilter(self)
                except Exception:
                    pass
                self._window_filter_host = None
        button_icon(self.btn_fs, "maximize", "Fullscreen", color=TEXT, size=15)

    def _update_mini_bar_visibility(self) -> None:
        show_mini = (
            self._current_item is not None
            and self.player.is_loaded
            and self.stack.currentIndex() not in (self.VIEW_WATCH, self.VIEW_FULLSCREEN)
        )
        self.mini_bar.setVisible(show_mini)

    # =================================================================
    # LOCAL PROFILE ACTIONS (SUBSCRIBE, LIKE, SAVE PLAYLIST, DOWNLOAD)
    # =================================================================

    def _refresh_subscribe_button_text(self, lang: str | None = None) -> None:
        lg = lang or get_language()
        if self.btn_subscribe.isChecked():
            lbl = tr_pair(" Đã đăng ký", " Subscribed", lg)
            button_icon(self.btn_subscribe, "check", lbl.strip(), color=TEXT, size=14, icon_only=False)
            self.btn_subscribe.setText(lbl)
        else:
            self.btn_subscribe.setIcon(QIcon())
            self.btn_subscribe.setIconSize(QSize(0, 0))
            self.btn_subscribe.setText(tr_pair("Đăng ký", "Subscribe", lg))
        if self.btn_chan_page_sub.isChecked():
            lbl_c = tr_pair(" Đã đăng ký", " Subscribed", lg)
            button_icon(self.btn_chan_page_sub, "check", lbl_c.strip(), color=TEXT, size=14, icon_only=False)
            self.btn_chan_page_sub.setText(lbl_c)
        else:
            self.btn_chan_page_sub.setIcon(QIcon())
            self.btn_chan_page_sub.setIconSize(QSize(0, 0))
            self.btn_chan_page_sub.setText(tr_pair("Đăng ký", "Subscribe", lg))

    def _toggle_subscribe_current(self) -> None:
        if self._current_item is None or not self._current_item.channel_id:
            self.btn_subscribe.setChecked(False)
            return
        avatar = self._current_watch.channel_avatar if self._current_watch else self._current_item.channel_avatar
        subbed = self.profile.toggle_subscription(
            self._current_item.channel_id,
            self._current_item.channel_name,
            avatar,
        )
        self.btn_subscribe.setChecked(subbed)
        self._refresh_subscribe_button_text()

    def _toggle_like_current(self) -> None:
        if self._current_item is None:
            self.btn_like.setChecked(False)
            return
        liked = self.profile.toggle_like(self._current_item)
        self.btn_like.setChecked(liked)
        self.retranslate(get_language())

    def _toggle_watch_later_current(self) -> None:
        if self._current_item is None:
            self.btn_watch_later.setChecked(False)
            return
        saved = self.profile.toggle_watch_later(self._current_item)
        self.btn_watch_later.setChecked(saved)
        self.retranslate(get_language())
        self.status_message.emit(
            tr_pair("🕒 Đã thêm vào Xem sau (YouTube Online)", "🕒 Added to Watch Later (YouTube Online)")
            if saved
            else tr_pair("Đã bỏ khỏi Xem sau", "Removed from Watch Later")
        )

    def _open_save_playlist_menu(self) -> None:
        if self._current_item is None:
            return
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #161F2D; color: #EDF3FA; border: 1px solid #354962; padding: 4px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 5px; }"
            "QMenu::item:selected { background: #234C41; color: #A9F1D9; }"
        )
        for pl in self.profile.list_playlists():
            act = menu.addAction(f"🎵  {pl.get('name', 'Playlist')}")
            act.triggered.connect(lambda _c=False, pid=pl["id"]: self._save_current_to_playlist(pid))
        menu.addSeparator()
        act_new = menu.addAction(tr_pair("+ Tạo Playlist Online mới…", "+ Create New Online Playlist…"))
        act_new.triggered.connect(self._create_playlist_with_current)
        menu.exec(self.btn_save_pl.mapToGlobal(QPoint(0, self.btn_save_pl.height())))

    def _save_current_to_playlist(self, playlist_id: str) -> None:
        if self._current_item is None:
            return
        added = self.profile.add_item_to_playlist(playlist_id, self._current_item)
        self.status_message.emit(
            tr_pair("Đã lưu vào Playlist Online!", "Saved to Online Playlist!")
            if added
            else tr_pair("Video đã có trong Playlist này.", "Video is already in this playlist.")
        )

    def _create_playlist_with_current(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            tr_pair("Tạo Playlist Online", "New Online Playlist"),
            tr_pair("Nhập tên Playlist:", "Playlist name:"),
        )
        if ok and name.strip():
            items = [self._current_item] if self._current_item is not None else []
            self.profile.create_playlist(name.strip(), items=items)
            self.status_message.emit(tr_pair(f"Đã tạo Playlist “{name.strip()}”.", f"Created playlist “{name.strip()}”."))

    def _download_current_video(self) -> None:
        if self._current_item is not None:
            self._emit_download_item(self._current_item)

    def _emit_download_item(self, item: OnlineVideoItem) -> None:
        url = item.watch_url
        if url:
            self.download_requested.emit(url, item.title)

    def _copy_current_link(self) -> None:
        if self._current_item is None:
            return
        url = self._current_item.watch_url
        if url:
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(url)
            self.status_message.emit(tr_pair("Đã sao chép đường dẫn YouTube!", "Copied YouTube URL!"))

    def _open_account_dialog(self) -> None:
        before_sig = (*self._cookie_creds(), has_cookie_vault())
        before_pass = self.get_audio_passthrough()
        before_lite = self.get_ultra_lite_mode()
        dlg = _YouTubeAccountDialog(self.profile, client=self.client, parent=self)
        dlg.playlist_import_requested.connect(lambda u, t: self.open_playlist(u, title_hint=t))
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
        after_lite = bool(self.profile.get_pref("ultra_lite_mode", False))
        if after_lite != before_lite:
            self.set_ultra_lite_mode(after_lite)
        after_pass = self.get_audio_passthrough()
        if after_pass != before_pass:
            self.set_audio_passthrough(after_pass)
        self.refresh_ai_availability()
        self.retranslate(get_language())
        after_sig = (*self._cookie_creds(), has_cookie_vault())
        if after_sig != before_sig:
            self._invalidate_cookie_caches()
            cur = self.stack.currentIndex()
            if cur == self.VIEW_LIBRARY:
                self._render_library_section(self._active_lib_section, trigger_cookie_sync=True)
            elif cur == self.VIEW_HOME and not self._current_search_query and self._current_topic == "all":
                self._load_home_feed("all", force_refresh=True)

    # =================================================================
    # CHANNEL, PLAYLIST & ONLINE LIBRARY VIEWS
    # =================================================================

    def _open_current_channel(self) -> None:
        if self._current_item and self._current_item.channel_id:
            self.open_channel(self._current_item.channel_id, self._current_item.channel_name)

    def open_channel(self, channel_id: str, name_hint: str = "", tab: str = "videos", *, record_nav: bool = True) -> None:
        cid = str(channel_id or "").strip()
        if not cid:
            return
        self._show_view(
            self.VIEW_CHANNEL,
            record_nav=record_nav,
            nav_state={"channel_id": cid, "channel_name": name_hint or cid, "channel_tab": tab},
        )
        self.lbl_chan_page_name.setText(name_hint or cid)
        self.lbl_chan_page_meta.setText(tr_pair("Đang tải thông tin kênh…", "Loading channel…"))
        self.btn_chan_page_sub.setChecked(self.profile.is_subscribed(cid))
        self._refresh_subscribe_button_text()
        self.btn_chan_videos.setChecked(tab == "videos")
        self.btn_chan_playlists.setChecked(tab == "playlists")
        lang = get_language()
        self._run_async(
            "channel",
            lambda: self.client.fetch_channel(cid, tab=tab, lang=lang),
            on_ok=self._on_channel_loaded,
            busy_text=tr_pair("Đang tải trang Kênh…", "Loading channel…"),
        )

    def _switch_channel_tab(self, tab: str) -> None:
        if self._active_channel is not None:
            self.open_channel(self._active_channel.channel_id, self._active_channel.name, tab=tab)

    def _on_channel_loaded(self, info: OnlineChannelInfo) -> None:
        self._active_channel = info
        self.lbl_chan_page_name.setText(info.name)
        meta_parts = [p for p in (info.handle, info.subscriber_text) if p]
        self.lbl_chan_page_meta.setText(" • ".join(meta_parts))
        self.btn_chan_page_sub.setChecked(self.profile.is_subscribed(info.channel_id))
        self._refresh_subscribe_button_text()
        if info.avatar_url:
            self._thumbs.load(info.avatar_url, self.lbl_chan_page_avatar, QSize(68, 68), radius=34)
        self._reflow_channel_grid(force=True)

    def _reflow_channel_grid(self, *, force: bool = True) -> None:
        info = self._active_channel
        if info is None:
            return
        cols, card_w = self._compute_fluid_grid_metrics(self.channel_scroll)
        layout_key = (id(info), cols, card_w // 12)
        if not force and self._channel_grid_layout_key == layout_key and self.channel_grid.count() > 0:
            return
        self._channel_grid_layout_key = layout_key
        self._clear_layout(self.channel_grid)
        for idx, it in enumerate(info.items):
            card = _OnlineVideoCard(it, self._thumbs, card_width=card_w)
            card.clicked.connect(self._on_card_clicked)
            card.channel_clicked.connect(self.open_channel)
            card.queue_clicked.connect(self._append_to_queue)
            card.download_clicked.connect(self._emit_download_item)
            self.channel_grid.addWidget(card, idx // cols, idx % cols)

    def _toggle_subscribe_channel_page(self) -> None:
        if self._active_channel is None:
            return
        subbed = self.profile.toggle_subscription(
            self._active_channel.channel_id,
            self._active_channel.name,
            self._active_channel.avatar_url,
        )
        self.btn_chan_page_sub.setChecked(subbed)
        self._refresh_subscribe_button_text()

    def open_playlist(
        self,
        playlist_url_or_id: str,
        *,
        title_hint: str = "",
        seed_video_id: str = "",
        record_nav: bool = True,
    ) -> None:
        raw = str(playlist_url_or_id or "").strip()
        if not raw:
            return
        norm_url = raw if raw.startswith(("http://", "https://", ":")) else f"https://www.youtube.com/playlist?list={raw}"
        self._active_playlist_url = norm_url
        if title_hint:
            self._active_playlist_title = title_hint
        self._show_view(
            self.VIEW_PLAYLIST,
            record_nav=record_nav,
            nav_state={"playlist_url": norm_url, "playlist_title": title_hint, "seed_video_id": seed_video_id},
        )
        self.lbl_pl_page_title.setText(title_hint or tr_pair("Đang tải Playlist…", "Loading Playlist…"))
        self.lbl_pl_page_meta.setText("")
        self.lbl_pl_page_meta.setStyleSheet("color: #9AAABC; font-size: 12px;")
        self.btn_pl_connect_cookie.hide()
        self._clear_layout(self.pl_list_lay)

        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        self._run_async(
            "playlist",
            lambda procs: self.client.fetch_playlist(
                raw,
                seed_video_id=seed_video_id,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
            ),
            on_ok=self._on_playlist_loaded,
            on_err=self._on_playlist_error,
            pass_processes=True,
            busy_text=tr_pair("Đang đọc danh sách phát YouTube…", "Fetching YouTube playlist…"),
        )

    def _on_playlist_error(self, msg: str) -> None:
        self.lbl_pl_page_title.setText(tr_pair("Không tải được Playlist YouTube", "Unable to Load YouTube Playlist"))
        self.lbl_pl_page_meta.setStyleSheet("color: #F29C9C; font-size: 12px;")
        self.lbl_pl_page_meta.setText(str(msg or "Unknown error"))
        self.btn_pl_connect_cookie.show()

    def _on_playlist_loaded(self, payload: tuple[str, list[OnlineVideoItem]]) -> None:
        title, items = payload
        self._active_playlist_title = title
        self._active_playlist_items = list(items or [])
        self.btn_pl_connect_cookie.hide()
        self.lbl_pl_page_meta.setStyleSheet("color: #9AAABC; font-size: 12px;")
        self.lbl_pl_page_title.setText(title)
        self.lbl_pl_page_meta.setText(tr_pair(f"{len(items)} video/bài hát", f"{len(items)} videos/tracks"))
        self._clear_layout(self.pl_list_lay)
        video_items = [x for x in self._active_playlist_items if x.video_id]
        vid_index_map = {id(x): i for i, x in enumerate(video_items)}
        for idx, it in enumerate(self._active_playlist_items):
            row = _CompactRelatedRow(it, self._thumbs, index_num=idx + 1)
            if it.item_type == "playlist" and it.playlist_id:
                row.clicked.connect(
                    lambda item_obj: self.open_playlist(item_obj.playlist_id, title_hint=item_obj.title)
                )
            else:
                q_idx = vid_index_map.get(id(it), 0)
                row.clicked.connect(
                    lambda item_obj, i=q_idx, q=video_items: self.play_video_item(
                        item_obj,
                        queue=list(q),
                        queue_index=i,
                        queue_title=self._active_playlist_title,
                    )
                )
            self.pl_list_lay.addWidget(row)
        self.pl_list_lay.addStretch(1)

    def _play_active_playlist(self, *, shuffle: bool = False) -> None:
        items = [x for x in self._active_playlist_items if x.video_id]
        if not items:
            return
        if shuffle:
            random.shuffle(items)
        self.play_video_item(items[0], queue=items, queue_index=0, queue_title=self._active_playlist_title)

    def _pin_active_playlist(self) -> None:
        if not self._active_playlist_title:
            return
        self.profile.create_playlist(
            self._active_playlist_title,
            source_url=self._active_playlist_url,
            items=self._active_playlist_items,
        )
        self.status_message.emit(tr_pair("Đã lưu Playlist vào Thư viện Online!", "Pinned playlist to Online Library!"))

    _COOKIE_SECTION_TARGETS: dict[str, tuple[str, int]] = {
        "playlists": ("https://www.youtube.com/feed/playlists", 60),
        "liked": (":ytfav", 120),
        "watch_later": (":ytwatchlater", 120),
        "subscriptions": (":ytsubs", 60),
    }
    _COOKIE_CACHE_TTL_SEC: float = 300.0

    def _cookie_creds(self) -> tuple[str, str]:
        return (
            str(self.profile.get_pref("cookies_browser", "") or "").strip(),
            str(self.profile.get_pref("cookies_file", "") or "").strip(),
        )

    def _has_cookie_connected(self) -> bool:
        cb, cf = self._cookie_creds()
        return has_active_cookie_source(cb, cf)

    def _invalidate_cookie_caches(self) -> None:
        self._yt_cookie_cache.clear()
        self._yt_cookie_error.clear()
        self._yt_cookie_loading.clear()
        if hasattr(self.client, "clear_home_cache"):
            self.client.clear_home_cache()

    def _ensure_cookie_section_loaded(self, section: str, *, force: bool = False) -> None:
        spec = self._COOKIE_SECTION_TARGETS.get(section)
        if spec is None or not self._has_cookie_connected():
            return
        now = time.monotonic()
        cached = self._yt_cookie_cache.get(section)
        if not force and cached is not None and (now - cached[0]) < self._COOKIE_CACHE_TTL_SEC:
            return
        if section in self._yt_cookie_loading:
            return

        target, max_items = spec
        cookies_br, cookies_file = self._cookie_creds()
        self._yt_cookie_loading.add(section)
        self._yt_cookie_error.pop(section, None)

        def _on_ok(payload: tuple[str, list[OnlineVideoItem]]) -> None:
            _title, yt_items = payload
            items_clean = list(yt_items or [])
            self._yt_cookie_loading.discard(section)
            self._yt_cookie_error.pop(section, None)
            self._yt_cookie_cache[section] = (time.monotonic(), items_clean)
            if items_clean and hasattr(self.profile, "save_account_snapshot"):
                self.profile.save_account_snapshot(section, items_clean)
            if self._active_lib_section == section and self.stack.currentIndex() == self.VIEW_LIBRARY:
                self._render_library_section(section, trigger_cookie_sync=False)

        def _on_err(msg: str) -> None:
            self._yt_cookie_loading.discard(section)
            self._yt_cookie_error[section] = str(msg or "Unknown error")
            if self._active_lib_section == section and self.stack.currentIndex() == self.VIEW_LIBRARY:
                self._render_library_section(section, trigger_cookie_sync=False)

        self._run_async(
            f"yt_cookie_{section}",
            lambda procs: self.client.fetch_playlist(
                target,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
                max_items=max_items,
            ),
            on_ok=_on_ok,
            on_err=_on_err,
            pass_processes=True,
            busy_text=tr_pair("Đang đọc tài khoản YouTube từ Két Cookie…", "Loading YouTube account via Cookie Vault…"),
        )

    def _merged_lib_items(self, section: str) -> list[OnlineVideoItem]:
        if section == "history":
            return self.profile.list_watch_history()
        yt_entry = self._yt_cookie_cache.get(section)
        yt_items = list(yt_entry[1]) if yt_entry is not None else []
        if section == "liked":
            local_items = self.profile.list_liked()
        elif section == "watch_later":
            local_items = self.profile.list_watch_later()
        elif section == "subscriptions":
            return [it for it in yt_items if it.video_id]
        else:
            return yt_items

        merged: list[OnlineVideoItem] = []
        seen: set[str] = set()
        for it in local_items:
            if it.video_id and it.video_id not in seen:
                seen.add(it.video_id)
                merged.append(it)
        for it in yt_items:
            if it.video_id and it.video_id not in seen:
                seen.add(it.video_id)
                merged.append(it)
        return merged

    def _make_library_empty_state(
        self,
        icon_name: str,
        title: str,
        subtitle: str,
        *,
        show_connect: bool = False,
        show_import_pl: bool = False,
    ) -> QFrame:
        box = QFrame()
        box.setObjectName("ytPanel")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(28, 34, 28, 34)
        outer.setSpacing(10)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ico_wrap = QLabel()
        ico_wrap.setFixedSize(52, 52)
        ico_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico_wrap.setStyleSheet(
            "background: rgba(119, 224, 190, 0.10); border: 1px solid rgba(119, 224, 190, 0.22); border-radius: 26px;"
        )
        ico_wrap.setPixmap(icon(icon_name, ACCENT).pixmap(QSize(24, 24)))
        outer.addWidget(ico_wrap, 0, Qt.AlignmentFlag.AlignHCenter)

        lbl_t = QLabel(title)
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_t.setStyleSheet("color: #F4F5F7; font-size: 15px; font-weight: 700; margin-top: 2px;")
        outer.addWidget(lbl_t)

        lbl_s = QLabel(subtitle)
        lbl_s.setWordWrap(True)
        lbl_s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_s.setFixedWidth(520)
        lbl_s.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        lbl_s.setStyleSheet("color: #8E95A5; font-size: 12.5px; padding: 2px 0;")
        outer.addWidget(lbl_s, 0, Qt.AlignmentFlag.AlignHCenter)

        if show_connect or show_import_pl:
            btn_row = QHBoxLayout()
            btn_row.setSpacing(10)
            btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if show_import_pl:
                b_imp = QPushButton(tr_pair(" Nhập URL Playlist", " Import Playlist URL"))
                b_imp.setObjectName("ytPrimaryPill")
                b_imp.setFixedHeight(34)
                b_imp.setCursor(Qt.CursorShape.PointingHandCursor)
                button_icon(b_imp, "plus", "Import Playlist", color=INK, size=14, icon_only=False)
                b_imp.clicked.connect(self._prompt_import_playlist_url)
                btn_row.addWidget(b_imp)
            if show_connect:
                b_acc = QPushButton(tr_pair(" Kết nối Tài khoản YouTube", " Connect YouTube Account"))
                b_acc.setObjectName("ytDownloadPill" if show_import_pl else "ytPrimaryPill")
                b_acc.setFixedHeight(34)
                b_acc.setCursor(Qt.CursorShape.PointingHandCursor)
                button_icon(
                    b_acc,
                    "shield-check",
                    "Connect Account",
                    color=ACCENT if show_import_pl else INK,
                    size=14,
                    icon_only=False,
                )
                b_acc.clicked.connect(self._open_account_dialog)
                btn_row.addWidget(b_acc)
            outer.addSpacing(4)
            outer.addLayout(btn_row)
        return box

    def _render_library_section(self, section: str, *, trigger_cookie_sync: bool = True) -> None:
        self._active_lib_section = section
        for k, b in self.lib_tab_btns.items():
            b.setChecked(k == section)
        lib_nav_map = {
            "playlists": "library",
            "history": "history",
            "watch_later": "watch_later",
            "liked": "liked",
            "subscriptions": "subscriptions",
        }
        if self.stack.currentIndex() == self.VIEW_LIBRARY:
            target_nav = lib_nav_map.get(section, "library")
            for k, b in self.nav_buttons.items():
                checked = k == target_nav
                b.setChecked(checked)
                ico_name = self._nav_icon_map.get(k, "house")
                button_icon(b, ico_name, b.accessibleName() or k, color=ACCENT if (k == "watch" or checked) else MUTED, size=17, icon_only=False, set_tooltip=False)
                b.setToolTip("")

        has_ck = self._has_cookie_connected()
        if trigger_cookie_sync and has_ck and section in self._COOKIE_SECTION_TARGETS:
            self._ensure_cookie_section_loaded(section, force=False)

        self.btn_lib_import_pl.setVisible(section == "playlists")
        self.btn_lib_new_pl.setVisible(section == "playlists")
        self.btn_lib_clear_hist.setVisible(section == "history")
        self.btn_lib_sync_yt_liked.setVisible(section in self._COOKIE_SECTION_TARGETS)
        is_playable_list = section in ("liked", "watch_later", "history", "subscriptions")
        self.btn_lib_play_all.setVisible(is_playable_list)
        self.btn_lib_shuffle.setVisible(is_playable_list)
        self._clear_layout(self.lib_lay)

        # Inline live cookie sync status banner (loading or expired-cookie recovery)
        if section in self._yt_cookie_loading:
            banner = QLabel(
                tr_pair(
                    "⏳ Đang tự động tải danh sách từ tài khoản YouTube qua Két Cookie mã hóa (Windows DPAPI)…",
                    "⏳ Automatically loading your YouTube account list via encrypted Cookie Vault (Windows DPAPI)…",
                )
            )
            banner.setWordWrap(True)
            banner.setStyleSheet(
                "color: #8DE7CA; background: #102520; border: 1px solid #2A5C4D; border-radius: 8px; "
                "font-size: 12px; font-weight: 600; padding: 10px 14px;"
            )
            self.lib_lay.addWidget(banner)
        elif section in self._yt_cookie_error:
            err_box = QFrame()
            err_box.setStyleSheet("background: #23181C; border: 1px solid #59333C; border-radius: 8px;")
            el = QHBoxLayout(err_box)
            el.setContentsMargins(12, 8, 12, 8)
            el.setSpacing(10)
            lbl_e = QLabel(f"⚠️ {self._yt_cookie_error[section]}")
            lbl_e.setWordWrap(True)
            lbl_e.setStyleSheet("color: #F2A7A7; font-size: 12px; border: none; background: transparent;")
            btn_acc = QPushButton(tr_pair("🔑 Mở Tài khoản", "🔑 Open Account"))
            btn_acc.setObjectName("ytActionPill")
            btn_acc.setFixedHeight(30)
            btn_acc.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_acc.clicked.connect(self._open_account_dialog)
            el.addWidget(lbl_e, 1)
            el.addWidget(btn_acc)
            self.lib_lay.addWidget(err_box)

        if section == "playlists":
            yt_pl_entry = self._yt_cookie_cache.get("playlists")
            yt_pls = list(yt_pl_entry[1]) if yt_pl_entry is not None else []
            local_pls = self.profile.list_playlists()

            if yt_pls:
                hdr_yt = QLabel(
                    tr_pair(
                        f"Playlist từ tài khoản YouTube ({len(yt_pls)} danh sách · đồng bộ từ Két Cookie)",
                        f"Your YouTube Account Playlists ({len(yt_pls)} playlists · synced via Cookie Vault)",
                    )
                )
                hdr_yt.setStyleSheet("color: #8DE7CA; font-size: 13.5px; font-weight: 700; padding: 4px 2px;")
                self.lib_lay.addWidget(hdr_yt)
                for it in yt_pls:
                    card = QFrame()
                    card.setObjectName("ytPanel")
                    row = QHBoxLayout(card)
                    row.setContentsMargins(16, 12, 16, 12)
                    col = QVBoxLayout()
                    pid = it.playlist_id or it.video_id
                    pretty_name = it.title
                    if pid.upper() == "LL":
                        pretty_name = tr_pair("Video đã thích (YouTube)", "Liked Videos (YouTube)")
                    elif pid.upper() == "WL":
                        pretty_name = tr_pair("Xem sau (Watch Later)", "Watch Later")
                    t = QLabel(pretty_name)
                    t.setStyleSheet("color: #F4F5F7; font-size: 14.5px; font-weight: 700;")
                    sub = QLabel(it.channel_name or "YouTube Account Playlist")
                    sub.setStyleSheet("color: #8E95A5; font-size: 12px;")
                    col.addWidget(t)
                    col.addWidget(sub)
                    row.addLayout(col, 1)

                    btn_open = QPushButton(tr_pair(" Mở Playlist", " Open Playlist"))
                    btn_open.setObjectName("ytPrimaryPill")
                    btn_open.setFixedHeight(34)
                    btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
                    button_icon(btn_open, "play", "Open Playlist", color=INK, size=14, icon_only=False)
                    btn_open.clicked.connect(
                        lambda _c=False, p_id=pid, nm=pretty_name: self.open_playlist(p_id, title_hint=nm)
                    )
                    row.addWidget(btn_open)
                    self.lib_lay.addWidget(card)

            if local_pls:
                hdr_loc = QLabel(
                    tr_pair(
                        f"Playlist đã lưu cục bộ trong BoTube ({len(local_pls)})",
                        f"Local BoTube Saved Playlists ({len(local_pls)})",
                    )
                )
                hdr_loc.setStyleSheet("color: #C7CCD6; font-size: 13.5px; font-weight: 700; padding: 10px 2px 2px 2px;")
                self.lib_lay.addWidget(hdr_loc)
            elif not yt_pls and section not in self._yt_cookie_loading:
                self.lib_lay.addWidget(
                    self._make_library_empty_state(
                        "list-music",
                        tr_pair("Chưa có Danh sách phát Online nào", "No Online Playlists Yet"),
                        tr_pair(
                            "Dán bất kỳ link Playlist YouTube / YouTube Music nào để phát ngay, hoặc kết nối Két Cookie để tự đồng bộ toàn bộ Playlist từ tài khoản YouTube.",
                            "Paste any YouTube / YouTube Music playlist URL to listen immediately, or connect your Cookie Vault to auto-load all YouTube playlists.",
                        ),
                        show_connect=not has_ck,
                        show_import_pl=True,
                    )
                )
            for pl in local_pls:
                card = QFrame()
                card.setObjectName("ytPanel")
                row = QHBoxLayout(card)
                row.setContentsMargins(14, 10, 14, 10)
                items_raw = [OnlineVideoItem.from_dict(d) for d in (pl.get("items") or [])]
                col = QVBoxLayout()
                t = QLabel(str(pl.get("name") or "Playlist"))
                t.setStyleSheet("color: #EDF3FA; font-size: 14px; font-weight: 700;")
                sub = QLabel(tr_pair(f"{len(items_raw)} bài", f"{len(items_raw)} tracks") + (" · YouTube Sync" if pl.get("source_url") else ""))
                sub.setStyleSheet("color: #8EA0B5; font-size: 12px;")
                col.addWidget(t)
                col.addWidget(sub)
                row.addLayout(col, 1)

                btn_play = QPushButton(tr_pair(" Phát", " Play"))
                btn_play.setObjectName("ytPrimaryPill")
                btn_play.setFixedHeight(32)
                btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
                button_icon(btn_play, "play", "Play", color=INK, size=14, icon_only=False)
                btn_play.clicked.connect(
                    lambda _c=False, its=items_raw, nm=pl.get("name", ""), url=pl.get("source_url", ""): (
                        self.play_video_item(its[0], queue=its, queue_index=0, queue_title=nm)
                        if its
                        else (self.open_playlist(url, title_hint=nm) if url else None)
                    )
                )
                row.addWidget(btn_play)
                if pl.get("source_url"):
                    btn_sync = QPushButton(tr_pair(" Mở / Đồng bộ", " Open / Sync"))
                    btn_sync.setObjectName("ytActionPill")
                    btn_sync.setFixedHeight(32)
                    btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
                    button_icon(btn_sync, "refresh-cw", "Sync", color=TEXT, size=13, icon_only=False)
                    btn_sync.clicked.connect(lambda _c=False, u=pl["source_url"], nm=pl.get("name", ""): self.open_playlist(u, title_hint=nm))
                    row.addWidget(btn_sync)
                btn_del = QPushButton(tr_pair("Xóa", "Delete"))
                btn_del.setObjectName("ytActionPill")
                btn_del.setFixedHeight(32)
                btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_del.clicked.connect(lambda _c=False, pid=pl["id"]: self._delete_saved_playlist(pid))
                row.addWidget(btn_del)
                self.lib_lay.addWidget(card)
        elif section in ("liked", "history", "watch_later"):
            items = self._merged_lib_items(section)
            if section == "liked":
                q_title = tr_pair("Video đã thích (YouTube)", "Liked Videos (YouTube)")
            elif section == "watch_later":
                q_title = tr_pair("Xem sau (YouTube)", "Watch Later (YouTube)")
            else:
                q_title = tr_pair("Lịch sử xem Online", "Online Watch History")
            if not items and section not in self._yt_cookie_loading:
                ico_map = {"liked": "heart", "watch_later": "clock", "history": "history"}
                title_map = {
                    "liked": tr_pair("Chưa có Video đã thích", "No Liked Videos Yet"),
                    "watch_later": tr_pair("Danh sách Xem sau đang trống", "Watch Later Is Empty"),
                    "history": tr_pair("Chưa có lịch sử xem", "No Watch History Yet"),
                }
                if section in ("liked", "watch_later") and not has_ck:
                    empty_msg = tr_pair(
                        "Kết nối Cookie 1 lần duy nhất trong mục Tài khoản để BoTube tự động đọc danh sách từ YouTube mỗi khi mở ứng dụng.",
                        "Connect Cookies once in Account so BoTube automatically loads your YouTube list on every launch.",
                    )
                else:
                    empty_msg = tr_pair(
                        "Các video bạn xem, thích hoặc lưu trên BoTube sẽ xuất hiện ngay tại đây.",
                        "Videos you watch, like, or save inside BoTube will appear right here.",
                    )
                self.lib_lay.addWidget(
                    self._make_library_empty_state(
                        ico_map.get(section, "music"),
                        title_map.get(section, tr_pair("Danh sách trống", "Empty List")),
                        empty_msg,
                        show_connect=(section in ("liked", "watch_later") and not has_ck),
                    )
                )
            else:
                if section in ("liked", "watch_later") and self._yt_cookie_cache.get(section):
                    hdr_cnt = QLabel(
                        tr_pair(
                            f"Đã tự động nạp {len(items)} video từ tài khoản YouTube (Két Cookie)",
                            f"Automatically loaded {len(items)} videos from your YouTube account (Cookie Vault)",
                        )
                    )
                    hdr_cnt.setStyleSheet("color: #8DE7CA; font-size: 12px; font-weight: 600; padding: 2px 4px;")
                    self.lib_lay.addWidget(hdr_cnt)
                prog_map = self.profile.get_watch_progress_map() if hasattr(self.profile, "get_watch_progress_map") else {}
                cur_vid = self._current_item.video_id if self._current_item is not None else ""
                for idx, it in enumerate(items[:100]):
                    row = _CompactRelatedRow(
                        it,
                        self._thumbs,
                        is_active=(bool(cur_vid) and it.video_id == cur_vid),
                        index_num=idx + 1,
                        progress_ratio=prog_map.get(it.video_id, 0.0),
                    )
                    row.clicked.connect(lambda item_obj, i=idx, arr=items[:100], qt=q_title: self.play_video_item(item_obj, queue=arr, queue_index=i, queue_title=qt))
                    self.lib_lay.addWidget(row)
        elif section == "subscriptions":
            yt_subs_videos = self._merged_lib_items("subscriptions")
            subs = self.profile.list_subscriptions()
            if yt_subs_videos:
                hdr_sv = QLabel(
                    tr_pair(
                        f"Video mới từ kênh bạn đã đăng ký ({len(yt_subs_videos)} video · đồng bộ từ Két Cookie)",
                        f"Latest Videos from Your Subscriptions ({len(yt_subs_videos)} videos · synced via Cookie Vault)",
                    )
                )
                hdr_sv.setStyleSheet("color: #8DE7CA; font-size: 13px; font-weight: 700; padding: 4px 2px;")
                self.lib_lay.addWidget(hdr_sv)
                q_title = tr_pair("Kênh đăng ký (YouTube)", "Subscriptions (YouTube)")
                cur_vid = self._current_item.video_id if self._current_item is not None else ""
                for idx, it in enumerate(yt_subs_videos[:60]):
                    row = _CompactRelatedRow(
                        it,
                        self._thumbs,
                        is_active=(bool(cur_vid) and it.video_id == cur_vid),
                        index_num=idx + 1,
                    )
                    row.clicked.connect(lambda item_obj, i=idx, arr=yt_subs_videos[:60], qt=q_title: self.play_video_item(item_obj, queue=arr, queue_index=i, queue_title=qt))
                    self.lib_lay.addWidget(row)
            if subs:
                hdr_lc = QLabel(tr_pair(f"Kênh đã lưu cục bộ ({len(subs)})", f"Locally Saved Channels ({len(subs)})"))
                hdr_lc.setStyleSheet("color: #C7D7E7; font-size: 13px; font-weight: 700; padding: 8px 2px 2px 2px;")
                self.lib_lay.addWidget(hdr_lc)
            elif not yt_subs_videos and section not in self._yt_cookie_loading:
                self.lib_lay.addWidget(
                    self._make_library_empty_state(
                        "radio",
                        tr_pair("Chưa có kênh đăng ký nào", "No Subscriptions Yet"),
                        tr_pair(
                            "Kết nối Cookie để tự tải nguồn cấp Kênh đăng ký YouTube, hoặc bấm Đăng ký trực tiếp tại trang kênh.",
                            "Connect Cookies to auto-load your YouTube Subscriptions feed, or subscribe directly on any channel page.",
                        ),
                        show_connect=not has_ck,
                    )
                )
            for s in subs:
                card = QFrame()
                card.setObjectName("ytPanel")
                row = QHBoxLayout(card)
                row.setContentsMargins(14, 10, 14, 10)
                lbl = QLabel(str(s.get("name") or s.get("channel_id")))
                lbl.setStyleSheet("color: #EDF3FA; font-size: 14px; font-weight: 700;")
                row.addWidget(lbl, 1)
                btn_open = QPushButton(tr_pair("Xem Kênh", "Open Channel"))
                btn_open.setObjectName("ytPrimaryPill")
                btn_open.setFixedHeight(32)
                btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_open.clicked.connect(lambda _c=False, cid=s["channel_id"], nm=s.get("name", ""): self.open_channel(cid, nm))
                btn_unsub = QPushButton(tr_pair("Hủy đăng ký", "Unsubscribe"))
                btn_unsub.setObjectName("ytActionPill")
                btn_unsub.setFixedHeight(32)
                btn_unsub.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_unsub.clicked.connect(lambda _c=False, cid=s["channel_id"], nm=s.get("name", ""): self._unsub_from_list(cid, nm))
                row.addWidget(btn_open)
                row.addWidget(btn_unsub)
                self.lib_lay.addWidget(card)
        self.lib_lay.addStretch(1)

    def _delete_saved_playlist(self, pid: str) -> None:
        self.profile.delete_playlist(pid)
        self._render_library_section("playlists", trigger_cookie_sync=False)

    def _unsub_from_list(self, cid: str, name: str) -> None:
        self.profile.toggle_subscription(cid, name)
        self._render_library_section("subscriptions", trigger_cookie_sync=False)

    def _prompt_import_playlist_url(self) -> None:
        url, ok = QInputDialog.getText(
            self,
            tr_pair("Nhập Playlist YouTube", "Import YouTube Playlist"),
            tr_pair("Dán đường dẫn Playlist YouTube / YouTube Music (hoặc :ytfav):", "Paste YouTube / YouTube Music Playlist URL (or :ytfav):"),
        )
        if ok and url.strip():
            self.open_playlist(url.strip())

    def _prompt_new_playlist(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            tr_pair("Tạo Playlist Online", "Create Online Playlist"),
            tr_pair("Nhập tên Playlist mới:", "New playlist name:"),
        )
        if ok and name.strip():
            self.profile.create_playlist(name.strip())
            self._render_library_section("playlists", trigger_cookie_sync=False)

    def _clear_online_history(self) -> None:
        self.profile.clear_watch_history()
        self._render_library_section("history", trigger_cookie_sync=False)

    def _play_active_lib_section(self, *, shuffle: bool = False) -> None:
        sec = self._active_lib_section
        items = self._merged_lib_items(sec)
        title_map = {
            "liked": tr_pair("Video đã thích (YouTube)", "Liked Videos (YouTube)"),
            "watch_later": tr_pair("Xem sau (YouTube)", "Watch Later (YouTube)"),
            "history": tr_pair("Lịch sử xem Online", "Online Watch History"),
            "subscriptions": tr_pair("Kênh đăng ký (YouTube)", "Subscriptions (YouTube)"),
        }
        q_title = title_map.get(sec, "YouTube Online")
        if not items:
            self.status_message.emit(tr_pair("Danh sách đang trống.", "List is empty."))
            return
        if shuffle:
            random.shuffle(items)
        self.play_video_item(items[0], queue=items[:100], queue_index=0, queue_title=q_title)

    def _refresh_active_cookie_section(self) -> None:
        sec = self._active_lib_section
        if not self._has_cookie_connected():
            self.status_message.emit(
                tr_pair(
                    "Hãy chọn Firefox hoặc nạp cookies.txt trong Tài khoản (1 lần duy nhất) để BoTube tự đọc dữ liệu YouTube!",
                    "Select Firefox or load cookies.txt in Account once so BoTube auto-reads your YouTube account!",
                )
            )
            self._open_account_dialog()
            return
        if sec in self._COOKIE_SECTION_TARGETS:
            self._ensure_cookie_section_loaded(sec, force=True)
            self._render_library_section(sec, trigger_cookie_sync=False)

    def _sync_youtube_liked_into_library(self) -> None:
        """Backward-compatible entry point to force-sync YouTube Liked Videos (:ytfav)."""
        self._active_lib_section = "liked"
        self._refresh_active_cookie_section()

    # =================================================================
    # EVENTS & SHUTDOWN
    # =================================================================

    def showEvent(self, event) -> None:
        super().showEvent(event)
        win = self.window()
        if win is not None and self._window_filter_host is not win:
            if self._window_filter_host is not None:
                try:
                    self._window_filter_host.removeEventFilter(self)
                except Exception:
                    pass
            win.installEventFilter(self)
            self._window_filter_host = win
        self._sync_floating_overlay_owners()
        QTimer.singleShot(40, self, self.sync_floating_overlays)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not self._is_pip_mode:
            self.hide_floating_overlays()
            if self._window_filter_host is not None:
                try:
                    self._window_filter_host.removeEventFilter(self)
                except Exception:
                    pass
                self._window_filter_host = None
        if not getattr(self, "_shutting_down", False):
            self._thumbs.trim_memory(keep_base=20, keep_rendered=24)
            if hasattr(self.client, "trim_caches"):
                self.client.trim_caches(keep_feeds=8, keep_streams=6)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if obj is getattr(self, "search_input", None):
            if et == QEvent.Type.FocusIn and hasattr(self, "search_shell"):
                self.search_shell.setProperty("focused", "true")
                self.search_shell.style().unpolish(self.search_shell)
                self.search_shell.style().polish(self.search_shell)
            elif et == QEvent.Type.FocusOut:
                if hasattr(self, "search_shell"):
                    self.search_shell.setProperty("focused", "false")
                    self.search_shell.style().unpolish(self.search_shell)
                    self.search_shell.style().polish(self.search_shell)
                QTimer.singleShot(150, self, self._hide_suggest_if_unfocused)
        elif obj is getattr(self, "lbl_audio_badge", None) and et == QEvent.Type.MouseButtonRelease:
            self._open_audio_studio(self.lbl_audio_badge)
            return True
        elif obj is self._window_filter_host or (self._is_pip_mode and obj is self._pip_window):
            if et in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowActivate):
                self.sync_floating_overlays()
            elif et in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                QTimer.singleShot(20, self, self.sync_floating_overlays)
        elif self._is_fullscreen_stage and et in (QEvent.Type.MouseMove, QEvent.Type.HoverMove):
            self._wake_fs_controls()
        return super().eventFilter(obj, event)

    def _hide_suggest_if_unfocused(self) -> None:
        if not self.search_input.hasFocus() and not self.suggest_popup.hasFocus():
            self.suggest_popup.hide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cur = self.stack.currentIndex()
        if cur == self.VIEW_HOME and self._grid_items:
            self._grid_resize_timer.start()
        elif cur == self.VIEW_CHANNEL and self._active_channel is not None:
            self._channel_resize_timer.start()
        elif cur == self.VIEW_WATCH:
            self._sync_stage_frame_geometry()
        self._last_sub_anchor_rect = None
        self.sync_floating_overlays()

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def shutdown(self) -> None:
        self._shutting_down = True
        try:
            self.player.pause_if_playing()
        except Exception:
            pass
        self._persist_current_watch_position()
        self._flush_volume_pref()
        unregister_language_listener(self.retranslate)
        self._suggest_timer.stop()
        self._grid_resize_timer.stop()
        self._channel_resize_timer.stop()
        self._grid_batch_timer.stop()
        self._grid_pending_items.clear()
        self._seek_coalesce_timer.stop()
        self._pending_seek_target = None
        self._related_batch_timer.stop()
        self._related_pending_items.clear()
        self._vol_save_timer.stop()
        self._fs_hide_timer.stop()
        self._resume_bar_timer.stop()
        if self._rail_anim is not None:
            try:
                self._rail_anim.stop()
            except Exception:
                pass
            self._rail_anim = None
        if getattr(self, "seek_slider", None) is not None and hasattr(self.seek_slider, "cleanup"):
            self.seek_slider.cleanup()
        self._cancel_ai_subtitle_job(blocking=True)
        self._cleanup_bench_temp_dir()
        # Exit Pill/PiP/Fullscreen BEFORE tearing down floating overlay widgets
        self.exit_pill_mode()
        self.exit_mini_player()
        self.exit_fullscreen_stage()
        self.hide_floating_overlays()
        if self._window_filter_host is not None:
            try:
                self._window_filter_host.removeEventFilter(self)
            except Exception:
                pass
            self._window_filter_host = None
        if getattr(self, "yt_sub_layer", None) is not None:
            try:
                self.yt_sub_layer.hide()
                self.yt_sub_layer.deleteLater()
            except RuntimeError:
                pass
            self.yt_sub_layer = None
        if getattr(self, "lbl_sub_overlay", None) is not None:
            try:
                self.lbl_sub_overlay.hide()
                self.lbl_sub_overlay.deleteLater()
            except RuntimeError:
                pass
            self.lbl_sub_overlay = None
        if getattr(self, "stage_spinner", None) is not None:
            try:
                self.stage_spinner.cleanup()
            except RuntimeError:
                pass
            self.stage_spinner = None
        if getattr(self, "stage_hud", None) is not None:
            try:
                self.stage_hud.cleanup()
            except RuntimeError:
                pass
            self.stage_hud = None
        if self._pill_window is not None:
            self._pill_window.deleteLater()
            self._pill_window = None
        if self._pip_window is not None:
            self._pip_window.deleteLater()
            self._pip_window = None
        if hasattr(self.client, "close"):
            self.client.close()
        all_workers = list(self._live_workers | set(self._workers.values()))
        for worker in all_workers:
            try:
                for sig_name in ("finished_ok", "failed", "finished"):
                    sig = getattr(worker, sig_name, None)
                    if sig is not None:
                        try:
                            sig.disconnect()
                        except (RuntimeError, TypeError):
                            pass
                worker.cancel()
            except Exception:
                pass
        app_inst = QApplication.instance()
        deadline = time.monotonic() + 1.2
        for worker in all_workers:
            try:
                if worker.isRunning():
                    rem_ms = max(0, int((deadline - time.monotonic()) * 1000))
                    if rem_ms > 0:
                        worker.wait(rem_ms)
                if worker.isRunning():
                    worker.setParent(None)
                    if app_inst is not None:
                        bag = getattr(app_inst, "_orphan_yt_workers", None)
                        if bag is None:
                            bag = set()
                            app_inst._orphan_yt_workers = bag
                        bag.add(worker)
                        worker.finished.connect(lambda w=worker, b=bag: (b.discard(w), w.deleteLater()))
                        if not worker.isRunning():
                            bag.discard(worker)
                            worker.deleteLater()
                    else:
                        worker.finished.connect(worker.deleteLater)
                        if not worker.isRunning():
                            worker.deleteLater()
            except Exception:
                pass
        self._workers.clear()
        self._live_workers.clear()
        self._thumbs.shutdown()
        self.player.shutdown()
