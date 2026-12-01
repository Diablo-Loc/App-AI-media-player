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

# Strictly 2-ID scoped selectors (`#youtubeOnlineRoot #...`) beat `QWidget#applicationShell QPushButton/QLabel`
# (specificity 202 vs 102) without ever modifying global design_system.py!
YOUTUBE_PAGE_STYLE = """
QWidget#youtubeOnlineRoot {
    background: #0A0B0E;
    color: #F4F5F7;
    font-family: 'Segoe UI Variable', 'Segoe UI', 'Malgun Gothic', 'Meiryo UI', 'Microsoft YaHei UI', sans-serif;
}
QWidget#youtubeOnlineRoot QWidget#ytFullscreenPage {
    background: #000000;
}
QWidget#youtubeOnlineRoot QScrollArea {
    background: transparent;
    border: none;
}
QWidget#youtubeOnlineRoot QWidget#ytScrollHost {
    background: transparent;
}
QWidget#youtubeOnlineRoot QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 4px 1px;
}
QWidget#youtubeOnlineRoot QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.14);
    min-height: 32px;
    border-radius: 3px;
}
QWidget#youtubeOnlineRoot QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.28);
}
QWidget#youtubeOnlineRoot QScrollBar::add-line:vertical,
QWidget#youtubeOnlineRoot QScrollBar::sub-line:vertical {
    height: 0px;
}
QWidget#youtubeOnlineRoot QScrollBar::add-page:vertical,
QWidget#youtubeOnlineRoot QScrollBar::sub-page:vertical {
    background: transparent;
}

/* ---- Left Navigation Rail (Collapsible Enterprise Desktop Rail) ---- */
QWidget#youtubeOnlineRoot QFrame#ytSubNav {
    background: #0E1015;
    border-right: 1px solid rgba(255, 255, 255, 0.06);
}
QWidget#youtubeOnlineRoot QLabel#ytRailSection {
    color: #6E7585;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.9px;
    padding: 8px 12px 2px 12px;
    background: transparent;
    border: none;
}
QWidget#youtubeOnlineRoot QFrame#ytRailDivider {
    background: rgba(255, 255, 255, 0.06);
    border: none;
    max-height: 1px;
    min-height: 1px;
}
QWidget#youtubeOnlineRoot QLabel#ytBrandText {
    color: #F7F8FA;
    font-size: 17px;
    font-weight: 800;
    letter-spacing: -0.3px;
    background: transparent;
    border: none;
}
QWidget#youtubeOnlineRoot QLabel#ytHifiPill {
    background: rgba(54, 211, 153, 0.14);
    color: #6CE6BE;
    border: 1px solid rgba(54, 211, 153, 0.34);
    border-radius: 5px;
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 0.5px;
    padding: 0 5px;
}
QWidget#youtubeOnlineRoot QPushButton#ytBackAppBtn {
    background: rgba(255, 255, 255, 0.04);
    color: #C7CCD6;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 9px;
    padding: 0 11px;
    font-size: 12.5px;
    font-weight: 600;
    text-align: left;
}
QWidget#youtubeOnlineRoot QPushButton#ytBackAppBtn:hover {
    background: rgba(255, 255, 255, 0.09);
    color: #FFFFFF;
    border-color: rgba(255, 255, 255, 0.16);
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTab {
    background: transparent;
    color: #A0A6B5;
    border: none;
    border-radius: 10px;
    padding: 0 12px;
    font-size: 13.5px;
    font-weight: 600;
    text-align: left;
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTab:hover {
    background: rgba(255, 255, 255, 0.055);
    color: #F4F5F7;
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTab:checked {
    background: #1B1F29;
    color: #FFFFFF;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTabWatch {
    background: rgba(54, 211, 153, 0.08);
    color: #77E0BE;
    border: 1px solid rgba(54, 211, 153, 0.22);
    border-radius: 10px;
    padding: 0 12px;
    font-size: 13px;
    font-weight: 700;
    text-align: left;
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTabWatch:hover {
    background: rgba(54, 211, 153, 0.15);
}
QWidget#youtubeOnlineRoot QPushButton#ytNavTabWatch:checked {
    background: rgba(54, 211, 153, 0.20);
    color: #A7F3DC;
    border-color: rgba(119, 224, 190, 0.45);
}
QWidget#youtubeOnlineRoot QPushButton#ytAccountBtn {
    background: #14171F;
    color: #E2E5EC;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 0 11px;
    font-size: 12.5px;
    font-weight: 600;
    text-align: left;
}
QWidget#youtubeOnlineRoot QPushButton#ytAccountBtn:hover {
    background: #1C202B;
    border-color: rgba(255, 255, 255, 0.18);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytAccountBtn[connected="true"] {
    background: rgba(20, 50, 41, 0.58);
    color: #8CF0CF;
    border: 1px solid rgba(74, 186, 148, 0.36);
}
QWidget#youtubeOnlineRoot QPushButton#ytAccountBtn[connected="true"]:hover {
    background: rgba(26, 66, 54, 0.78);
    border-color: rgba(119, 224, 190, 0.62);
}

/* ---- Single Clean Top Command Bar ---- */
QWidget#youtubeOnlineRoot QFrame#ytTopBar {
    background: #0C0D12;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
QWidget#youtubeOnlineRoot QFrame#ytSearchShell {
    background: #15171F;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 20px;
}
QWidget#youtubeOnlineRoot QFrame#ytSearchShell[focused="true"] {
    background: #181B24;
    border: 1px solid rgba(119, 224, 190, 0.65);
}
QWidget#youtubeOnlineRoot QLineEdit#ytSearchInput {
    background: transparent;
    color: #F4F5F7;
    border: none;
    padding: 0 6px 0 14px;
    font-size: 13.5px;
    selection-background-color: #2A5B4D;
}
QWidget#youtubeOnlineRoot QPushButton#ytSearchBtn {
    background: rgba(255, 255, 255, 0.05);
    border: none;
    border-left: 1px solid rgba(255, 255, 255, 0.07);
    border-top-right-radius: 19px;
    border-bottom-right-radius: 19px;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    padding: 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytSearchBtn:hover {
    background: rgba(255, 255, 255, 0.11);
}
QWidget#youtubeOnlineRoot QPushButton#ytIconBtn {
    background: transparent;
    border: none;
    border-radius: 9px;
    padding: 4px;
    color: #E2E5EC;
}
QWidget#youtubeOnlineRoot QPushButton#ytIconBtn:hover {
    background: rgba(255, 255, 255, 0.08);
}
QWidget#youtubeOnlineRoot QPushButton#ytIconBtn:pressed {
    background: rgba(255, 255, 255, 0.13);
}
QWidget#youtubeOnlineRoot QPushButton#ytIconBtn:disabled {
    color: #464C5B;
}
QWidget#youtubeOnlineRoot QPushButton#ytToolBtn {
    background: transparent;
    color: #C7CCD6;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 0 11px;
    font-size: 12.5px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytToolBtn:hover {
    background: rgba(255, 255, 255, 0.07);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytAudioToggle {
    background: #161922;
    color: #D9DDE6;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 9px;
    padding: 0 12px;
    font-size: 12.5px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytAudioToggle:hover {
    background: #1F232F;
    border-color: rgba(255, 255, 255, 0.18);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytAudioToggle:checked {
    background: rgba(20, 56, 46, 0.82);
    color: #84F0CD;
    border: 1px solid rgba(74, 186, 148, 0.48);
}
QWidget#youtubeOnlineRoot QPushButton#ytLiteToggle {
    background: transparent;
    color: #9DA4B4;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 9px;
    padding: 0 11px;
    font-size: 12px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytLiteToggle:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #F4F5F7;
    border-color: rgba(255, 255, 255, 0.16);
}
QWidget#youtubeOnlineRoot QPushButton#ytLiteToggle:checked {
    background: rgba(245, 185, 66, 0.14);
    color: #F7CA65;
    border: 1px solid rgba(245, 185, 66, 0.45);
    font-weight: 700;
}

/* ---- Topic Chips (YouTube 2026 Soft-Square Monochrome Contrast) ---- */
QWidget#youtubeOnlineRoot QPushButton#ytChipBtn {
    background: #171A22;
    color: #CFD4DF;
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 9px;
    padding: 0 14px;
    font-size: 12.5px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytChipBtn:hover {
    background: #232734;
    color: #FFFFFF;
    border-color: rgba(255, 255, 255, 0.14);
}
QWidget#youtubeOnlineRoot QPushButton#ytChipBtn:checked {
    background: #F4F5F7;
    color: #0A0B0E;
    border: 1px solid #F4F5F7;
    font-weight: 700;
}

/* ---- Borderless Hero-First Home Video Cards ---- */
QWidget#youtubeOnlineRoot QFrame#ytCard {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 14px;
}
QWidget#youtubeOnlineRoot QFrame#ytCard:hover {
    background: rgba(255, 255, 255, 0.042);
    border: 1px solid rgba(255, 255, 255, 0.07);
}
QWidget#youtubeOnlineRoot QPushButton#ytThumbOverlayBtn {
    background: rgba(10, 11, 14, 214);
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 8px;
    padding: 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytThumbOverlayBtn:hover {
    background: rgba(24, 28, 38, 242);
    border-color: rgba(119, 224, 190, 0.72);
}
QWidget#youtubeOnlineRoot QPushButton#ytCardChannel {
    background: transparent;
    border: none;
    color: #9DA3B2;
    font-size: 12.5px;
    font-weight: 500;
    text-align: left;
    padding: 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytCardChannel:hover {
    color: #F4F5F7;
}

/* ---- Watch Stage, Cinema Transport & Restrained Action Controls ---- */
QWidget#youtubeOnlineRoot QFrame#ytStageFrame {
    background: #040507;
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 14px;
}
QWidget#youtubeOnlineRoot QFrame#ytWatchControls {
    background: #101218;
    border: 1px solid rgba(255, 255, 255, 0.065);
    border-radius: 12px;
}
QWidget#youtubeOnlineRoot QFrame#ytWatchControlsFS {
    background: rgba(10, 11, 16, 232);
    border: 1px solid rgba(255, 255, 255, 0.11);
    border-radius: 14px;
    margin: 0 24px 16px 24px;
}
QWidget#youtubeOnlineRoot QPushButton#ytPlayCircle {
    background: #F4F5F7;
    color: #0A0B0E;
    border: none;
    border-radius: 19px;
    padding: 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytPlayCircle:hover {
    background: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytPlayCircle:pressed {
    background: #D7DCE5;
}
QWidget#youtubeOnlineRoot QLabel#ytAudioBadge {
    background: rgba(255, 255, 255, 0.045);
    color: #8DE7CA;
    border: 1px solid rgba(119, 224, 190, 0.24);
    border-radius: 10px;
    padding: 0 10px;
    font-size: 11px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QLabel#ytAudioBadge[lite="true"] {
    background: rgba(245, 185, 66, 0.10);
    color: #F7CA65;
    border: 1px solid rgba(245, 185, 66, 0.30);
}
QWidget#youtubeOnlineRoot QLabel#ytErrorBadge {
    background: rgba(74, 21, 28, 0.85);
    color: #FCA5A5;
    border: 1px solid rgba(248, 113, 113, 0.42);
    border-radius: 10px;
    padding: 0 10px;
    font-size: 11px;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytSubscribeBtn {
    background: #F4F5F7;
    color: #0A0B0E;
    border: none;
    border-radius: 16px;
    padding: 0 16px;
    font-size: 12.5px;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytSubscribeBtn:hover {
    background: #E2E5EC;
}
QWidget#youtubeOnlineRoot QPushButton#ytSubscribeBtn:checked {
    background: #1B1E28;
    color: #CFD4DF;
    border: 1px solid rgba(255, 255, 255, 0.10);
}
QWidget#youtubeOnlineRoot QPushButton#ytSubscribeBtn:checked:hover {
    background: #242836;
}
QWidget#youtubeOnlineRoot QPushButton#ytActionPill {
    background: #161922;
    color: #DCE1EA;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 10px;
    padding: 0 11px;
    font-size: 12px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytActionPill:hover {
    background: #202432;
    border-color: rgba(255, 255, 255, 0.15);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytActionPill:checked {
    background: rgba(68, 26, 40, 0.72);
    color: #FF8FA8;
    border: 1px solid rgba(255, 107, 139, 0.40);
}
QWidget#youtubeOnlineRoot QPushButton#ytActionPill:disabled {
    background: #111319;
    color: #535A6B;
    border: 1px solid rgba(255, 255, 255, 0.04);
}
QWidget#youtubeOnlineRoot QPushButton#ytDownloadPill {
    background: rgba(20, 52, 43, 0.65);
    color: #8BF0CE;
    border: 1px solid rgba(119, 224, 190, 0.34);
    border-radius: 10px;
    padding: 0 12px;
    font-size: 12px;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytDownloadPill:hover {
    background: rgba(27, 68, 56, 0.88);
    border-color: rgba(119, 224, 190, 0.62);
    color: #B6F7E2;
}
QWidget#youtubeOnlineRoot QPushButton#ytPrimaryPill {
    background: #F4F5F7;
    color: #0A0B0E;
    border: none;
    border-radius: 10px;
    padding: 0 14px;
    font-size: 12.5px;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytPrimaryPill:hover {
    background: #77E0BE;
}
QWidget#youtubeOnlineRoot QPushButton#ytWatchChanBtn {
    background: transparent;
    border: none;
    color: #F4F5F7;
    font-size: 14px;
    font-weight: 700;
    text-align: left;
    padding: 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytWatchChanBtn:hover {
    color: #77E0BE;
}
QWidget#youtubeOnlineRoot QPushButton#ytDescToggle {
    background: transparent;
    border: none;
    color: #8DE7CA;
    font-size: 12px;
    font-weight: 600;
    text-align: left;
    padding: 2px 0;
}
QWidget#youtubeOnlineRoot QPushButton#ytDescToggle:hover {
    color: #B6F7E2;
}

/* ---- Clean Borderless Right Rail, Subtle Panels & Rows ---- */
QWidget#youtubeOnlineRoot QFrame#ytPanel {
    background: #11131A;
    border: 1px solid rgba(255, 255, 255, 0.055);
    border-radius: 12px;
}
QWidget#youtubeOnlineRoot QFrame#ytRightRail {
    background: transparent;
    border: none;
    border-left: 1px solid rgba(255, 255, 255, 0.065);
    border-radius: 0px;
}
QWidget#youtubeOnlineRoot QFrame#ytRightSegWrap {
    background: #11131A;
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 10px;
}
QWidget#youtubeOnlineRoot QPushButton#ytRightSegBtn {
    background: transparent;
    color: #8E95A6;
    border: none;
    border-radius: 7px;
    padding: 0 12px;
    font-size: 12.5px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytRightSegBtn:hover {
    color: #F4F5F7;
}
QWidget#youtubeOnlineRoot QPushButton#ytRightSegBtn:checked {
    background: #202430;
    color: #FFFFFF;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QFrame#ytCommentCard {
    background: #101218;
    border: 1px solid rgba(255, 255, 255, 0.055);
    border-radius: 11px;
}
QWidget#youtubeOnlineRoot QFrame#ytRelRow {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 11px;
}
QWidget#youtubeOnlineRoot QFrame#ytRelRow:hover {
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.07);
}
QWidget#youtubeOnlineRoot QFrame#ytRelRowActive {
    background: rgba(25, 58, 49, 0.56);
    border: 1px solid rgba(74, 186, 148, 0.42);
    border-left: 3px solid #77E0BE;
    border-radius: 11px;
}
QWidget#youtubeOnlineRoot QFrame#ytMiniBar {
    background: #11131A;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
}
QWidget#youtubeOnlineRoot QLabel#ytBufferingPill {
    background: rgba(12, 14, 19, 228);
    color: #77E0BE;
    border: 1px solid rgba(74, 186, 148, 0.4);
    border-radius: 10px;
    padding: 0 12px;
    font-size: 12px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QFrame#ytAiProgressBar {
    background: rgba(18, 37, 35, 0.85);
    border: 1px solid rgba(74, 186, 148, 0.34);
    border-radius: 10px;
}
QWidget#youtubeOnlineRoot QLabel#ytSubOverlay {
    background: rgba(8, 10, 14, 226);
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 8px 18px;
    font-size: 16px;
    font-weight: 700;
    margin-bottom: 14px;
}
QWidget#youtubeOnlineRoot QLabel#ytSubOverlayFS {
    background: rgba(8, 10, 14, 230);
    color: #FFFFFF;
    border: none;
    border-radius: 12px;
    padding: 12px 26px 15px 26px;
    font-size: 24px;
    font-weight: 700;
    margin-bottom: 24px;
}

/* ---- Compact Combos (with custom Lucide vector chevron) & Sliders ---- */
QWidget#youtubeOnlineRoot QComboBox#ytCombo {
    background: #161922;
    color: #ECEEF3;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    padding: 4px 24px 4px 10px;
    font-size: 12px;
    font-weight: 600;
    min-height: 24px;
}
QWidget#youtubeOnlineRoot QComboBox#ytCombo:hover {
    border-color: rgba(255, 255, 255, 0.18);
    background: #1E222E;
}
QWidget#youtubeOnlineRoot QComboBox#ytCombo::drop-down {
    border: none;
    width: 22px;
}
QWidget#youtubeOnlineRoot QComboBox#ytCombo::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}
QWidget#youtubeOnlineRoot QComboBox#ytCombo QAbstractItemView {
    background: #151822;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #214C40;
    outline: none;
}
QWidget#youtubeOnlineRoot QSlider#ytSeekSlider::groove:horizontal {
    height: 4px;
    background: rgba(255, 255, 255, 0.16);
    border-radius: 2px;
}
QWidget#youtubeOnlineRoot QSlider#ytSeekSlider::sub-page:horizontal {
    background: #FF2D3A;
    border-radius: 2px;
}
QWidget#youtubeOnlineRoot QSlider#ytSeekSlider::handle:horizontal {
    background: #FFFFFF;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}
QWidget#youtubeOnlineRoot QSlider#ytSeekSlider::handle:horizontal:hover {
    background: #FF5964;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QWidget#youtubeOnlineRoot QSlider#ytVolSlider::groove:horizontal {
    height: 4px;
    background: rgba(255, 255, 255, 0.16);
    border-radius: 2px;
}
QWidget#youtubeOnlineRoot QSlider#ytVolSlider::sub-page:horizontal {
    background: #F4F5F7;
    border-radius: 2px;
}
QWidget#youtubeOnlineRoot QSlider#ytVolSlider::handle:horizontal {
    background: #FFFFFF;
    width: 11px;
    height: 11px;
    margin: -4px 0;
    border-radius: 5px;
}
QWidget#youtubeOnlineRoot QListWidget#ytSuggestPopup {
    background: #151720;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 12px;
    padding: 6px;
    outline: none;
    font-size: 13px;
}
QWidget#youtubeOnlineRoot QListWidget#ytSuggestPopup::item {
    padding: 8px 12px;
    border-radius: 8px;
}
QWidget#youtubeOnlineRoot QListWidget#ytSuggestPopup::item:hover,
QWidget#youtubeOnlineRoot QListWidget#ytSuggestPopup::item:selected {
    background: rgba(255, 255, 255, 0.08);
    color: #FFFFFF;
}
"""

ACCOUNT_DIALOG_STYLE = """
QDialog#ytAccountDialog {
    background: #0B0C10;
    color: #F4F5F7;
    font-family: 'Segoe UI Variable', 'Segoe UI', 'Malgun Gothic', 'Meiryo UI', 'Microsoft YaHei UI', sans-serif;
}
QDialog#ytAccountDialog QScrollArea {
    background: transparent;
    border: none;
}
QDialog#ytAccountDialog QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 0;
}
QDialog#ytAccountDialog QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.16);
    border-radius: 3px;
    min-height: 28px;
}
QDialog#ytAccountDialog QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.30);
}
QDialog#ytAccountDialog QScrollBar::add-line:vertical,
QDialog#ytAccountDialog QScrollBar::sub-line:vertical {
    height: 0px;
}
QDialog#ytAccountDialog QWidget#ytAccScrollBody {
    background: transparent;
    border: none;
}
QDialog#ytAccountDialog QLabel {
    background: transparent;
    border: none;
    color: #F4F5F7;
}
QDialog#ytAccountDialog QFrame#ytGuideCard {
    background: #12161E;
    border: 1px solid rgba(119, 224, 190, 0.24);
    border-radius: 12px;
}
QDialog#ytAccountDialog QFrame#ytAccCard {
    background: #12141C;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 12px;
}
QDialog#ytAccountDialog QCheckBox {
    color: #DCE3EE;
    font-size: 12.5px;
    spacing: 9px;
    padding: 2px 0;
    background: transparent;
}
QDialog#ytAccountDialog QCheckBox:disabled {
    color: #5C6475;
}
QDialog#ytAccountDialog QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.5px solid rgba(255, 255, 255, 0.24);
    background: #0E1016;
}
QDialog#ytAccountDialog QCheckBox::indicator:hover {
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QCheckBox::indicator:checked {
    background: #77E0BE;
    border: 1.5px solid #77E0BE;
}
QDialog#ytAccountDialog QCheckBox::indicator:disabled {
    background: #141720;
    border-color: rgba(255, 255, 255, 0.08);
}
QDialog#ytAccountDialog QLineEdit {
    background: #0F1117;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 6px 12px;
    min-height: 24px;
    font-size: 12.5px;
}
QDialog#ytAccountDialog QLineEdit:focus {
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QLineEdit[vaultActive="true"] {
    background: rgba(16, 46, 38, 0.72);
    color: #93F2D3;
    border: 1px solid rgba(74, 186, 148, 0.52);
    font-weight: 600;
}
QDialog#ytAccountDialog QPushButton#ytVaultMigrateBtn {
    background: rgba(22, 58, 48, 0.78);
    color: #9AF3D6;
    border: 1px solid rgba(74, 186, 148, 0.48);
    border-radius: 9px;
    padding: 6px 14px;
    font-size: 12.5px;
    font-weight: 700;
}
QDialog#ytAccountDialog QPushButton#ytVaultMigrateBtn:hover {
    background: rgba(29, 76, 62, 0.92);
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QComboBox {
    background: #0F1117;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 6px 28px 6px 12px;
    min-height: 24px;
    font-size: 12.5px;
}
QDialog#ytAccountDialog QComboBox::drop-down {
    border: none;
    width: 24px;
}
QDialog#ytAccountDialog QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}
QDialog#ytAccountDialog QComboBox QAbstractItemView {
    background: #161821;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.14);
    selection-background-color: #214C40;
}
QDialog#ytAccountDialog QPushButton {
    background: #1C1F29;
    color: #EBEDF2;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 9px;
    padding: 6px 14px;
    min-height: 24px;
    font-size: 12.5px;
    font-weight: 600;
}
QDialog#ytAccountDialog QPushButton:hover {
    background: #252936;
    border-color: rgba(255, 255, 255, 0.18);
    color: #FFFFFF;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary {
    background: #77E0BE;
    color: #0A0B0E;
    border: none;
    border-radius: 9px;
    padding: 7px 16px;
    font-size: 12.5px;
    font-weight: 700;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary:hover {
    background: #98EED3;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary:disabled {
    background: #21242E;
    color: #676D7E;
}
"""


# =====================================================================
# ASYNC WORKERS & BOUNDED THUMBNAIL CACHE (WITH CIRCULAR AVATARS)
# =====================================================================

class _TaskWorker(QThread):
    """Generic cancellable background worker with generation guard and process ownership."""

    finished_ok = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, generation: int, fn: Callable[..., Any], *, pass_processes: bool = False, parent: QObject | None = None):
        super().__init__(parent)
        self.generation = int(generation)
        self._fn = fn
        self._pass_processes = bool(pass_processes)
        self.processes = OwnedProcesses()

    def run(self) -> None:
        try:
            res = self._fn(self.processes) if self._pass_processes else self._fn()
            if not self.isInterruptionRequested():
                self.finished_ok.emit(self.generation, res)
        except Exception as err:
            if not self.isInterruptionRequested():
                self.failed.emit(self.generation, str(err))
        finally:
            self.processes.stop()
            self.processes.wait()

    def cancel(self) -> None:
        self.requestInterruption()
        self.processes.stop()


class _ThumbDecodeSignals(QObject):
    decoded = Signal(int, str, object, object)  # (gen, url, base_qimage, dict[(w, h, r) -> rounded_qimage])


class _ThumbDecodeRunnable(QRunnable):
    """Off-thread JPEG/WebP decoder & rounded-corner QImage renderer (0ms GUI thread decode stutter!)."""

    def __init__(
        self,
        gen: int,
        url: str,
        raw: bytes,
        specs: set[tuple[int, int, int]],
        max_width: int,
        signals: _ThumbDecodeSignals,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self._gen = int(gen)
        self._url = url
        self._raw = raw
        self._specs = list(specs)
        self._max_width = int(max_width)
        self._signals = signals

    @staticmethod
    def _render_rounded_image(src: QImage, w: int, h: int, radius: int) -> QImage | None:
        if src.isNull() or w <= 0 or h <= 0:
            return None
        scaled = src.scaled(
            w,
            h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - w) // 2)
        y = max(0, (scaled.height() - h) // 2)
        cropped = scaled.copy(x, y, min(w, scaled.width()), min(h, scaled.height()))
        out = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(0)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        path = QPainterPath()
        r = min(radius, w // 2, h // 2)
        path.addRoundedRect(0, 0, w, h, r, r)
        painter.setClipPath(path)
        painter.drawImage(0, 0, cropped)
        painter.end()
        return out

    def run(self) -> None:
        try:
            img = QImage()
            if not img.loadFromData(self._raw):
                self._signals.decoded.emit(self._gen, self._url, None, {})
                return
            if img.width() > self._max_width:
                img = img.scaledToWidth(self._max_width, Qt.TransformationMode.SmoothTransformation)
            rendered: dict[tuple[int, int, int], QImage] = {}
            for w, h, r in self._specs:
                ri = self._render_rounded_image(img, w, h, r)
                if ri is not None:
                    rendered[(w, h, r)] = ri
            self._signals.decoded.emit(self._gen, self._url, img, rendered)
        except Exception:
            try:
                self._signals.decoded.emit(self._gen, self._url, None, {})
            except RuntimeError:
                pass


class _OnlineThumbnailLoader(QObject):
    """RAM-bounded async HTTP + off-thread QImage thumbnail/avatar loader (silky smooth on weak PCs!)."""

    MAX_CACHE = 76
    MAX_RENDERED = 92
    MAX_DECODE_WIDTH = 440

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._nam = QNetworkAccessManager(self)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._decode_signals = _ThumbDecodeSignals(self)
        self._decode_signals.decoded.connect(self._on_decoded)
        self._gen = 1
        self._closed = False
        self._cache: OrderedDict[str, QImage] = OrderedDict()
        self._rendered: OrderedDict[tuple[str, int, int, int], QPixmap] = OrderedDict()
        self._pending: dict[str, list[tuple[weakref.ref, QSize, int, Callable[[QPixmap], None] | None]]] = {}
        self._decoding_targets: dict[str, list[tuple[weakref.ref, QSize, int, Callable[[QPixmap], None] | None]]] = {}
        self._active_replies: set[QNetworkReply] = set()

    def load(
        self,
        url: str,
        target_label: QLabel,
        target_size: QSize,
        *,
        radius: int = 8,
        on_loaded: Callable[[QPixmap], None] | None = None,
    ) -> None:
        if self._closed:
            return
        u = str(url or "").strip()
        if not u:
            return
        rkey = (u, target_size.width(), target_size.height(), radius)
        if rkey in self._rendered:
            out = self._rendered[rkey]
            self._rendered.move_to_end(rkey)
            target_label.setPixmap(out)
            if on_loaded is not None:
                try:
                    on_loaded(out)
                except Exception:
                    pass
            return
        if u in self._cache:
            img = self._cache[u]
            self._cache.move_to_end(u)
            out = self._apply_and_cache(u, target_label, img, target_size, radius)
            if out is not None and on_loaded is not None:
                try:
                    on_loaded(out)
                except Exception:
                    pass
            return
        ref = weakref.ref(target_label)
        if u in self._decoding_targets:
            self._decoding_targets[u].append((ref, target_size, radius, on_loaded))
            return
        if u in self._pending:
            self._pending[u].append((ref, target_size, radius, on_loaded))
            return
        self._pending[u] = [(ref, target_size, radius, on_loaded)]
        req = QNetworkRequest(QUrl(u))
        req.setRawHeader(b"User-Agent", b"Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
        reply = self._nam.get(req)
        self._active_replies.add(reply)
        reply.finished.connect(lambda r=reply, key=u: self._on_finished(r, key))

    def _on_finished(self, reply: QNetworkReply, url: str) -> None:
        self._active_replies.discard(reply)
        targets = self._pending.pop(url, [])
        try:
            if self._closed:
                return
            if reply.error() == QNetworkReply.NetworkError.NoError:
                raw = bytes(reply.readAll())
                # Drop targets whose labels were already deleted (e.g., user switched tab/view)
                live_targets = [t for t in targets if t[0]() is not None]
                if not live_targets or not raw:
                    return
                specs = {(sz.width(), sz.height(), rad) for _ref, sz, rad, _cb in live_targets}
                self._decoding_targets[url] = live_targets
                task = _ThumbDecodeRunnable(
                    self._gen,
                    url,
                    raw,
                    specs,
                    self.MAX_DECODE_WIDTH,
                    self._decode_signals,
                )
                self._pool.start(task)
        finally:
            reply.deleteLater()

    def _on_decoded(self, gen: int, url: str, base_img: Any, rendered_map: Any) -> None:
        targets = self._decoding_targets.pop(url, [])
        if self._closed or gen != self._gen or base_img is None or not isinstance(base_img, QImage) or base_img.isNull():
            return
        self._cache[url] = base_img
        self._cache.move_to_end(url)
        while len(self._cache) > self.MAX_CACHE:
            self._cache.popitem(last=False)

        pre_map = rendered_map if isinstance(rendered_map, dict) else {}
        for ref, sz, rad, cb in targets:
            lbl = ref()
            if lbl is None:
                continue
            try:
                spec = (sz.width(), sz.height(), rad)
                rkey = (url, sz.width(), sz.height(), rad)
                pre_img = pre_map.get(spec)
                if isinstance(pre_img, QImage) and not pre_img.isNull():
                    out = QPixmap.fromImage(pre_img)
                    self._rendered[rkey] = out
                    self._rendered.move_to_end(rkey)
                    while len(self._rendered) > self.MAX_RENDERED:
                        self._rendered.popitem(last=False)
                    lbl.setPixmap(out)
                else:
                    out = self._apply_and_cache(url, lbl, base_img, sz, rad)
                if out is not None and cb is not None:
                    cb(out)
            except RuntimeError:
                pass

    def _apply_and_cache(
        self, url: str, label: QLabel, img_or_pix: QImage | QPixmap, target_size: QSize, radius: int
    ) -> QPixmap | None:
        rkey = (url, target_size.width(), target_size.height(), radius)
        cached = self._rendered.get(rkey)
        if cached is not None:
            self._rendered.move_to_end(rkey)
            label.setPixmap(cached)
            return cached
        if isinstance(img_or_pix, QImage):
            ri = _ThumbDecodeRunnable._render_rounded_image(
                img_or_pix, target_size.width(), target_size.height(), radius
            )
            out = QPixmap.fromImage(ri) if (ri is not None and not ri.isNull()) else None
        else:
            out = self._render_rounded(img_or_pix, target_size, radius)
        if out is not None:
            self._rendered[rkey] = out
            self._rendered.move_to_end(rkey)
            while len(self._rendered) > self.MAX_RENDERED:
                self._rendered.popitem(last=False)
            label.setPixmap(out)
        return out

    @staticmethod
    def _render_rounded(pix: QPixmap, target_size: QSize, radius: int) -> QPixmap | None:
        if pix.isNull() or target_size.width() <= 0 or target_size.height() <= 0:
            return None
        scaled = pix.scaled(
            target_size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target_size.width()) // 2)
        y = max(0, (scaled.height() - target_size.height()) // 2)
        cropped = scaled.copy(x, y, min(target_size.width(), scaled.width()), min(target_size.height(), scaled.height()))

        out = QPixmap(target_size)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        path = QPainterPath()
        r = min(radius, target_size.width() // 2, target_size.height() // 2)
        path.addRoundedRect(0, 0, target_size.width(), target_size.height(), r, r)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
        painter.end()
        return out

    def set_ultra_lite(self, enabled: bool) -> None:
        """Tighten thumbnail decode resolution & LRU budgets dramatically for older/low-RAM PCs."""
        if bool(enabled):
            self.MAX_DECODE_WIDTH = 224
            self.MAX_CACHE = 24
            self.MAX_RENDERED = 28
            self.trim_memory(keep_base=14, keep_rendered=18)
        else:
            self.MAX_DECODE_WIDTH = 440
            self.MAX_CACHE = 76
            self.MAX_RENDERED = 92

    def trim_memory(self, *, keep_base: int = 24, keep_rendered: int = 28) -> None:
        """Trim cached thumbnails/pixmaps when entering Watch view or leaving YouTube tab."""
        while len(self._rendered) > keep_rendered:
            self._rendered.popitem(last=False)
        while len(self._cache) > keep_base:
            self._cache.popitem(last=False)

    def shutdown(self) -> None:
        self._closed = True
        self._gen += 1
        for reply in list(self._active_replies):
            try:
                reply.abort()
                reply.deleteLater()
            except Exception:
                pass
        self._active_replies.clear()
        self._pending.clear()
        self._decoding_targets.clear()
        try:
            self._pool.clear()
            self._pool.waitForDone(500)
        except Exception:
            pass
        self._rendered.clear()
        self._cache.clear()


# =====================================================================
# CUSTOM INTERACTIVE WIDGETS (CHEVRON COMBO, ANIMATED SEEK BAR, FLUID CARD)
# =====================================================================

class _CleanComboBox(QComboBox):
    """QComboBox with crisp Lucide vector chevron-down indicator (zero blank/broken OS arrows)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._hovered = False

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = "#F4F5F7" if self._hovered else "#8E95A6"
        pm = icon("chevron-down", col).pixmap(QSize(13, 13))
        x = self.width() - 19
        y = (self.height() - 13) // 2
        p.drawPixmap(x, y, pm)
        p.end()


class _CleanCheckBox(QCheckBox):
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
        pen = QPen(QColor("#0A0B0E" if self.isEnabled() else "#5C6475"), 2.1)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx = float(r.x())
        cy = float(r.y())
        rw = float(r.width())
        rh = float(r.height())
        path = QPainterPath()
        path.moveTo(cx + rw * 0.24, cy + rh * 0.52)
        path.lineTo(cx + rw * 0.44, cy + rh * 0.72)
        path.lineTo(cx + rw * 0.78, cy + rh * 0.30)
        p.drawPath(path)
        p.end()


class _ClickSeekSlider(QSlider):
    """Cinema-grade YouTube scrub bar with smooth hover expansion, chapter ticks & floating time bubble."""

    drag_preview = Signal(int)
    seek_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName("ytSeekSlider")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(22)
        self._chapters: list[OnlineChapter] = []
        self._dragging = False
        self._hovered = False
        self._hover_x = -1.0
        self._hover_t = 0.0
        self._ultra_lite = False
        self._bubble: QLabel | None = None
        self._last_painted_px = -999.0

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(140)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_anim_val)

    def set_ultra_lite(self, enabled: bool) -> None:
        self._ultra_lite = bool(enabled)
        if self._ultra_lite and self._hover_anim.state() == QVariantAnimation.State.Running:
            self._hover_anim.stop()
            self._hover_t = 1.0 if (self._hovered or self._dragging) else 0.0
            self.update()

    def _on_hover_anim_val(self, val: Any) -> None:
        self._hover_t = float(val or 0.0)
        self.update()

    def _animate_hover(self, active: bool) -> None:
        target = 1.0 if active else 0.0
        if self._ultra_lite:
            self._hover_anim.stop()
            self._hover_t = target
            self.update()
            return
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _ensure_bubble(self) -> QLabel:
        if self._bubble is None:
            b = QLabel(None)
            b.setWindowFlags(
                Qt.WindowType.ToolTip
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            b.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            b.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            b.setStyleSheet(
                "QLabel { background: #141720; color: #F4F5F7; "
                "border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 7px; "
                "padding: 3px 9px; font-family: 'Segoe UI', Consolas, sans-serif; "
                "font-size: 11.5px; font-weight: 700; }"
            )
            b.hide()
            self._bubble = b
        return self._bubble

    def _hide_bubble(self) -> None:
        if self._bubble is not None:
            self._bubble.hide()

    def _update_bubble(self, x: float, val_ms: int) -> None:
        if self.maximum() <= 0 or not self.isVisible():
            self._hide_bubble()
            return
        sec = max(0.0, val_ms / 1000.0)
        tip = format_seconds_mmss(sec)
        for ch in self._chapters:
            if sec >= ch.start_sec and (ch.end_sec <= 0 or sec < ch.end_sec):
                ch_name = ch.title if len(ch.title) <= 30 else (ch.title[:29].rstrip() + "…")
                tip = f"{tip}  ·  {ch_name}"
                break
        if self._ultra_lite:
            self.setToolTip(tip)
            return
        b = self._ensure_bubble()
        b.setText(tip)
        b.adjustSize()
        cx = max(6.0, min(float(self.width() - 6), float(x)))
        gp = self.mapToGlobal(QPoint(int(round(cx)), 0))
        bx = gp.x() - b.width() // 2
        by = gp.y() - b.height() - 6
        scr = self.screen()
        if scr is not None:
            geo = scr.availableGeometry()
            bx = max(geo.left() + 6, min(geo.right() - b.width() - 6, bx))
            by = max(geo.top() + 6, by)
        b.move(bx, by)
        if not b.isVisible():
            b.show()

    def set_chapters(self, chapters: list[OnlineChapter]) -> None:
        self._chapters = list(chapters or [])
        self.update()

    def _value_at_x(self, x: float) -> int:
        w = max(1, self.width())
        ratio = max(0.0, min(1.0, float(x) / float(w)))
        return int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_x = -1.0
        if not self._dragging:
            self._animate_hover(False)
            self._hide_bubble()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._hide_bubble()
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > 0:
            self._dragging = True
            self._hover_x = float(event.position().x())
            val = self._value_at_x(self._hover_x)
            self.setValue(val)
            self._animate_hover(True)
            self._update_bubble(self._hover_x, val)
            self.drag_preview.emit(val)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.maximum() > 0:
            self._hover_x = float(event.position().x())
            val_ms = self._value_at_x(self._hover_x)
            if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
                self.setValue(val_ms)
                self._update_bubble(self._hover_x, val_ms)
                self.drag_preview.emit(val_ms)
                self.update()
                event.accept()
                return
            self._update_bubble(self._hover_x, val_ms)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._hover_x = float(event.position().x())
            val = self._value_at_x(self._hover_x)
            self.setValue(val)
            if not self._hovered:
                self._animate_hover(False)
                self._hide_bubble()
            self.seek_requested.emit(val)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if w <= 4.0:
            p.end()
            return

        t = max(0.0, min(1.0, self._hover_t))
        groove_h = 3.5 + 2.5 * t
        pad = 7.0
        track_w = max(1.0, w - 2.0 * pad)
        cy = h * 0.5
        gy = cy - groove_h * 0.5
        rad = groove_h * 0.5

        # 1. Base track
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 38))
        p.drawRoundedRect(QRectF(pad, gy, track_w, groove_h), rad, rad)

        # 2. Hover ghost fill up to cursor
        if self._hovered and self._hover_x >= pad and self.maximum() > 0:
            hx = max(pad, min(pad + track_w, self._hover_x))
            p.setBrush(QColor(255, 255, 255, 58))
            p.drawRoundedRect(QRectF(pad, gy, hx - pad, groove_h), rad, rad)

        # 3. Played fill
        rng = max(1, self.maximum() - self.minimum())
        ratio = max(0.0, min(1.0, float(self.value() - self.minimum()) / float(rng))) if self.maximum() > self.minimum() else 0.0
        fill_w = track_w * ratio
        if fill_w > 0.5:
            grad = QLinearGradient(pad, 0.0, pad + max(1.0, fill_w), 0.0)
            grad.setColorAt(0.0, QColor("#FF2D3A"))
            grad.setColorAt(1.0, QColor("#FF5864"))
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(QRectF(pad, gy, fill_w, groove_h), rad, rad)

        # 4. Chapter notches
        if self._chapters and self.maximum() > 0:
            p.setBrush(QColor("#0A0B0E"))
            dur_s = self.maximum() / 1000.0
            for ch in self._chapters:
                if 1.0 < ch.start_sec < (dur_s - 1.0):
                    cx = pad + track_w * (ch.start_sec / dur_s)
                    p.drawRect(QRectF(cx - 1.0, gy - 0.5, 2.0, groove_h + 1.0))

        # 5. Smooth animated circular thumb with subtle halo on hover/drag
        thumb_x = pad + fill_w
        if t > 0.04 or self._dragging:
            halo_r = 10.0 * t
            p.setBrush(QColor(255, 45, 58, int(60 * t)))
            p.drawEllipse(QPointF(thumb_x, cy), halo_r, halo_r)
        thumb_r = 4.5 + 2.2 * t if (ratio > 0.0 or t > 0.05) else 0.0
        if thumb_r > 0.5:
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(thumb_x, cy), thumb_r, thumb_r)
        p.end()

    def set_playback_value(self, pos_ms: int) -> None:
        """Update playback position while skipping redundant sub-pixel repaints to protect video FPS."""
        val = max(self.minimum(), min(self.maximum(), int(pos_ms))) if self.maximum() > self.minimum() else 0
        rng = max(1, self.maximum() - self.minimum())
        track_w = max(1.0, float(self.width()) - 14.0)
        new_px = (float(val - self.minimum()) / float(rng)) * track_w
        if abs(new_px - self._last_painted_px) < 0.5 and val > self.minimum() and val < self.maximum():
            return
        self._last_painted_px = new_px
        self.blockSignals(True)
        self.setValue(val)
        self.blockSignals(False)

    def cleanup(self) -> None:
        if self._hover_anim.state() == QVariantAnimation.State.Running:
            self._hover_anim.stop()
        if self._bubble is not None:
            try:
                self._bubble.hide()
                self._bubble.deleteLater()
            except RuntimeError:
                pass
            self._bubble = None


class _StageSpinnerOverlay(QWidget):
    """YouTube-style smooth centered circular loading spinner floating crisply over GPU video."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(68, 68)
        self._angle = 0.0
        self._ultra_lite = False
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_ultra_lite(self, enabled: bool) -> None:
        self._ultra_lite = bool(enabled)
        self._timer.setInterval(90 if self._ultra_lite else 16)

    def _tick(self) -> None:
        step = 30.0 if self._ultra_lite else 6.8
        self._angle = (self._angle + step) % 360.0
        self.update()

    def start_spinning(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        if not self.isVisible():
            self.show()
        self.raise_()

    def stop_spinning(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        if self.isVisible():
            self.hide()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Subtle obsidian circular glass backing
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.setBrush(QColor(10, 12, 18, 178))
        p.drawEllipse(QRectF(3.0, 3.0, 62.0, 62.0))
        # Faint circular track
        arc_rect = QRectF(17.0, 17.0, 34.0, 34.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 42), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(arc_rect)
        # Smooth rotating bright YouTube-style arc
        pen = QPen(QColor("#F4F6FA"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        start_16 = int(round((90.0 - self._angle) * 16.0))
        span_16 = -int(round(240.0 * 16.0))
        p.drawArc(arc_rect, start_16, span_16)
        p.end()

    def cleanup(self) -> None:
        self._timer.stop()
        self.hide()
        self.deleteLater()


def _elide_two_lines(text: str, max_chars_per_line: int = 38) -> str:
    clean = " ".join(str(text or "").split())
    limit = max(24, max_chars_per_line * 2)
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


_AVATAR_PALETTES: tuple[tuple[str, str], ...] = (
    ("#1B322C", "#7AE5C4"),
    ("#25233E", "#B6A8FF"),
    ("#352719", "#F7C57A"),
    ("#1B2D3E", "#87CEFF"),
    ("#381F2D", "#FF9BB8"),
    ("#213022", "#9EE493"),
    ("#332320", "#FFA88C"),
    ("#232B38", "#C2D0E6"),
)


def _avatar_palette(seed: str) -> tuple[str, str]:
    s = str(seed or "Y").strip()
    h = 0
    for ch in s:
        h = (h * 33 + ord(ch)) & 0xFFFFFFFF
    return _AVATAR_PALETTES[h % len(_AVATAR_PALETTES)]


class _AmbientAudioStage(QWidget):
    """Spotify / Apple Music style Audio-Only Hi-Fi cover stage with dynamic artwork ambient glow."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._accent = QColor("#1D4E42")
        self._accent2 = QColor("#182942")
        self._ultra_lite = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 24, 32, 24)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(14)

        self.lbl_audio_art = QLabel()
        self.lbl_audio_art.setFixedSize(356, 200)
        self.lbl_audio_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_audio_art.setStyleSheet(
            "background: #141720; border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 14px;"
        )

        self.lbl_audio_title = QLabel("")
        self.lbl_audio_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_audio_title.setWordWrap(True)
        self.lbl_audio_title.setMaximumWidth(640)
        self.lbl_audio_title.setStyleSheet(
            "color: #F7F8FA; font-size: 20px; font-weight: 800; letter-spacing: -0.2px; "
            "background: transparent; border: none;"
        )

        self.lbl_audio_artist = QLabel("")
        self.lbl_audio_artist.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_audio_artist.setStyleSheet(
            "color: #88ECD0; font-size: 14px; font-weight: 600; background: transparent; border: none;"
        )

        self.lbl_audio_subpill = QLabel("HI-FI 64-BIT · WASAPI · AUDIO ONLY")
        self.lbl_audio_subpill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_audio_subpill.setStyleSheet(
            "background: rgba(10, 11, 14, 155); color: #B8C0D0; "
            "border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 11px; "
            "padding: 3px 12px; font-size: 10.5px; font-weight: 700; letter-spacing: 0.7px;"
        )

        lay.addWidget(self.lbl_audio_art, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(2)
        lay.addWidget(self.lbl_audio_title, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.lbl_audio_artist, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.lbl_audio_subpill, alignment=Qt.AlignmentFlag.AlignHCenter)

    def set_ultra_lite(self, enabled: bool) -> None:
        self._ultra_lite = bool(enabled)
        self.update()

    def set_mode_badge(self, text: str) -> None:
        self.lbl_audio_subpill.setText(str(text or "HI-FI 64-BIT · WASAPI · AUDIO ONLY"))

    def set_ambient_from_pixmap(self, pix: QPixmap | None) -> None:
        if self._ultra_lite:
            return
        if pix is None or pix.isNull():
            self._accent = QColor("#1D4E42")
            self._accent2 = QColor("#182942")
            self.update()
            return
        try:
            small = pix.toImage().scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
            r_sum = g_sum = b_sum = cnt = 0
            for y in range(2, 14):
                for x in range(2, 14):
                    c = small.pixelColor(x, y)
                    r_sum += c.red()
                    g_sum += c.green()
                    b_sum += c.blue()
                    cnt += 1
            if cnt > 0:
                avg = QColor(r_sum // cnt, g_sum // cnt, b_sum // cnt)
                h, s, v, _ = avg.getHsv()
                h = max(0, h)
                s = max(90, min(195, s + 40))
                v = max(85, min(145, v))
                self._accent = QColor.fromHsv(h, s, v)
                self._accent2 = QColor.fromHsv((h + 28) % 360, max(70, s - 30), max(55, v - 35))
                self.update()
        except Exception:
            pass

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        rect = self.rect()
        if self._ultra_lite:
            # Ultra-Lite Old-PC Mode: crisp zero-overhead solid dark stage (zero radial gradient blending!)
            p.fillRect(rect, QColor("#0B0D12"))
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Deep obsidian base
        base = QLinearGradient(0, 0, rect.width(), rect.height())
        base.setColorAt(0.0, QColor("#0B0D12"))
        base.setColorAt(1.0, QColor("#08090D"))
        p.fillRect(rect, base)

        # Primary ambient artwork glow centered behind album art
        cx = rect.width() * 0.5
        cy = rect.height() * 0.38
        rad1 = max(rect.width(), rect.height()) * 0.58
        g1 = QRadialGradient(cx, cy, rad1)
        c1 = QColor(self._accent)
        c1.setAlpha(122)
        c1_mid = QColor(self._accent)
        c1_mid.setAlpha(44)
        g1.setColorAt(0.0, c1)
        g1.setColorAt(0.48, c1_mid)
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(rect, g1)

        # Secondary subtle offset bloom for depth
        g2 = QRadialGradient(rect.width() * 0.78, rect.height() * 0.72, rad1 * 0.65)
        c2 = QColor(self._accent2)
        c2.setAlpha(72)
        g2.setColorAt(0.0, c2)
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(rect, g2)
        p.end()


class _OnlineVideoCard(QFrame):
    """Borderless, hero-first 16:9 YouTube Desktop card with hover quick-actions & colorful avatars."""

    clicked = Signal(object)
    channel_clicked = Signal(str, str)
    queue_clicked = Signal(object)
    download_clicked = Signal(object)

    def __init__(
        self,
        item: OnlineVideoItem,
        thumb_loader: _OnlineThumbnailLoader,
        *,
        card_width: int = 324,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item = item
        self.setObjectName("ytCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        cw = max(280, int(card_width))
        tw = cw - 12
        th = max(152, int(round(tw * 9.0 / 16.0)))
        self.setFixedWidth(cw)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 10)
        root.setSpacing(10)

        # 16:9 Hero Thumbnail container with crisp overlaid duration/LIVE badge & hover quick actions
        thumb_wrap = QWidget()
        thumb_wrap.setFixedSize(tw, th)
        thumb_wrap.setStyleSheet("background: #12141B; border-radius: 12px;")
        t_grid = QGridLayout(thumb_wrap)
        t_grid.setContentsMargins(0, 0, 0, 0)

        self.lbl_thumb = QLabel()
        self.lbl_thumb.setFixedSize(tw, th)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #151822, stop:1 #0F1118); "
            "border-radius: 12px; color: #5E6678; font-weight: 700;"
        )
        if item.item_type == "channel":
            self.lbl_thumb.setText("CHANNEL")
        elif item.item_type == "playlist":
            self.lbl_thumb.setText("PLAYLIST")
        else:
            self.lbl_thumb.setPixmap(icon("play", "#2E3444").pixmap(QSize(26, 26)))
        t_grid.addWidget(self.lbl_thumb, 0, 0)

        # Hover-only subtle centered play indicator (instant crisp feedback on card hover!)
        self._hover_play: QLabel | None = None
        if item.item_type == "video":
            hp = QLabel()
            hp.setFixedSize(44, 44)
            hp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hp.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            hp.setStyleSheet(
                "background: rgba(10, 11, 14, 188); "
                "border: 1px solid rgba(255, 255, 255, 0.22); border-radius: 22px;"
            )
            hp.setPixmap(icon("play", "#FFFFFF").pixmap(QSize(18, 18)))
            hp.hide()
            self._hover_play = hp
            t_grid.addWidget(hp, 0, 0, Qt.AlignmentFlag.AlignCenter)

        # Hover-only top-right quick action pills (clean at rest, instant access on hover!)
        self._hover_actions: QWidget | None = None
        if item.item_type == "video":
            act_wrap = QWidget()
            act_wrap.setStyleSheet("background: transparent;")
            al = QHBoxLayout(act_wrap)
            al.setContentsMargins(0, 8, 8, 0)
            al.setSpacing(5)

            btn_q = QPushButton()
            btn_q.setObjectName("ytThumbOverlayBtn")
            btn_q.setFixedSize(30, 30)
            btn_q.setCursor(Qt.CursorShape.PointingHandCursor)
            button_icon(btn_q, "plus", tr_pair("Thêm vào hàng đợi", "Add to queue"), color=TEXT, size=15)
            btn_q.clicked.connect(lambda: self.queue_clicked.emit(self.item))
            al.addWidget(btn_q)

            btn_dl = QPushButton()
            btn_dl.setObjectName("ytThumbOverlayBtn")
            btn_dl.setFixedSize(30, 30)
            btn_dl.setCursor(Qt.CursorShape.PointingHandCursor)
            button_icon(btn_dl, "download", tr_pair("Tải về BoTube", "Download to BoTube"), color=ACCENT, size=15)
            btn_dl.clicked.connect(lambda: self.download_clicked.emit(self.item))
            al.addWidget(btn_dl)

            act_wrap.hide()
            self._hover_actions = act_wrap
            t_grid.addWidget(act_wrap, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)

        badge_text = ""
        if item.is_live:
            badge_text = "LIVE"
        elif item.item_type == "playlist":
            badge_text = item.video_count_text or "Playlist"
        elif item.item_type == "channel":
            badge_text = tr_pair("Kênh", "Channel")
        elif item.duration_text:
            badge_text = item.duration_text

        if badge_text:
            badge = QLabel(badge_text)
            if item.is_live:
                badge.setStyleSheet(
                    "background: #E11D48; color: #FFFFFF; border-radius: 5px; "
                    "padding: 2px 7px; font-size: 10.5px; font-weight: 800; margin: 7px;"
                )
            elif item.item_type == "playlist":
                badge.setStyleSheet(
                    "background: rgba(10, 11, 14, 224); color: #7CE8C5; border: 1px solid rgba(119, 224, 190, 0.35); "
                    "border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 700; margin: 7px;"
                )
            else:
                badge.setStyleSheet(
                    "background: rgba(8, 9, 12, 222); color: #F4F5F7; "
                    "border-radius: 6px; padding: 2px 7px; font-size: 11px; font-weight: 700; margin: 7px;"
                )
            t_grid.addWidget(badge, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)

        root.addWidget(thumb_wrap)

        # Info Row: Crisp 36px Circular Channel Avatar + Larger 14px Title & Clean Metadata
        info_row = QHBoxLayout()
        info_row.setContentsMargins(2, 0, 2, 0)
        info_row.setSpacing(11)

        avatar_lbl = QLabel()
        avatar_lbl.setFixedSize(36, 36)
        avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        initials = (item.channel_name or item.title or "Y").strip()[:1].upper()
        av_bg, av_fg = _avatar_palette(item.channel_name or item.title)
        avatar_lbl.setText(initials)
        avatar_lbl.setStyleSheet(
            f"background: {av_bg}; color: {av_fg}; border-radius: 18px; font-size: 13px; font-weight: 800;"
        )
        if item.channel_avatar:
            thumb_loader.load(item.channel_avatar, avatar_lbl, QSize(36, 36), radius=18)
        info_row.addWidget(avatar_lbl, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(3)

        chars_per_line = max(26, (tw - 54) // 7)
        lbl_title = QLabel(_elide_two_lines(item.title, chars_per_line))
        lbl_title.setWordWrap(True)
        lbl_title.setFixedHeight(44)
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lbl_title.setStyleSheet("color: #F4F5F7; font-size: 14px; font-weight: 700;")
        lbl_title.setToolTip(item.title)
        text_col.addWidget(lbl_title)

        ch_name = item.channel_name or ("YouTube" if item.item_type != "channel" else item.title)
        ch_btn = QPushButton(ch_name[:32] + ("…" if len(ch_name) > 32 else ""))
        ch_btn.setObjectName("ytCardChannel")
        ch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ch_btn.setToolTip(ch_name)
        ch_btn.clicked.connect(lambda: self.channel_clicked.emit(item.channel_id, ch_name))
        text_col.addWidget(ch_btn)

        stats_parts = [p for p in (item.views_text, item.published_text) if p]
        stats_str = " · ".join(stats_parts) if stats_parts else ("Playlist" if item.item_type == "playlist" else "")
        lbl_stats = QLabel(stats_str)
        lbl_stats.setStyleSheet("color: #727989; font-size: 12px;")
        text_col.addWidget(lbl_stats)

        info_row.addLayout(text_col, 1)
        root.addLayout(info_row)

        if item.thumbnail_url:
            thumb_loader.load(item.thumbnail_url, self.lbl_thumb, QSize(tw, th), radius=12)

    def enterEvent(self, event) -> None:
        if self._hover_actions is not None:
            self._hover_actions.show()
        if self._hover_play is not None:
            self._hover_play.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_actions is not None:
            self._hover_actions.hide()
        if self._hover_play is not None:
            self._hover_play.hide()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.item)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _CompactRelatedRow(QFrame):
    """Spacious, unclipped YouTube Watch right-column Up Next / Queue row."""

    clicked = Signal(object)

    THUMB_SIZE = QSize(134, 75)
    QUEUE_THUMB_SIZE = QSize(112, 63)

    def __init__(
        self,
        item: OnlineVideoItem,
        thumb_loader: _OnlineThumbnailLoader,
        *,
        is_active: bool = False,
        index_num: int | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item = item
        self.setObjectName("ytRelRowActive" if is_active else "ytRelRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        thumb_sz = self.QUEUE_THUMB_SIZE if index_num is not None else self.THUMB_SIZE
        self.setFixedHeight(88 if index_num is not None else 94)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(self)
        row.setContentsMargins(7, 6, 8, 6)
        row.setSpacing(9)

        if index_num is not None:
            lbl_idx = QLabel()
            lbl_idx.setFixedWidth(18)
            lbl_idx.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if is_active:
                lbl_idx.setPixmap(icon("play", ACCENT).pixmap(QSize(13, 13)))
            else:
                lbl_idx.setText(str(index_num))
                lbl_idx.setStyleSheet("color: #727989; font-size: 11.5px; font-weight: 700;")
            row.addWidget(lbl_idx)

        thumb_wrap = QWidget()
        thumb_wrap.setFixedSize(thumb_sz)
        thumb_wrap.setStyleSheet("background: #0D0F14; border-radius: 8px;")
        t_grid = QGridLayout(thumb_wrap)
        t_grid.setContentsMargins(0, 0, 0, 0)

        lbl_thumb = QLabel()
        lbl_thumb.setFixedSize(thumb_sz)
        lbl_thumb.setStyleSheet("background: #141720; border-radius: 8px;")
        t_grid.addWidget(lbl_thumb, 0, 0)

        if item.duration_text:
            dur = QLabel(item.duration_text)
            dur.setStyleSheet(
                "background: rgba(8, 9, 12, 224); color: #F4F5F7; border-radius: 5px; "
                "padding: 1px 5px; font-size: 10px; font-weight: 700; margin: 4px;"
            )
            t_grid.addWidget(dur, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)

        row.addWidget(thumb_wrap)

        col = QVBoxLayout()
        col.setContentsMargins(0, 1, 0, 1)
        col.setSpacing(2)

        lbl_t = QLabel(_elide_two_lines(item.title, 24 if index_num is not None else 27))
        lbl_t.setWordWrap(True)
        lbl_t.setMaximumHeight(42)
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lbl_t.setStyleSheet(f"color: {'#A7F3DC' if is_active else '#F2F4F8'}; font-size: 12.5px; font-weight: 600;")
        lbl_t.setToolTip(item.title)
        col.addWidget(lbl_t)

        lbl_ch = QLabel((item.channel_name or "YouTube")[:26])
        lbl_ch.setStyleSheet("color: #9DA3B2; font-size: 11.5px;")
        col.addWidget(lbl_ch)

        stats = " · ".join(p for p in (item.views_text, item.published_text) if p)
        if stats:
            max_s = 26 if index_num is not None else 32
            lbl_v = QLabel(stats[:max_s] + ("…" if len(stats) > max_s else ""))
            lbl_v.setStyleSheet("color: #6E7585; font-size: 11px;")
            col.addWidget(lbl_v)
        col.addStretch(1)
        row.addLayout(col, 1)

        if item.thumbnail_url:
            thumb_loader.load(item.thumbnail_url, lbl_thumb, thumb_sz, radius=8)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.item)
            event.accept()
            return
        super().mouseReleaseEvent(event)


# =====================================================================
# STREAMLINED ACCOUNT & PLAYLIST SYNC DIALOG (1-CLICK VERIFICATION)
# =====================================================================

class _YouTubeAccountDialog(QDialog):
    """Clean, commercial YouTube Account Connection & Playlist Import dialog."""

    playlist_import_requested = Signal(str, str)  # (url_or_special, title_hint)

    def __init__(
        self,
        profile: YouTubeOnlineProfileStore,
        client: YouTubeOnlineClient | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("ytAccountDialog")
        self.profile = profile
        self.client = client or YouTubeOnlineClient(profile_store=profile)
        self._verify_worker: _TaskWorker | None = None
        self._vault_active: bool = False

        self.setWindowTitle(tr_pair("Tài khoản YouTube & Đồng bộ", "YouTube Account & Sync"))
        self.setStyleSheet(ACCOUNT_DIALOG_STYLE)
        self.setMinimumSize(700, 560)
        scr = QGuiApplication.primaryScreen()
        max_h = (scr.availableGeometry().height() - 60) if scr is not None else 760
        self.resize(740, min(760, max(580, max_h)))

        outer_root = QVBoxLayout(self)
        outer_root.setContentsMargins(20, 16, 20, 16)
        outer_root.setSpacing(12)

        hdr = QLabel(tr_pair("Kết nối Tài khoản YouTube & Cài đặt AI", "Connect YouTube Account & AI Settings"))
        hdr.setStyleSheet("font-size: 18px; font-weight: 700; color: #F4F8FD;")
        outer_root.addWidget(hdr)

        # Scrollable cards body so controls NEVER get vertically squished or clipped at any DPI!
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ytAccScrollBody")
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 6, 4)
        root.setSpacing(12)

        # GUIDE CARD RIGHT AT THE TOP: Collapsible compact 1-line header + quick copy buttons (zero wall-of-text!)
        guide_card = QFrame()
        guide_card.setObjectName("ytGuideCard")
        gl = QVBoxLayout(guide_card)
        gl.setContentsMargins(14, 10, 14, 10)
        gl.setSpacing(8)
        g_hdr = QHBoxLayout()
        g_hdr.setSpacing(8)
        g_ico = QLabel()
        g_ico.setFixedSize(16, 16)
        g_ico.setPixmap(icon("shield-check", ACCENT).pixmap(QSize(16, 16)))
        lbl_g_title = QLabel(
            tr_pair(
                "Hướng dẫn Cookie an toàn (30 giây · Chỉ đọc · Mã hóa DPAPI)",
                "Safe Cookie Guide (30s · Read-only · Windows DPAPI Vault)",
            )
        )
        lbl_g_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #8DE7CA;")
        self._guide_expanded = False
        self.btn_toggle_guide = QPushButton(tr_pair("Chi tiết ▾", "Details ▾"))
        self.btn_toggle_guide.setFixedHeight(28)
        self.btn_toggle_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_guide.clicked.connect(self._toggle_guide_details)
        g_hdr.addWidget(g_ico)
        g_hdr.addWidget(lbl_g_title, 1)
        g_hdr.addWidget(self.btn_toggle_guide)
        gl.addLayout(g_hdr)

        ext_name = "Get cookies.txt LOCALLY"
        ext_url = "https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc"
        self.lbl_g_body = QLabel(
            tr_pair(
                "• <b>Cách 1 (Nhanh nhất):</b> Đăng nhập YouTube trên <b>Firefox</b> → chọn <i>Firefox</i> ở mục 1 bên dưới → bấm <b>Kiểm tra &amp; Kết nối</b>.<br>"
                "• <b>Cách 2 (Dùng Chrome / Edge / Cốc Cốc — không bị lỗi khóa):</b><br>"
                f"&nbsp;&nbsp;1. Cài đúng tiện ích mã nguồn mở <b>“{ext_name}”</b> tại "
                f'<a href="{ext_url}" style="color:#77E0BE;text-decoration:underline;">Chrome Web Store</a>.<br>'
                "&nbsp;&nbsp;2. Mở <b>youtube.com</b> (đã đăng nhập) → bấm biểu tượng tiện ích → bấm <b>Export</b> tải tệp <code>cookies.txt</code>.<br>"
                "&nbsp;&nbsp;3. Bấm <b>Chọn file</b> ở mục 1 bên dưới → BoTube tự <b>mã hóa kín (Windows DPAPI)</b> vào Két riêng &amp; <b>tự xóa tệp gốc trong Downloads</b> → bấm <b>Kiểm tra &amp; Kết nối</b>.<br>"
                "<span style='color:#93B8AE;'>Mẹo giữ phiên 6+ tháng: đăng nhập YouTube ở <b>Cửa sổ Ẩn danh</b> → Export → đóng cửa sổ Ẩn danh (không bấm Đăng xuất). Cookie chỉ mã hóa cục bộ theo tài khoản Windows của bạn.</span>",
                "• <b>Method 1 (Fastest):</b> Sign in to YouTube in <b>Firefox</b> → pick <i>Firefox</i> below → click <b>Test &amp; Connect</b>.<br>"
                "• <b>Method 2 (Chrome / Edge / Brave — never locked):</b><br>"
                f"&nbsp;&nbsp;1. Install the open-source extension <b>“{ext_name}”</b> from "
                f'<a href="{ext_url}" style="color:#77E0BE;text-decoration:underline;">Chrome Web Store</a>.<br>'
                "&nbsp;&nbsp;2. Open signed-in <b>youtube.com</b> → click the extension → <b>Export</b> to save <code>cookies.txt</code>.<br>"
                "&nbsp;&nbsp;3. Click <b>Browse</b> below → BoTube automatically <b>encrypts it with Windows DPAPI</b> into its private Vault &amp; <b>shreds the Downloads copy</b> → click <b>Test &amp; Connect</b>.<br>"
                "<span style='color:#93B8AE;'>6+ Month Tip: sign in to YouTube inside an <b>Incognito window</b> → Export → close window (without clicking Sign out). Vault is encrypted locally for your Windows user only.</span>",
            )
        )
        self.lbl_g_body.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_g_body.setWordWrap(True)
        self.lbl_g_body.setOpenExternalLinks(True)
        self.lbl_g_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_g_body.setStyleSheet("color: #CDD3DF; font-size: 12px; line-height: 1.48; padding: 2px 0;")
        self.lbl_g_body.hide()
        gl.addWidget(self.lbl_g_body)

        g_btns = QHBoxLayout()
        g_btns.setSpacing(8)
        copy_name_lbl = tr_pair("Copy tên tiện ích", "Copy Extension Name")
        self.btn_copy_ext_name = QPushButton(copy_name_lbl)
        self.btn_copy_ext_name.setFixedHeight(32)
        self.btn_copy_ext_name.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_copy_ext_name, "clipboard", copy_name_lbl, color=TEXT, size=14, icon_only=False)
        self.btn_copy_ext_name.clicked.connect(lambda: self._copy_guide_text(ext_name, self.btn_copy_ext_name, copy_name_lbl))

        copy_link_lbl = tr_pair("Copy link cài", "Copy Store Link")
        self.btn_copy_ext_link = QPushButton(copy_link_lbl)
        self.btn_copy_ext_link.setFixedHeight(32)
        self.btn_copy_ext_link.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_copy_ext_link, "link-2", copy_link_lbl, color=TEXT, size=14, icon_only=False)
        self.btn_copy_ext_link.clicked.connect(lambda: self._copy_guide_text(ext_url, self.btn_copy_ext_link, copy_link_lbl))

        open_store_lbl = tr_pair("Mở Chrome Web Store", "Open Chrome Web Store")
        self.btn_open_ext_store = QPushButton(open_store_lbl)
        self.btn_open_ext_store.setFixedHeight(32)
        self.btn_open_ext_store.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_open_ext_store, "external-link", open_store_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_open_ext_store.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ext_url)))

        g_btns.addWidget(self.btn_copy_ext_name)
        g_btns.addWidget(self.btn_copy_ext_link)
        g_btns.addWidget(self.btn_open_ext_store)
        g_btns.addStretch(1)
        gl.addLayout(g_btns)
        root.addWidget(guide_card)

        # CARD 1: 1-Click Browser / Cookie Account Connect + Instant Liked / Watch Later
        card_acc = QFrame()
        card_acc.setObjectName("ytAccCard")
        al = QVBoxLayout(card_acc)
        al.setContentsMargins(16, 14, 16, 14)
        al.setSpacing(10)

        lbl_acc = QLabel(tr_pair("1. Kết nối phiên YouTube sẵn có (1-Click)", "1. Connect Existing YouTube Session (1-Click)"))
        lbl_acc.setStyleSheet("font-size: 13px; font-weight: 700; color: #8DE7CA;")
        al.addWidget(lbl_acc)

        br_row = QHBoxLayout()
        br_row.setSpacing(8)
        self.combo_browser = _CleanComboBox()
        self.combo_browser.setFixedHeight(36)
        self.combo_browser.setMinimumWidth(0)
        self.combo_browser.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo_browser.setProperty("_i18n_safe_combo", True)
        for val, vi_l, en_l in (
            ("", "Không dùng (Chỉ dùng Hồ sơ cục bộ BoTube)", "None (Local BoTube Profile only)"),
            ("firefox", "Firefox (Khuyên dùng — không bị khóa)", "Firefox (Recommended — never locked)"),
            ("edge", "Microsoft Edge", "Microsoft Edge"),
            ("chrome", "Google Chrome", "Google Chrome"),
            ("brave", "Brave", "Brave"),
        ):
            self.combo_browser.addItem(tr_pair(vi_l, en_l), val)
        cur_br = str(profile.get_pref("cookies_browser", "") or "")
        idx_br = self.combo_browser.findData(cur_br)
        if idx_br >= 0:
            self.combo_browser.setCurrentIndex(idx_br)

        self.btn_verify = QPushButton(tr_pair("Kiểm tra && Kết nối", "Test && Connect"))
        self.btn_verify.setObjectName("ytDlgPrimary")
        self.btn_verify.setFixedHeight(36)
        self.btn_verify.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_verify.clicked.connect(self._on_verify_connection)
        br_row.addWidget(self.combo_browser, 1)
        br_row.addWidget(self.btn_verify)
        al.addLayout(br_row)

        cf_row = QHBoxLayout()
        cf_row.setSpacing(8)
        raw_cf = str(profile.get_pref("cookies_file", "") or "").strip()
        self.txt_cookie_file = QLineEdit()
        self.txt_cookie_file.setFixedHeight(36)
        self.txt_cookie_file.setPlaceholderText(
            tr_pair("Chọn tệp cookies.txt để mã hóa vào Két BoTube (DPAPI)...", "Select cookies.txt to encrypt into BoTube Vault (DPAPI)...")
        )
        btn_cf = QPushButton(tr_pair("Chọn file", "Browse"))
        btn_cf.setFixedHeight(36)
        btn_cf.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cf.clicked.connect(self._browse_cookie_file)
        btn_cf_clr = QPushButton(tr_pair("Xóa", "Clear"))
        btn_cf_clr.setFixedHeight(36)
        btn_cf_clr.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cf_clr.clicked.connect(self._clear_cookie_file)
        cf_row.addWidget(self.txt_cookie_file, 1)
        cf_row.addWidget(btn_cf)
        cf_row.addWidget(btn_cf_clr)
        al.addLayout(cf_row)

        # 1-Click Long-Lived Incognito Sign-In + Auto-Import from Downloads (zero manual folder hunting!)
        easy_row = QHBoxLayout()
        easy_row.setSpacing(8)
        incog_lbl = tr_pair("Mở YouTube Ẩn danh (Giữ phiên lâu dài)", "Open Incognito Sign-In (Long-Lived)")
        self.btn_open_incognito = QPushButton(incog_lbl)
        self.btn_open_incognito.setFixedHeight(34)
        self.btn_open_incognito.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_open_incognito, "external-link", incog_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_open_incognito.clicked.connect(self._on_open_incognito_signin)

        auto_dl_lbl = tr_pair("Tự nạp cookies.txt từ Downloads", "Auto-Import from Downloads")
        self.btn_auto_import_dl = QPushButton(auto_dl_lbl)
        self.btn_auto_import_dl.setFixedHeight(34)
        self.btn_auto_import_dl.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_auto_import_dl, "shield-check", auto_dl_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_auto_import_dl.clicked.connect(self._on_auto_import_downloads_cookie)

        easy_row.addWidget(self.btn_open_incognito, 1)
        easy_row.addWidget(self.btn_auto_import_dl, 1)
        al.addLayout(easy_row)

        self.chk_auto_wipe_source = _CleanCheckBox(
            tr_pair(
                "Tự động xóa an toàn tệp cookies.txt gốc (Downloads) ngay sau khi mã hóa vào Két BoTube",
                "Automatically shred original cookies.txt (Downloads) right after encrypting into Vault",
            )
        )
        self.chk_auto_wipe_source.setChecked(bool(profile.get_pref("cookie_auto_wipe_source", True)))
        al.addWidget(self.chk_auto_wipe_source)

        self.btn_migrate_vault = QPushButton(
            tr_pair(
                "Mã hóa tệp cookies.txt này vào Két kín (Windows DPAPI) && xóa bản gốc",
                "Encrypt This cookies.txt into Private Vault (Windows DPAPI) && Wipe Original",
            )
        )
        self.btn_migrate_vault.setObjectName("ytVaultMigrateBtn")
        self.btn_migrate_vault.setFixedHeight(36)
        self.btn_migrate_vault.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_migrate_vault, "shield-check", "DPAPI Vault", color=ACCENT, size=15, icon_only=False)
        self.btn_migrate_vault.clicked.connect(self._on_migrate_existing_cookie_file)
        al.addWidget(self.btn_migrate_vault)

        if raw_cf == COOKIE_VAULT_SENTINEL and has_cookie_vault():
            self._apply_vault_ui_state(active=True)
        else:
            initial_txt = "" if raw_cf == COOKIE_VAULT_SENTINEL else raw_cf
            self._apply_vault_ui_state(active=False, plain_path=initial_txt)
        self.txt_cookie_file.textChanged.connect(self._refresh_migrate_button_visibility)

        self.lbl_verify_status = QLabel("")
        self.lbl_verify_status.setWordWrap(True)
        self.lbl_verify_status.setStyleSheet("color: #9DA3B2; font-size: 12px; padding: 4px 0;")
        self.lbl_verify_status.hide()
        al.addWidget(self.lbl_verify_status)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        btn_liked = QPushButton(tr_pair("Mở Video đã thích trên YouTube", "Open YouTube Liked Videos"))
        btn_liked.setFixedHeight(36)
        btn_liked.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_liked, "heart", "Liked Videos", color="#FF6B8B", size=15, icon_only=False)
        btn_liked.clicked.connect(lambda: self._open_special_playlist(":ytfav", tr_pair("Video đã thích (YouTube)", "Liked Videos (YouTube)")))
        btn_wl = QPushButton(tr_pair("Mở Xem sau (Watch Later)", "Open Watch Later"))
        btn_wl.setFixedHeight(36)
        btn_wl.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_wl, "clock", "Watch Later", color=TEXT, size=15, icon_only=False)
        btn_wl.clicked.connect(lambda: self._open_special_playlist(":ytwatchlater", tr_pair("Xem sau (YouTube)", "Watch Later (YouTube)")))
        quick_row.addWidget(btn_liked, 1)
        quick_row.addWidget(btn_wl, 1)
        al.addLayout(quick_row)
        root.addWidget(card_acc)

        # CARD 2: Instant Playlist URL Import (Works even WITHOUT cookies for Public/Unlisted!)
        card_pl = QFrame()
        card_pl.setObjectName("ytAccCard")
        pl_lay = QVBoxLayout(card_pl)
        pl_lay.setContentsMargins(16, 14, 16, 14)
        pl_lay.setSpacing(8)
        lbl_pl = QLabel(tr_pair("2. Nghe ngay bất kỳ Playlist YouTube / YouTube Music nào", "2. Play Any YouTube / YouTube Music Playlist"))
        lbl_pl.setStyleSheet("font-size: 13px; font-weight: 700; color: #EDF3FA;")
        pl_lay.addWidget(lbl_pl)

        pl_row = QHBoxLayout()
        pl_row.setSpacing(8)
        self.txt_pl_url = QLineEdit()
        self.txt_pl_url.setFixedHeight(36)
        self.txt_pl_url.setPlaceholderText("https://www.youtube.com/playlist?list=...")
        btn_imp_pl = QPushButton(tr_pair("Mở Playlist", "Open Playlist"))
        btn_imp_pl.setObjectName("ytDlgPrimary")
        btn_imp_pl.setFixedHeight(36)
        btn_imp_pl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_imp_pl.clicked.connect(self._on_import_playlist)
        pl_row.addWidget(self.txt_pl_url, 1)
        pl_row.addWidget(btn_imp_pl)
        pl_lay.addLayout(pl_row)
        root.addWidget(card_pl)

        # CARD 3: Local BoTube Profile, YouTube AI Whisper & Translation Toggles + Takeout CSV
        card_loc = QFrame()
        card_loc.setObjectName("ytAccCard")
        loc_outer = QVBoxLayout(card_loc)
        loc_outer.setContentsMargins(16, 14, 16, 14)
        loc_outer.setSpacing(10)

        lbl_ai_hdr = QLabel(tr_pair("3. Phụ đề AI Whisper & Hồ sơ YouTube BoTube", "3. YouTube Whisper AI Subtitles & Local Profile"))
        lbl_ai_hdr.setStyleSheet("font-size: 13px; font-weight: 700; color: #EDF3FA;")
        loc_outer.addWidget(lbl_ai_hdr)

        ai_ok_sys, _ai_reason = is_bo_ai_subtitle_available(None)
        self.chk_allow_ai_sub = _CleanCheckBox(
            tr_pair(
                "Bật AI Whisper tạo phụ đề trên tab YouTube (bỏ chọn để tắt AI Whisper)",
                "Enable Whisper AI subtitles on YouTube (uncheck to disable Whisper AI)",
            )
        )
        self.chk_allow_ai_translate = _CleanCheckBox(
            tr_pair(
                "Tự động dịch AI (Song ngữ / Việt) — bỏ chọn để chỉ chạy Whisper lời gốc",
                "Enable AI Translation (Bilingual) — uncheck for original Whisper lyrics only",
            )
        )
        if ai_ok_sys:
            allow_sub = bool(profile.get_pref("allow_ai_sub", True))
            self.chk_allow_ai_sub.setChecked(allow_sub)
            self.chk_allow_ai_translate.setChecked(bool(profile.get_pref("allow_ai_translate", True)))
            self.chk_allow_ai_translate.setEnabled(allow_sub)
            self.chk_allow_ai_sub.toggled.connect(self.chk_allow_ai_translate.setEnabled)
        else:
            self.chk_allow_ai_sub.setChecked(False)
            self.chk_allow_ai_sub.setEnabled(False)
            self.chk_allow_ai_translate.setChecked(False)
            self.chk_allow_ai_translate.setEnabled(False)
            tip = tr_pair(
                "Máy chưa cài gói tài nguyên AI (Whisper) hoặc đã tắt trong Cài đặt BoTube.",
                "Whisper AI resources are not installed or AI is disabled in BoTube Settings.",
            )
            self.chk_allow_ai_sub.setToolTip(tip)
            self.chk_allow_ai_translate.setToolTip(tip)
        loc_outer.addWidget(self.chk_allow_ai_sub)
        loc_outer.addWidget(self.chk_allow_ai_translate)

        self.chk_ultra_lite = _CleanCheckBox(
            tr_pair(
                "Chế độ Siêu nhẹ (Máy yếu / Đời cũ) — bỏ DSP, H.264 720p, tắt hiệu ứng, tối ưu RAM/CPU",
                "Ultra-Lite Mode (Older / Low-End PCs) — bypass DSP, H.264 720p, no animations, min RAM/CPU",
            )
        )
        self.chk_ultra_lite.setChecked(bool(profile.get_pref("ultra_lite_mode", False)))
        loc_outer.addWidget(self.chk_ultra_lite)

        self.chk_audio_passthrough = _CleanCheckBox(
            tr_pair(
                "Âm thanh YouTube truyền thẳng — không qua bộ lọc DSP/WASAPI (siêu nhẹ cho máy yếu)",
                "Direct YouTube Audio — bypass app DSP/WASAPI filter (ultra-light for weak PCs)",
            )
        )
        self.chk_audio_passthrough.setChecked(bool(profile.get_pref("audio_passthrough", False)))
        loc_outer.addWidget(self.chk_audio_passthrough)

        ll = QHBoxLayout()
        ll.setSpacing(10)
        subs_n = len(profile.list_subscriptions())
        likes_n = len(profile.list_liked())
        wl_n = len(profile.list_watch_later())
        pls_n = len(profile.list_playlists())
        lbl_loc = QLabel(
            tr_pair(
                f"Hồ sơ cục bộ: {subs_n} kênh · {pls_n} playlist · {wl_n} xem sau · {likes_n} đã thích",
                f"Local profile: {subs_n} channels · {pls_n} playlists · {wl_n} watch later · {likes_n} liked",
            )
        )
        lbl_loc.setStyleSheet("color: #BAC8D8; font-size: 12px; font-weight: 600;")
        btn_csv = QPushButton(tr_pair("Nhập kênh từ .CSV", "Import Channels .CSV"))
        btn_csv.setFixedHeight(34)
        btn_csv.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_csv.clicked.connect(self._on_import_csv)
        ll.addWidget(lbl_loc, 1)
        ll.addWidget(btn_csv)
        loc_outer.addLayout(ll)
        root.addWidget(card_loc)
        root.addStretch(1)

        scroll.setWidget(body)
        outer_root.addWidget(scroll, 1)

        # Pinned Footer Save / Close
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_close = QPushButton(tr_pair("Đóng", "Close"))
        btn_close.setFixedHeight(36)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.reject)
        btn_save = QPushButton(tr_pair("Lưu cấu hình", "Save Settings"))
        btn_save.setObjectName("ytDlgPrimary")
        btn_save.setFixedHeight(36)
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self._on_save)
        foot.addWidget(btn_close)
        foot.addWidget(btn_save)
        outer_root.addLayout(foot)
        install_wheel_guard(self)

    def _toggle_guide_details(self) -> None:
        self._guide_expanded = not bool(getattr(self, "_guide_expanded", False))
        self.lbl_g_body.setVisible(self._guide_expanded)
        self.btn_toggle_guide.setText(
            tr_pair("Thu gọn ▴", "Hide ▴") if self._guide_expanded else tr_pair("Chi tiết ▾", "Details ▾")
        )

    def _copy_guide_text(self, value: str, btn: QPushButton, orig_label: str) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(str(value))
        btn.setText(tr_pair("✓ Đã copy!", "✓ Copied!"))
        QTimer.singleShot(1600, lambda b=btn, lbl=orig_label: b.setText(lbl))

    def _apply_vault_ui_state(self, *, active: bool, plain_path: str = "") -> None:
        self._vault_active = bool(active)
        if getattr(self, "_vault_icon_action", None) is not None:
            self.txt_cookie_file.removeAction(self._vault_icon_action)
            self._vault_icon_action = None
        self.txt_cookie_file.blockSignals(True)
        if self._vault_active:
            self.txt_cookie_file.setReadOnly(True)
            self.txt_cookie_file.setProperty("vaultActive", "true")
            self._vault_icon_action = self.txt_cookie_file.addAction(
                icon("shield-check", ACCENT), QLineEdit.ActionPosition.LeadingPosition
            )
            self.txt_cookie_file.setText(
                tr_pair(
                    "Két mã hóa BoTube (Windows DPAPI · An toàn)",
                    "BoTube Encrypted Vault (Windows DPAPI · Safe)",
                )
            )
            self.txt_cookie_file.setCursorPosition(0)
        else:
            self.txt_cookie_file.setReadOnly(False)
            self.txt_cookie_file.setProperty("vaultActive", "false")
            self.txt_cookie_file.setText(plain_path)
        self.txt_cookie_file.blockSignals(False)
        self.txt_cookie_file.style().unpolish(self.txt_cookie_file)
        self.txt_cookie_file.style().polish(self.txt_cookie_file)
        self._refresh_migrate_button_visibility()

    def _refresh_migrate_button_visibility(self) -> None:
        if self._vault_active:
            self.btn_migrate_vault.hide()
            return
        cur = self.txt_cookie_file.text().strip()
        show = bool(cur and cur != COOKIE_VAULT_SENTINEL and Path(cur).is_file())
        self.btn_migrate_vault.setVisible(show)

    def _import_cookie_file_into_vault(self, source_path: str | Path) -> bool:
        wipe_src = bool(self.chk_auto_wipe_source.isChecked())
        ok, msg = import_cookies_into_vault(source_path, wipe_source=wipe_src)
        if ok:
            self._apply_vault_ui_state(active=True)
            if hasattr(self, "combo_browser"):
                self.combo_browser.setCurrentIndex(0)
            self.profile.set_pref("cookies_browser", "")
            self.profile.set_pref("cookie_auto_wipe_source", wipe_src)
            self.profile.set_pref("cookies_file", COOKIE_VAULT_SENTINEL)
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px; font-weight: 600;")
            self.lbl_verify_status.setText(msg)
            self.lbl_verify_status.show()
            return True
        self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
        self.lbl_verify_status.setText(f"⚠️ {msg}")
        self.lbl_verify_status.show()
        return False

    def _start_downloads_cookie_watcher(self) -> None:
        self._dl_watch_since = time.time()
        self._dl_watch_deadline = self._dl_watch_since + 300.0
        tmr = getattr(self, "_dl_watch_timer", None)
        if tmr is None:
            tmr = QTimer(self)
            tmr.setInterval(1500)
            tmr.timeout.connect(self._poll_downloads_for_fresh_cookie)
            self._dl_watch_timer = tmr
        tmr.start()

    def _poll_downloads_for_fresh_cookie(self, downloads_dir: Path | str | None = None) -> bool:
        tmr = getattr(self, "_dl_watch_timer", None)
        since = float(getattr(self, "_dl_watch_since", 0.0) or 0.0)
        deadline = float(getattr(self, "_dl_watch_deadline", 0.0) or 0.0)
        if deadline > 0.0 and time.time() > deadline:
            if tmr is not None:
                tmr.stop()
            return False
        found = find_latest_downloads_cookie_file(downloads_dir)
        if found is None:
            return False
        try:
            if found.stat().st_mtime < (since - 2.0):
                return False
        except OSError:
            return False
        if tmr is not None:
            tmr.stop()
        if self._import_cookie_file_into_vault(found):
            self._on_verify_connection()
            return True
        return False

    def _on_open_incognito_signin(self) -> None:
        self._start_downloads_cookie_watcher()
        ok, br_name = launch_youtube_incognito_signin()
        if ok:
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    f"Đã mở cửa sổ Ẩn danh ({br_name}) và đang tự canh thư mục Downloads: bạn chỉ cần Đăng nhập → bấm Export cookies.txt → đóng cửa sổ Ẩn danh (BoTube sẽ tự nhận, mã hóa DPAPI & xóa file gốc!).",
                    f"Opened Incognito ({br_name}) and watching Downloads: just Sign in → click Export cookies.txt → close Incognito (BoTube will auto-import, encrypt via DPAPI & shred the file!).",
                )
            )
            self.lbl_verify_status.show()
        else:
            QDesktopServices.openUrl(QUrl("https://www.youtube.com/"))

    def _on_auto_import_downloads_cookie(self) -> None:
        found = find_latest_downloads_cookie_file()
        if found is None:
            self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    "Chưa tìm thấy tệp cookies.txt hợp lệ trong thư mục Downloads. Hãy xuất từ tiện ích trước hoặc bấm “Chọn file”.",
                    "No valid cookies.txt found in your Downloads folder. Export it from the extension first or click “Browse”.",
                )
            )
            self.lbl_verify_status.show()
            return
        if self._import_cookie_file_into_vault(found):
            self._on_verify_connection()

    def _on_migrate_existing_cookie_file(self) -> None:
        cur = self.txt_cookie_file.text().strip()
        if cur and not self._vault_active:
            self._import_cookie_file_into_vault(cur)

    def _clear_cookie_file(self) -> None:
        had_vault = self._vault_active or has_cookie_vault()
        delete_cookie_vault()
        self._apply_vault_ui_state(active=False, plain_path="")
        self.profile.set_pref("cookies_file", "")
        if hasattr(self.profile, "clear_account_snapshots"):
            self.profile.clear_account_snapshots()
        if had_vault:
            self.lbl_verify_status.setStyleSheet("color: #9AAABC; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    "🗑️ Đã ghi đè xóa sạch Két Cookie mã hóa của BoTube.",
                    "🗑️ Securely wiped and deleted BoTube's encrypted Cookie Vault.",
                )
            )
            self.lbl_verify_status.show()

    def _save_cookie_prefs(self) -> tuple[str, str]:
        br = str(self.combo_browser.currentData() or "")
        if self._vault_active and has_cookie_vault():
            cf = COOKIE_VAULT_SENTINEL
        else:
            raw_txt = self.txt_cookie_file.text().strip()
            cf = "" if self._vault_active else raw_txt
        self.profile.set_pref("cookies_browser", br)
        self.profile.set_pref("cookies_file", cf)
        if hasattr(self, "chk_auto_wipe_source"):
            self.profile.set_pref("cookie_auto_wipe_source", bool(self.chk_auto_wipe_source.isChecked()))
        if hasattr(self, "chk_allow_ai_sub") and self.chk_allow_ai_sub.isEnabled():
            self.profile.set_pref("allow_ai_sub", bool(self.chk_allow_ai_sub.isChecked()))
            self.profile.set_pref("allow_ai_translate", bool(self.chk_allow_ai_translate.isChecked()))
        if hasattr(self, "chk_ultra_lite"):
            self.profile.set_pref("ultra_lite_mode", bool(self.chk_ultra_lite.isChecked()))
        if hasattr(self, "chk_audio_passthrough"):
            self.profile.set_pref("audio_passthrough", bool(self.chk_audio_passthrough.isChecked()))
        return br, cf

    def _on_verify_connection(self) -> None:
        br, cf = self._save_cookie_prefs()
        self.btn_verify.setEnabled(False)
        self.lbl_verify_status.setStyleSheet("color: #8DE7CA; font-size: 12px;")
        self.lbl_verify_status.setText(tr_pair("Đang kiểm tra kết nối phiên YouTube…", "Checking YouTube session…"))
        self.lbl_verify_status.show()

        if self._verify_worker is not None:
            self._verify_worker.cancel()
        w = _TaskWorker(
            1,
            lambda procs: self.client.verify_cookie_connection(
                cookies_browser=br, cookies_file=cf, processes=procs
            ),
            pass_processes=True,
            parent=self,
        )
        w.finished_ok.connect(self._on_verify_done)
        w.failed.connect(lambda _g, m: self._on_verify_done(1, (False, m, 0)))
        w.finished.connect(w.deleteLater)
        self._verify_worker = w
        w.start()

    def _on_verify_done(self, _gen: int, payload: tuple[bool, str, int]) -> None:
        self._verify_worker = None
        self.btn_verify.setEnabled(True)
        ok, msg, count = payload
        if ok:
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px; font-weight: 600;")
            self.lbl_verify_status.setText(
                tr_pair(
                    f"✅ Đã kết nối tài khoản YouTube thành công ({msg})! Bấm nút bên dưới để mở Video đã thích hoặc dán link Playlist Riêng tư.",
                    f"✅ Connected to YouTube account ({msg})! Open Liked Videos below or paste any private playlist URL.",
                )
            )
        else:
            self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
            self.lbl_verify_status.setText(f"⚠️ {msg}")
        self.lbl_verify_status.show()

    def _open_special_playlist(self, target: str, title_hint: str) -> None:
        self._save_cookie_prefs()
        self.playlist_import_requested.emit(target, title_hint)
        self.accept()

    def _on_import_playlist(self) -> None:
        url = self.txt_pl_url.text().strip()
        if not url:
            return
        self._save_cookie_prefs()
        self.playlist_import_requested.emit(url, "")
        self.accept()

    def _on_import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr_pair("Chọn tệp subscriptions.csv", "Select subscriptions.csv"),
            "",
            "CSV Files (*.csv);;All Files (*)",
        )
        if not path:
            return
        added = self.profile.import_subscriptions_csv(path)
        QMessageBox.information(
            self,
            "YouTube Online",
            tr_pair(f"Đã nhập thành công {added} kênh đăng ký mới!", f"Successfully imported {added} new channel subscriptions!"),
        )

    def _browse_cookie_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr_pair("Chọn tệp cookies.txt để mã hóa vào Két BoTube", "Select cookies.txt to encrypt into BoTube Vault"),
            "",
            "Text Files (*.txt);;All Files (*)",
        )
        if path:
            self._import_cookie_file_into_vault(path)

    def _on_save(self) -> None:
        self._save_cookie_prefs()
        self.accept()

    def closeEvent(self, event) -> None:
        tmr = getattr(self, "_dl_watch_timer", None)
        if tmr is not None and tmr.isActive():
            tmr.stop()
        if self._verify_worker is not None:
            self._verify_worker.cancel()
            self._verify_worker.wait(500)
        super().closeEvent(event)


# =====================================================================
# ISOLATED FLOATING ALWAYS-ON-TOP YOUTUBE MINI-PLAYER (PIP WINDOW)
# =====================================================================

class _YouTubeMiniPlayerWindow(QWidget):
    """Floating Picture-in-Picture mini-player for YouTube Online (zero edits to offline MiniPlayer)."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    restore_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("ytPipMiniWindow")
        self.setMinimumSize(320, 214)
        self.resize(432, 286)
        self.setStyleSheet(
            "QWidget#ytPipMiniWindow { background: #0C1118; border: 1px solid #30455D; border-radius: 12px; "
            "font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; }"
            "QLabel#ytPipTitle { color: #EDF3FA; font-size: 12px; font-weight: 700; background: transparent; border: none; }"
            "QPushButton#ytPipBtn { background: transparent; border: none; border-radius: 8px; padding: 4px; color: #DCE6F2; }"
            "QPushButton#ytPipBtn:hover { background: #1E2C3E; }"
            "QPushButton#ytPipPlay { background: #77E0BE; border: none; border-radius: 15px; padding: 0; }"
            "QPushButton#ytPipPlay:hover { background: #98EED3; }"
        )
        self._drag_offset: QPoint | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Draggable slim top bar
        hdr = QHBoxLayout()
        hdr.setContentsMargins(6, 0, 2, 0)
        hdr.setSpacing(6)
        self.lbl_title = QLabel("YouTube Hi-Fi")
        self.lbl_title.setObjectName("ytPipTitle")
        self.btn_restore = QPushButton()
        self.btn_restore.setObjectName("ytPipBtn")
        self.btn_restore.setFixedSize(26, 26)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_restore, "maximize", tr_pair("Quay lại cửa sổ lớn", "Restore full player"), color=ACCENT, size=14)
        self.btn_restore.clicked.connect(self.restore_requested.emit)
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("ytPipBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_close, "x", tr_pair("Đóng Mini-Player", "Close Mini-Player"), color=TEXT, size=14)
        self.btn_close.clicked.connect(self.restore_requested.emit)
        hdr.addWidget(self.lbl_title, 1)
        hdr.addWidget(self.btn_restore)
        hdr.addWidget(self.btn_close)
        root.addLayout(hdr)

        # Stage host (reparents live stage_frame with 1080p/4K video + floating subtitles!)
        self.stage_host = QWidget()
        self.stage_lay = QVBoxLayout(self.stage_host)
        self.stage_lay.setContentsMargins(0, 0, 0, 0)
        self.stage_lay.setSpacing(0)
        root.addWidget(self.stage_host, 1)

        # Compact bottom transport + resize grip
        foot = QHBoxLayout()
        foot.setContentsMargins(6, 0, 2, 0)
        foot.setSpacing(8)
        foot.addStretch(1)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("ytPipBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_prev, "skip-back", "Previous", color=TEXT, size=15)
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("ytPipPlay")
        self.btn_play.setFixedSize(30, 30)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_play, "pause", "Play / Pause", color=INK, size=15)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("ytPipBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_next, "skip-forward", "Next", color=TEXT, size=15)
        self.btn_next.clicked.connect(self.next_requested.emit)

        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_play)
        foot.addWidget(self.btn_next)
        foot.addStretch(1)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        root.addLayout(foot)

    def set_playing(self, playing: bool) -> None:
        button_icon(self.btn_play, "pause" if playing else "play", "Play / Pause", color=INK, size=15)

    def set_title(self, title: str) -> None:
        clean = " ".join(str(title or "YouTube Hi-Fi").split())
        self.lbl_title.setText(clean[:44] + ("…" if len(clean) > 44 else ""))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.restore_requested.emit()


class _YouTubePillWindow(QWidget):
    """BoTube's signature Dynamic Island Pill (Viên thuốc) adapted exclusively for YouTube Online."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    pip_switch_requested = Signal()
    restore_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setObjectName("ytPillWindow")
        self.setFixedSize(472, 68)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.container = QWidget(self)
        self.container.setObjectName("ytPillContainer")
        self.container.setGeometry(10, 4, 452, 60)
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.setStyleSheet(
            "QWidget#ytPillWindow { background: transparent; }"
            "QWidget#ytPillContainer { background: #101722; border: 1px solid #3D546D; border-radius: 30px; "
            "font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; }"
            "QLabel#ytPillTitle { color: #F2F6FC; font-size: 12px; font-weight: 700; background: transparent; border: none; }"
            "QLabel#ytPillSub { color: #8DE7CA; font-size: 10px; font-weight: 600; background: transparent; border: none; }"
            "QPushButton#ytPillBtn { background: transparent; border: none; border-radius: 14px; color: #DCE6F2; }"
            "QPushButton#ytPillBtn:hover { background: #223044; }"
            "QPushButton#ytPillPlay { background: #77E0BE; border: none; border-radius: 15px; }"
            "QPushButton#ytPillPlay:hover { background: #98EED3; }"
        )

        lay = QHBoxLayout(self.container)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(8)

        self.lbl_art = QLabel()
        self.lbl_art.setFixedSize(42, 42)
        self.lbl_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_art.setStyleSheet("background: #1B2738; border-radius: 21px; border: 1px solid #2D4058;")
        lay.addWidget(self.lbl_art)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        info.addStretch(1)
        self.lbl_title = QLabel("YouTube Hi-Fi")
        self.lbl_title.setObjectName("ytPillTitle")
        self.lbl_title.setFixedWidth(210)
        self.lbl_sub = QLabel("WASAPI · Ready")
        self.lbl_sub.setObjectName("ytPillSub")
        self.lbl_sub.setFixedWidth(210)
        info.addWidget(self.lbl_title)
        info.addWidget(self.lbl_sub)
        info.addStretch(1)
        lay.addLayout(info)
        lay.addStretch(1)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("ytPillBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_prev, "skip-back", "Previous", color=TEXT, size=15)
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("ytPillPlay")
        self.btn_play.setFixedSize(30, 30)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_play, "pause", "Play / Pause", color=INK, size=15)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("ytPillBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_next, "skip-forward", "Next", color=TEXT, size=15)
        self.btn_next.clicked.connect(self.next_requested.emit)

        self.btn_to_pip = QPushButton()
        self.btn_to_pip.setObjectName("ytPillBtn")
        self.btn_to_pip.setFixedSize(28, 28)
        self.btn_to_pip.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_to_pip, "picture-in-picture-2", tr_pair("Mở khung Video PiP", "Open Video PiP"), color=ACCENT, size=14)
        self.btn_to_pip.clicked.connect(self.pip_switch_requested.emit)

        self.btn_restore = QPushButton()
        self.btn_restore.setObjectName("ytPillBtn")
        self.btn_restore.setFixedSize(28, 28)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_restore, "maximize", tr_pair("Mở lại cửa sổ YouTube", "Restore YouTube Window"), color=TEXT, size=14)
        self.btn_restore.clicked.connect(self.restore_requested.emit)

        for b in (self.btn_prev, self.btn_play, self.btn_next, self.btn_to_pip, self.btn_restore):
            lay.addWidget(b)

        self._drag_start: QPoint | None = None
        self._win_start: QPoint | None = None
        self._dragging = False

    def update_meta(self, title: str, subtitle: str, playing: bool) -> None:
        t = " ".join(str(title or "YouTube Hi-Fi").split())
        s = " ".join(str(subtitle or "YouTube Hi-Fi").split())
        self.lbl_title.setText(t[:30] + ("…" if len(t) > 30 else ""))
        self.lbl_sub.setText(s[:36] + ("…" if len(s) > 36 else ""))
        button_icon(self.btn_play, "pause" if playing else "play", "Play / Pause", color=INK, size=15)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.globalPosition().toPoint()
            self._win_start = self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_start
            if not self._dragging and (delta.x() ** 2 + delta.y() ** 2) >= 25:
                self._dragging = True
            if self._dragging and self._win_start is not None:
                self.move(self._win_start + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_start = None
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.restore_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.restore_requested.emit()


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
        self._is_pip_mode = False
        self._pip_window: _YouTubeMiniPlayerWindow | None = None
        self._is_pill_mode = False
        self._pill_window: _YouTubePillWindow | None = None
        self._bench_temp_dir: str | None = None
        self._pending_seek_target: int | None = None
        self._stream_recovery_vid = ""
        self._stream_recovery_resume_ms = 0
        self._stream_recovery_mono = 0.0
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

        # Worker tracking with generation counters
        self._workers: dict[str, _TaskWorker] = {}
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

        # Incremental smooth home-grid card inserter (prevents 40-card GUI freeze on weak CPUs!)
        self._grid_batch_timer = QTimer(self)
        self._grid_batch_timer.setSingleShot(True)
        self._grid_batch_timer.setInterval(12)
        self._grid_batch_timer.timeout.connect(self._drain_home_grid_batch)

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
        button_icon(self.btn_back_botube, "layout-grid", "BoTube", color=ACCENT, size=16, icon_only=False)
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
            button_icon(btn, self._nav_icon_map[key], key, color=MUTED, size=17, icon_only=False)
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
            button_icon(btn, self._nav_icon_map[key], key, color=MUTED, size=17, icon_only=False)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_subnav_clicked(k))
            self.nav_buttons[key] = btn
            rail_lay.addWidget(btn)

        rail_lay.addSpacing(6)
        btn_watch = QPushButton()
        btn_watch.setObjectName("ytNavTabWatch")
        btn_watch.setCheckable(True)
        btn_watch.setFixedHeight(38)
        btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_watch, "play", "Now Watching", color=ACCENT, size=16, icon_only=False)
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
            QTimer.singleShot(0, self._sync_stage_frame_geometry)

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

        # Responsive Fluid 16:9 Borderless Grid Scroll Area
        self.home_scroll = QScrollArea()
        self.home_scroll.setWidgetResizable(True)
        self.home_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.home_grid_host = QWidget()
        self.home_grid_host.setObjectName("ytScrollHost")
        self.home_grid = QGridLayout(self.home_grid_host)
        self.home_grid.setContentsMargins(0, 4, 4, 20)
        self.home_grid.setHorizontalSpacing(18)
        self.home_grid.setVerticalSpacing(22)
        self.home_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.home_scroll.setWidget(self.home_grid_host)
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
        self.btn_next.clicked.connect(self.play_next)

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
        button_icon(self.btn_q_shuffle, "shuffle", "Shuffle", color=MUTED, size=15)
        self.btn_q_shuffle.toggled.connect(self._on_shuffle_toggled)

        self.btn_q_repeat = QPushButton()
        self.btn_q_repeat.setObjectName("ytIconBtn")
        self.btn_q_repeat.setCheckable(True)
        self.btn_q_repeat.setFixedSize(32, 32)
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
        self.btn_chan_videos.clicked.connect(lambda: self._switch_channel_tab("videos"))
        self.btn_chan_playlists = QPushButton()
        self.btn_chan_playlists.setObjectName("ytChipBtn")
        self.btn_chan_playlists.setCheckable(True)
        self.btn_chan_playlists.setFixedHeight(30)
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
        button_icon(self.btn_mini_prev, "skip-back", "Previous", color=TEXT, size=16)
        self.btn_mini_prev.clicked.connect(self.play_previous)

        self.btn_mini_play = QPushButton()
        self.btn_mini_play.setObjectName("ytPlayCircle")
        self.btn_mini_play.setFixedSize(38, 38)
        button_icon(self.btn_mini_play, "play", "Play/Pause", color=INK, size=17)
        self.btn_mini_play.clicked.connect(self.toggle_play_pause)

        self.btn_mini_next = QPushButton()
        self.btn_mini_next.setObjectName("ytIconBtn")
        self.btn_mini_next.setFixedSize(34, 34)
        button_icon(self.btn_mini_next, "skip-forward", "Next", color=TEXT, size=16)
        self.btn_mini_next.clicked.connect(self.play_next)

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
            self.btn_back_botube.setToolTip(tr_pair("Mở thanh bên (YouTube · Tải về · Cài đặt)", "Toggle sidebar (YouTube · Downloads · Settings)", lg))
        else:
            self.btn_back_botube.setText("" if compact else "  BoTube")
            self.btn_back_botube.setToolTip(tr_pair("Quay về Thư viện Offline BoTube", "Return to BoTube Offline Library", lg))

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
        )
        self.btn_account.setText("" if compact else f"  {acc_lbl}")
        self.btn_account.setProperty("connected", "true" if has_ck else "false")
        self.btn_account.style().unpolish(self.btn_account)
        self.btn_account.style().polish(self.btn_account)
        self.btn_account.setToolTip(
            tr_pair(
                "Đã tự động nạp Két Cookie YouTube — Trang chủ, Playlist, Đã thích, Xem sau & Kênh đăng ký tự đọc trực tiếp từ tài khoản YouTube.",
                "YouTube Cookie Vault loaded automatically — Home, Playlists, Liked, Watch Later & Subscriptions sync directly from your YouTube account.",
                lg,
            )
            if has_ck
            else tr_pair(
                "Kết nối Cookie YouTube (mã hóa Windows DPAPI) để đọc Playlist, Đã thích & Xem sau tự động.",
                "Connect YouTube Cookies (Windows DPAPI encrypted) to auto-load Playlists, Liked & Watch Later.",
                lg,
            )
        )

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
            button_icon(b, ico_name, txt, color=ico_color, size=17, icon_only=False)
            b.setText("" if compact else f"  {txt}")
            b.setToolTip(txt)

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
            self._lbl_hifi_pill.setToolTip(
                tr_pair(
                    "Đang bật Chế độ Siêu nhẹ cho máy yếu (bỏ DSP, 720p đơn luồng, tiết kiệm tối đa RAM & CPU)"
                    if lite
                    else (
                        "Đang bật âm thanh truyền thẳng (Nhẹ máy — không qua bộ lọc DSP)"
                        if direct
                        else "Đang bật động cơ âm thanh Hi-Fi 64-bit BoTube (EQ / WASAPI)"
                    ),
                    "Ultra-Lite Mode active for older/low-end PCs (bypass DSP, ≤720p single-stream, minimum RAM & CPU)"
                    if lite
                    else (
                        "Direct Passthrough Audio active (Lite — bypasses app DSP filter)"
                        if direct
                        else "BoTube 64-bit Hi-Fi Audio Engine active (EQ / WASAPI)"
                    ),
                )
            )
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
        if not self._initialized_feed:
            self._initialized_feed = True
            self._show_view(self.VIEW_HOME, record_nav=True)
            QTimer.singleShot(80, self._deferred_initial_feed)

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

        def _handle_ok(g: int, result: Any) -> None:
            if g != self._gens.get(slot_name):
                return
            self._workers.pop(slot_name, None)
            if busy_text and self.lbl_busy.text() == busy_text:
                self.lbl_busy.setText("")
            on_ok(result)

        def _handle_err(g: int, msg: str) -> None:
            if g != self._gens.get(slot_name):
                return
            self._workers.pop(slot_name, None)
            if busy_text and self.lbl_busy.text() == busy_text:
                self.lbl_busy.setText("")
            if on_err is not None:
                on_err(msg)
            else:
                self.status_message.emit(f"YouTube Online: {msg}")

        worker.finished_ok.connect(_handle_ok)
        worker.failed.connect(_handle_err)
        worker.finished.connect(worker.deleteLater)
        self._workers[slot_name] = worker
        worker.start()

    # =================================================================
    # NAVIGATION & SEARCH + AUTOCOMPLETE
    # =================================================================

    def _show_view(self, view_idx: int, *, record_nav: bool = False, nav_state: dict[str, Any] | None = None) -> None:
        # Auto-collapse left rail to 64px icon-only in Watch View so cinema video + controls breathe freely!
        user_pref = getattr(self, "_rail_user_pref_collapsed", None)
        if view_idx == self.VIEW_WATCH:
            if not getattr(self, "_rail_collapsed", False):
                self._apply_rail_compact(True)
        elif view_idx != self.VIEW_FULLSCREEN:
            want_compact = bool(user_pref) if user_pref is not None else False
            if getattr(self, "_rail_collapsed", False) != want_compact:
                self._apply_rail_compact(want_compact)

        prev_idx = self.stack.currentIndex()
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
            button_icon(b, ico_name, b.toolTip() or k, color=ACCENT if (k == "watch" or checked) else MUTED, size=17, icon_only=False)

        if record_nav:
            entry = nav_state or {"view": view_idx}
            self._nav_history = self._nav_history[: self._nav_index + 1]
            self._nav_history.append(entry)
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
                QTimer.singleShot(0, self._sync_stage_frame_geometry)
            QTimer.singleShot(40, self.sync_floating_overlays)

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
                self._perform_search(self._current_search_query, self._current_search_filter)
            else:
                self._load_home_feed(self._current_topic, force_refresh=True)
        elif idx == self.VIEW_WATCH and self._current_item is not None:
            self._start_watching_item(self._current_item, force_refresh_stream=True)
        elif idx == self.VIEW_CHANNEL and self._active_channel is not None:
            self.open_channel(self._active_channel.channel_id, self._active_channel.name)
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

    def _perform_search(self, query: str, filter_key: str) -> None:
        self._show_view(self.VIEW_HOME, record_nav=True)
        self.chips_scroll.hide()
        self.search_filter_bar.show()
        self.lbl_search_heading.setText(tr_pair(f"Kết quả: “{query}”", f"Results: “{query}”"))
        lang = get_language()
        self._run_async(
            "feed",
            lambda: self.client.search(query, filter_key=filter_key, lang=lang),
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
        self._run_async(
            "feed",
            lambda procs: self.client.fetch_home_feed(
                topic_key,
                lang=lang,
                force_refresh=force_refresh,
                cookies_browser=cookies_br,
                cookies_file=cookies_file,
                processes=procs,
            ),
            on_ok=self._populate_home_grid,
            on_err=self._on_feed_error,
            pass_processes=True,
            busy_text=tr_pair("Đang tải đề xuất YouTube…", "Loading YouTube feed…"),
        )

    def _on_feed_error(self, msg: str) -> None:
        self._clear_layout(self.home_grid)
        lbl = QLabel(tr_pair(f"Không thể kết nối YouTube: {msg}", f"Could not reach YouTube: {msg}"))
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #F09595; font-size: 13px; padding: 24px;")
        self.home_grid.addWidget(lbl, 0, 0)

    def _populate_home_grid(self, items: list[OnlineVideoItem]) -> None:
        cap = 20 if self._ultra_lite_mode else 36
        self._grid_items = list(items or [])[:cap]
        self._relayout_home_grid()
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
            card = _OnlineVideoCard(item, self._thumbs, card_width=card_w)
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

    def _start_watching_item(self, item: OnlineVideoItem, *, force_refresh_stream: bool = False) -> None:
        self._current_item = item
        self._current_watch = None
        self._current_stream = None
        self._preresolved_vid = ""
        self._stream_recovery_vid = ""
        self._stream_recovery_resume_ms = 0
        self._stream_recovery_mono = 0.0
        self._desc_expanded = False
        self._last_pos_label_text = ""
        self._last_sub_anchor_rect = None
        if getattr(self, "yt_sub_layer", None) is not None and hasattr(self.yt_sub_layer, "_render_cache"):
            try:
                self.yt_sub_layer._render_cache.clear()
            except Exception:
                pass
        self.desc_browser.setMaximumHeight(82)
        if self._pip_window is not None:
            self._pip_window.set_title(item.title or item.video_id)

        self.lbl_watch_title.setText(item.title or item.video_id)
        self.lbl_audio_title.setText(item.title or item.video_id)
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
        self.lbl_mini_sub.setText(item.channel_name or "YouTube")

        self._render_queue_list()
        self.profile.record_watch(item)

        cookies_br = str(self.profile.get_pref("cookies_browser", "") or "")
        cookies_file = str(self.profile.get_pref("cookies_file", "") or "")
        lang = get_language()

        # 1. Resolve audio + video + subtitle streams via bundled yt-dlp.exe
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
            self.lbl_audio_title.setText(stream.title)
            self.lbl_mini_title.setText(stream.title)
        if stream.channel_name and not self._current_item.channel_name:
            self._current_item.channel_name = stream.channel_name
            self._current_item.channel_id = stream.channel_id
            self.btn_watch_channel.setText(stream.channel_name)
            self.lbl_audio_artist.setText(stream.channel_name)
            self.lbl_mini_sub.setText(stream.channel_name)
            self.profile.record_watch(self._current_item)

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

        # Populate YouTube CC subtitle tracks
        self.combo_sub_lang.blockSignals(True)
        self.combo_sub_lang.clear()
        for track in stream.subtitles:
            self.combo_sub_lang.addItem(track.label, track)
        pref_sub_lang = str(self.profile.get_pref("subtitle_lang", "vi") or "vi")
        picked_sub_idx = 0
        for i, trk in enumerate(stream.subtitles):
            if trk.lang_code == pref_sub_lang or trk.lang_code.startswith(pref_sub_lang + "-"):
                picked_sub_idx = i
                break
        if stream.subtitles:
            self.combo_sub_lang.setCurrentIndex(picked_sub_idx)
        self.combo_sub_lang.blockSignals(False)
        if self._normalize_sub_mode(str(self.combo_sub_mode.currentData() or "off")) == "youtube_cc":
            self.combo_sub_lang.setVisible(self.combo_sub_lang.count() > 0)

        if stream.chapters:
            self._render_chapters(stream.chapters)

        # Begin playback (preserve live timestamp during mid-stream recovery — NEVER restart from 0:00!)
        chosen_q = str(self.combo_quality.currentData() or "1080p")
        resume_ms = 0
        if self._stream_recovery_vid == stream.video_id and self._stream_recovery_resume_ms > 0:
            live_pos = int(self.player.position_ms()) if (self.player._stream and self.player._stream.video_id == stream.video_id) else 0
            resume_ms = max(int(self._stream_recovery_resume_ms), live_pos)
            self._stream_recovery_resume_ms = 0
        self.player.load_and_play(
            stream,
            audio_only=audio_only or (chosen_q == "audio_only"),
            quality="1080p" if chosen_q == "audio_only" else chosen_q,
            start_ms=resume_ms,
        )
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

    def _on_stream_recovery_needed(self, video_id: str) -> None:
        """Auto-recover via bundled yt-dlp.exe while preserving exact playback position (never restart from 0:00!)."""
        if self._current_item is None or self._current_item.video_id != video_id:
            return
        now_m = time.monotonic()
        if self._stream_recovery_vid == video_id and (now_m - float(getattr(self, "_stream_recovery_mono", 0.0) or 0.0)) < 30.0:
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
        self._on_buffering_changed(False)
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
        if not self._ultra_lite_mode:
            QTimer.singleShot(1200, self._maybe_preresolve_next)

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
        self._clear_layout(self.related_lay)
        for it in (items or [])[:20]:
            row = _CompactRelatedRow(it, self._thumbs)
            row.clicked.connect(self._on_card_clicked)
            self.related_lay.addWidget(row)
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

    def _load_comments_async(self) -> None:
        tok = self._current_watch.comment_token if self._current_watch else ""
        if not tok:
            return
        lang = get_language()
        self._run_async(
            "comments",
            lambda: self.client.fetch_comments(tok, lang=lang, limit=20),
            on_ok=self._render_comments,
            on_err=lambda _m: None,
        )

    def _render_comments(self, comments: list[OnlineComment]) -> None:
        self._clear_layout(self.comments_list_lay)
        if not comments:
            lbl = QLabel(tr_pair("Chưa có bình luận hiển thị.", "No comments available."))
            lbl.setStyleSheet("color: #7D8FA3; font-size: 12px;")
            self.comments_list_lay.addWidget(lbl)
            return
        for c in comments:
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

    def toggle_play_pause(self) -> None:
        self.player.toggle_play_pause()

    def pause_if_playing(self) -> None:
        self.player.pause_if_playing()

    def is_playing_active(self) -> bool:
        return self.player.is_playing

    def play_next(self) -> None:
        if self._repeat_mode and self._current_item is not None:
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
                self._start_watching_item(self._queue[nxt])
                return
        if self._autoplay and self._current_watch and self._current_watch.related:
            nxt_item = next(
                (r for r in self._current_watch.related if r.item_type == "video" and r.video_id),
                None,
            )
            if nxt_item is not None:
                self._queue.append(nxt_item)
                self._queue_index = len(self._queue) - 1
                self._start_watching_item(nxt_item)

    def play_previous(self) -> None:
        if self.player.position_ms() > 4000:
            self.player.seek(0)
            return
        if self._queue and self._queue_index > 0:
            self._queue_index -= 1
            self._start_watching_item(self._queue[self._queue_index])

    def _on_track_ended(self) -> None:
        if self._repeat_mode or self._autoplay or (self._queue_index + 1 < len(self._queue)):
            self.play_next()

    def _emit_media_state(self, playing: bool) -> None:
        item = self._current_item
        title = (item.title or item.video_id) if item is not None else ""
        artist = (item.channel_name or "YouTube") if item is not None else "YouTube"
        self.media_state_changed.emit(str(title), str(artist), bool(playing))

    def _on_player_state_changed(self, playing: bool) -> None:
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

    def adjust_volume(self, delta: float) -> None:
        cur = int(self.vol_slider.value())
        nxt = max(0, min(100, int(round(cur + float(delta) * 100))))
        self.vol_slider.setValue(nxt)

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
        if self._ultra_lite_mode:
            return
        nxt_item: OnlineVideoItem | None = None
        if self._queue and (self._queue_index + 1) < len(self._queue):
            nxt_item = self._queue[self._queue_index + 1]
        elif self._autoplay and self._current_watch and self._current_watch.related:
            nxt_item = next(
                (r for r in self._current_watch.related if r.item_type == "video" and r.video_id),
                None,
            )
        if nxt_item is None or not nxt_item.video_id or nxt_item.video_id == self._preresolved_vid:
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
            allowed = (win, self.yt_sub_layer, self.lbl_sub_overlay)
            sub_panel = getattr(win, "subsettings_panel", None)
            if active is not None and active not in allowed and active is not sub_panel:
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
            worker.progress.connect(self._on_ai_sub_progress)
            worker.data_ready.connect(lambda _mid, segs, v=vid, t=title, w=worker: self._on_ai_sub_finished(v, t, segs, w))
            worker.failed.connect(lambda _mid, err, w=worker: self._on_ai_sub_failed(err, w))
            worker.finished.connect(lambda w=worker: self._on_ai_worker_thread_exited(w))
            self._ai_worker = worker
            self._retiring_ai_workers.add(worker)
            worker.start()
            # Keep Whisper/NLLB at BELOW_NORMAL CPU priority so live 1080p GPU video + WASAPI audio stay silky smooth!
            QTimer.singleShot(450, lambda w=worker: self._lower_ai_worker_priority(w))
        except Exception as err:
            self._on_ai_sub_failed(str(err))

    def _on_ai_worker_thread_exited(self, worker) -> None:
        """Reclaim 100% of AI worker refs and trim Windows working-set RAM once child process is reaped."""
        self._retiring_ai_workers.discard(worker)
        if self._ai_worker is worker:
            self._ai_worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        trim_process_memory()
        if not getattr(self, "_shutting_down", False):
            QTimer.singleShot(800, trim_process_memory)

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

    def _on_ai_sub_progress(self, percent: int, message: str) -> None:
        pct = max(20, min(99, int(percent or 20)))
        self.ai_progress.setValue(pct)
        if message:
            self.lbl_ai_status.setText(f"🤖 {message} ({pct}%)")

    def _on_ai_sub_finished(self, vid: str, title: str, segments: list[Any], worker=None) -> None:
        if worker is None or self._ai_worker is worker:
            self._ai_worker = None
        self._cleanup_ai_temp_dir()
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
        if worker is None or self._ai_worker is worker:
            self._ai_worker = None
        self._cleanup_ai_temp_dir()
        self.ai_sub_bar.hide()
        trim_process_memory()
        first_line = str(err_msg or "").strip().splitlines()
        short = first_line[-1][:140] if first_line else "AI Error"
        self.status_message.emit(tr_pair(f"⚠️ Không tạo được AI Sub: {short}", f"⚠️ AI Subtitle failed: {short}"))

    def _cancel_ai_subtitle_job(self) -> None:
        self._ai_gen_vid = ""
        prev_dl = self._workers.pop("ai_audio_dl", None)
        if prev_dl is not None:
            prev_dl.cancel()
        workers_to_stop = list(self._retiring_ai_workers)
        if self._ai_worker is not None and self._ai_worker not in workers_to_stop:
            workers_to_stop.append(self._ai_worker)
        for w in workers_to_stop:
            try:
                if hasattr(w, "stop"):
                    w.stop()
                else:
                    w.requestInterruption()
                    w.wait(1500)
            except Exception:
                pass
        self._ai_worker = None
        self._retiring_ai_workers.clear()
        self._cleanup_ai_temp_dir()
        self.ai_sub_bar.hide()
        trim_process_memory()

    def _cleanup_ai_temp_dir(self) -> None:
        tmp = self._ai_temp_dir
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
        self._run_async(
            "subtitle_cc",
            lambda: self.client.fetch_subtitle_cues(trk),
            on_ok=lambda cues: self.player.set_subtitles(cues, enabled=True, display_mode="orig_only"),
            on_err=lambda _m: self.player.set_subtitles([], enabled=False),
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
        QTimer.singleShot(0, self._sync_stage_frame_geometry)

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
            pill.next_requested.connect(self.play_next)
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
        win = self.window()
        if win is not None:
            win.show()
            if win.isMinimized():
                win.showNormal()
            win.unsetCursor()
            win.setCursor(Qt.CursorShape.ArrowCursor)
            win.raise_()
            win.activateWindow()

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
            pip.next_requested.connect(self.play_next)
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
        self._pip_window.show()
        self._pip_window.raise_()
        self.apply_subtitle_style(self._sub_style_cfg)
        button_icon(self.btn_pip_mini, "picture-in-picture-2", tr_pair("Đang ở Mini-Player (bấm để thu về)", "In Mini-Player (click to restore)"), color=ACCENT, size=15)

    def exit_mini_player(self) -> None:
        if not self._is_pip_mode:
            return
        self._is_pip_mode = False
        if self._pip_window is not None:
            self._pip_window.stage_lay.removeWidget(self.stage_frame)
            self._pip_window.hide()
        self.stage_frame.setStyleSheet("")
        self._watch_left_lay.insertWidget(0, self.stage_frame)
        self.stage_frame.show()
        self._last_stage_target_h = 0
        self._sync_stage_frame_geometry()
        self.apply_subtitle_style(self._sub_style_cfg)
        button_icon(self.btn_pip_mini, "picture-in-picture-2", tr_pair("Chế độ Mini-Player nổi", "Floating Mini-Player"), color=TEXT, size=15)
        win = self.window()
        if win is not None:
            win.showNormal() if win.isMinimized() else None
            win.raise_()
            win.activateWindow()

    def _toggle_fullscreen_stage(self) -> None:
        win = self.window()
        if win is None:
            return
        if self._is_pip_mode:
            self.exit_mini_player()
        if self._is_fullscreen_stage:
            self.exit_fullscreen_stage()
        else:
            self._is_fullscreen_stage = True
            self._pre_fs_view_idx = self.stack.currentIndex()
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
            QTimer.singleShot(80, self.sync_floating_overlays)

    def _wake_fs_controls(self) -> None:
        if not self._is_fullscreen_stage:
            return
        was_hidden = self.ctrl_box.isHidden()
        self.ctrl_box.show()
        self.ctrl_box.raise_()
        self.unsetCursor()
        self.video_widget.unsetCursor()
        win = self.window()
        if win is not None:
            win.unsetCursor()
        if was_hidden:
            self.apply_subtitle_style(self._sub_style_cfg)
        self._fs_hide_timer.start()

    def _hide_fs_controls_if_idle(self) -> None:
        if not self._is_fullscreen_stage:
            return
        if self.ctrl_box.underMouse() or QApplication.activePopupWidget() is not None:
            self._fs_hide_timer.start()
            return
        self.ctrl_box.hide()
        self.apply_subtitle_style(self._sub_style_cfg)

    def exit_fullscreen_stage(self) -> None:
        if not self._is_fullscreen_stage:
            return
        self._is_fullscreen_stage = False
        self._fs_hide_timer.stop()
        self.unsetCursor()
        self.video_widget.unsetCursor()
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
        self._last_stage_target_h = 0
        self._sync_stage_frame_geometry()

        self.lbl_sub_overlay.setObjectName("ytSubOverlay")
        self.lbl_sub_overlay.style().polish(self.lbl_sub_overlay)
        self.player.set_subtitle_fullscreen(False)
        self.apply_subtitle_style(self._sub_style_cfg)

        self.top_bar.show()
        self.sub_nav.show()
        self.watch_right_panel.setVisible(not self._cinema_mode)
        self.stack.setCurrentIndex(self.VIEW_WATCH)
        if win is not None:
            if hasattr(win, "mouse_hide_timer") and win.mouse_hide_timer.isActive():
                win.mouse_hide_timer.stop()
            if win.isFullScreen():
                win.showNormal()
            if hasattr(win, "playback_bar"):
                win.playback_bar.hide()
            win.unsetCursor()
            win.setCursor(Qt.CursorShape.ArrowCursor)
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
            self.btn_subscribe.setIcon(icon("check", INK) if False else self.btn_subscribe.icon())
            self.btn_subscribe.setIconSize(QSize(0, 0))
            self.btn_subscribe.setText(tr_pair("Đăng ký", "Subscribe", lg))
        if self.btn_chan_page_sub.isChecked():
            lbl_c = tr_pair(" Đã đăng ký", " Subscribed", lg)
            button_icon(self.btn_chan_page_sub, "check", lbl_c.strip(), color=TEXT, size=14, icon_only=False)
            self.btn_chan_page_sub.setText(lbl_c)
        else:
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
        dlg.exec()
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

    def open_channel(self, channel_id: str, name_hint: str = "", tab: str = "videos") -> None:
        cid = str(channel_id or "").strip()
        if not cid:
            return
        self._show_view(self.VIEW_CHANNEL, record_nav=True)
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
        self._clear_layout(self.channel_grid)
        cols, card_w = self._compute_fluid_grid_metrics(self.channel_scroll)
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

    def open_playlist(self, playlist_url_or_id: str, *, title_hint: str = "", seed_video_id: str = "") -> None:
        raw = str(playlist_url_or_id or "").strip()
        if not raw:
            return
        self._show_view(self.VIEW_PLAYLIST, record_nav=True)
        self._active_playlist_url = raw if raw.startswith(("http://", "https://", ":")) else f"https://www.youtube.com/playlist?list={raw}"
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
        for idx, it in enumerate(self._active_playlist_items):
            row = _CompactRelatedRow(it, self._thumbs, index_num=idx + 1)
            if it.item_type == "playlist" and it.playlist_id:
                row.clicked.connect(
                    lambda item_obj: self.open_playlist(item_obj.playlist_id, title_hint=item_obj.title)
                )
            else:
                row.clicked.connect(
                    lambda item_obj, i=idx: self.play_video_item(
                        item_obj,
                        queue=[x for x in self._active_playlist_items if x.video_id],
                        queue_index=i,
                        queue_title=self._active_playlist_title,
                    )
                )
            self.pl_list_lay.addWidget(row)
        self.pl_list_lay.addStretch(1)

    def _play_active_playlist(self, *, shuffle: bool = False) -> None:
        if not self._active_playlist_items:
            return
        items = list(self._active_playlist_items)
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
                button_icon(b, ico_name, b.toolTip() or k, color=ACCENT if (k == "watch" or checked) else MUTED, size=17, icon_only=False)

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
                for idx, it in enumerate(items[:100]):
                    row = _CompactRelatedRow(it, self._thumbs, index_num=idx + 1)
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
                for idx, it in enumerate(yt_subs_videos[:60]):
                    row = _CompactRelatedRow(it, self._thumbs, index_num=idx + 1)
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
                btn_open.clicked.connect(lambda _c=False, cid=s["channel_id"], nm=s.get("name", ""): self.open_channel(cid, nm))
                btn_unsub = QPushButton(tr_pair("Hủy đăng ký", "Unsubscribe"))
                btn_unsub.setObjectName("ytActionPill")
                btn_unsub.setFixedHeight(32)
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
        QTimer.singleShot(40, self.sync_floating_overlays)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not self._is_pip_mode:
            self.hide_floating_overlays()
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
                QTimer.singleShot(150, self._hide_suggest_if_unfocused)
        elif obj is getattr(self, "lbl_audio_badge", None) and et == QEvent.Type.MouseButtonRelease:
            self._open_audio_studio(self.lbl_audio_badge)
            return True
        elif obj is self._window_filter_host:
            if et in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowActivate):
                self.sync_floating_overlays()
            elif et in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                QTimer.singleShot(20, self.sync_floating_overlays)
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
        self._flush_volume_pref()
        unregister_language_listener(self.retranslate)
        self._suggest_timer.stop()
        self._grid_resize_timer.stop()
        self._grid_batch_timer.stop()
        self._grid_pending_items.clear()
        self._vol_save_timer.stop()
        self._fs_hide_timer.stop()
        self._seek_coalesce_timer.stop()
        if self._rail_anim is not None:
            try:
                self._rail_anim.stop()
            except Exception:
                pass
            self._rail_anim = None
        if getattr(self, "seek_slider", None) is not None and hasattr(self.seek_slider, "cleanup"):
            self.seek_slider.cleanup()
        self._cancel_ai_subtitle_job()
        self._cleanup_bench_temp_dir()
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
        self.exit_pill_mode()
        if self._pill_window is not None:
            self._pill_window.deleteLater()
            self._pill_window = None
        self.exit_mini_player()
        if self._pip_window is not None:
            self._pip_window.deleteLater()
            self._pip_window = None
        self.exit_fullscreen_stage()
        for worker in list(self._workers.values()):
            try:
                worker.cancel()
                worker.wait(1200)
            except Exception:
                pass
        self._workers.clear()
        self._thumbs.shutdown()
        self.player.shutdown()
        if hasattr(self.client, "close"):
            self.client.close()
