"""Reusable UI widgets, styles, workers, and thumbnail loader for YouTube Online Studio.

Extracted cleanly from `ui.pages.youtube_online_page` to keep the page module focused
and maintainable with zero behavior changes and zero eager heavy network/AI imports.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from typing import Any, Callable
import weakref

from PySide6.QtCore import (
    QEasingCurve,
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
    QFont,
    QFontMetrics,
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
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from control.worker_lifecycle import OwnedProcesses
from core.youtube_online_client import (
    OnlineChapter,
    OnlineVideoItem,
    format_seconds_mmss,
)
from ui.i18n import tr_pair
from ui.icons import ACCENT, TEXT, button_icon, icon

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
/* ---- Smart Resume Inline Bar & Pagination Load-More Buttons ---- */
QWidget#youtubeOnlineRoot QFrame#ytResumeBar {
    background: rgba(16, 38, 34, 0.88);
    border: 1px solid rgba(119, 224, 190, 0.30);
    border-radius: 10px;
}
QWidget#youtubeOnlineRoot QLabel#ytResumeText {
    color: #D9F7ED;
    font-size: 12.5px;
    font-weight: 600;
    background: transparent;
    border: none;
}
QWidget#youtubeOnlineRoot QPushButton#ytResumeResetBtn {
    background: rgba(119, 224, 190, 0.16);
    color: #8DE7CA;
    border: 1px solid rgba(119, 224, 190, 0.42);
    border-radius: 7px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 700;
}
QWidget#youtubeOnlineRoot QPushButton#ytResumeResetBtn:hover {
    background: rgba(119, 224, 190, 0.28);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytLoadMoreBtn {
    background: #141720;
    color: #DCE3EE;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 18px;
    padding: 8px 24px;
    font-size: 13px;
    font-weight: 600;
}
QWidget#youtubeOnlineRoot QPushButton#ytLoadMoreBtn:hover {
    background: #1C2230;
    border-color: rgba(119, 224, 190, 0.45);
    color: #FFFFFF;
}
QWidget#youtubeOnlineRoot QPushButton#ytLoadMoreBtn:disabled {
    background: #11131A;
    color: #6B7384;
    border-color: rgba(255, 255, 255, 0.06);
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
    MAX_INFLIGHT_HTTP = 8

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
        self._http_queue: deque[str] = deque()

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
        self._http_queue.append(u)
        self._pump_http_queue()

    def _pump_http_queue(self) -> None:
        if self._closed:
            return
        while len(self._active_replies) < self.MAX_INFLIGHT_HTTP and self._http_queue:
            u = self._http_queue.popleft()
            targets = self._pending.get(u)
            if not targets:
                continue
            # Skip queued requests whose UI labels were already destroyed before download started
            if not any(t[0]() is not None for t in targets):
                self._pending.pop(u, None)
                continue
            req = QNetworkRequest(QUrl(u))
            req.setTransferTimeout(10_000)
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
            self._pump_http_queue()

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
        self._http_queue.clear()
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
        pad = 7.0
        track_w = max(1.0, float(self.width()) - 2.0 * pad)
        ratio = max(0.0, min(1.0, (float(x) - pad) / track_w))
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
        self._dragging = False
        self._hovered = False
        self._hide_bubble()
        super().hideEvent(event)

    def focusOutEvent(self, event) -> None:
        self._dragging = False
        super().focusOutEvent(event)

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
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_ultra_lite(self, enabled: bool) -> None:
        self._ultra_lite = bool(enabled)
        self._timer.setInterval(90 if self._ultra_lite else 33)

    def _tick(self) -> None:
        step = 30.0 if self._ultra_lite else 13.6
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


class _StageHudOverlay(QWidget):
    """Translucent centered HUD feedback pill floating crisply over GPU video (Seek / Volume / Hotkeys)."""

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
        self._ultra_lite = False
        self._opacity = 1.0
        self._text = ""
        self._icon_name = ""
        self._icon_pm: QPixmap | None = None
        self._font = QFont("Segoe UI", 11)
        self._font.setBold(True)

        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(460)
        self._hold_timer.timeout.connect(self._start_fade_out)

        self._fade_anim = QVariantAnimation(self)
        self._fade_anim.setDuration(200)
        self._fade_anim.setStartValue(1.0)
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.valueChanged.connect(self._on_fade_step)
        self._fade_anim.finished.connect(self._on_fade_finished)
        self.hide()

    def set_ultra_lite(self, enabled: bool) -> None:
        self._ultra_lite = bool(enabled)

    def _on_fade_step(self, val: object) -> None:
        try:
            self._opacity = max(0.0, min(1.0, float(val)))
        except Exception:
            self._opacity = 0.0
        self.update()

    def _on_fade_finished(self) -> None:
        if self._opacity <= 0.02:
            self.hide()

    def _start_fade_out(self) -> None:
        if self._ultra_lite:
            self.hide()
            return
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self._opacity)
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def show_feedback(self, icon_name: str, text: str, anchor_rect: QRect | None) -> None:
        if anchor_rect is None or anchor_rect.width() < 80 or anchor_rect.height() < 60:
            self.dismiss()
            return
        self._hold_timer.stop()
        self._fade_anim.stop()
        self._opacity = 1.0
        self._icon_name = str(icon_name or "").strip()
        self._text = str(text or "").strip()
        self._icon_pm = None
        if self._icon_name:
            try:
                self._icon_pm = icon(self._icon_name, "#F4F6FA").pixmap(QSize(20, 20))
            except Exception:
                self._icon_pm = None
        fm = QFontMetrics(self._font)
        text_w = fm.horizontalAdvance(self._text) if self._text else 0
        has_ico = self._icon_pm is not None and not self._icon_pm.isNull()
        pad_x = 18
        gap = 9 if (has_ico and text_w > 0) else 0
        ico_w = 20 if has_ico else 0
        w = max(56, min(320, pad_x * 2 + ico_w + gap + text_w))
        h = 46
        self.setFixedSize(w, h)
        x = anchor_rect.left() + (anchor_rect.width() - w) // 2
        y = anchor_rect.top() + (anchor_rect.height() - h) // 2
        self.move(int(x), int(y))
        self.show()
        self.raise_()
        self.update()
        self._hold_timer.setInterval(520 if self._ultra_lite else 460)
        self._hold_timer.start()

    def dismiss(self) -> None:
        self._hold_timer.stop()
        self._fade_anim.stop()
        if self.isVisible():
            self.hide()

    def paintEvent(self, _event) -> None:
        if self._opacity <= 0.01:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setOpacity(self._opacity)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = rect.height() / 2.0
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        p.setBrush(QColor(10, 12, 18, 210))
        p.drawRoundedRect(rect, radius, radius)

        has_ico = self._icon_pm is not None and not self._icon_pm.isNull()
        fm = QFontMetrics(self._font)
        text_w = fm.horizontalAdvance(self._text) if self._text else 0
        gap = 9 if (has_ico and text_w > 0) else 0
        ico_w = 20 if has_ico else 0
        total_w = ico_w + gap + text_w
        start_x = int(round((self.width() - total_w) / 2.0))
        if has_ico and self._icon_pm is not None:
            iy = int(round((self.height() - 20) / 2.0))
            p.drawPixmap(start_x, iy, 20, 20, self._icon_pm)
            start_x += 20 + gap
        if self._text:
            p.setFont(self._font)
            p.setPen(QColor("#F4F6FA"))
            p.drawText(
                QRect(start_x, 0, max(0, self.width() - start_x - 10), self.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self._text,
            )
        p.end()

    def cleanup(self) -> None:
        self._hold_timer.stop()
        self._fade_anim.stop()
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


class _ThumbProgressStrip(QWidget):
    """Crisp 3px YouTube-red watch progress strip overlaid at the bottom edge of video thumbnails."""

    def __init__(self, ratio: float, *, height: int = 3, parent: QWidget | None = None):
        super().__init__(parent)
        self.ratio = max(0.02, min(0.99, float(ratio)))
        self.setFixedHeight(max(3, int(height)))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, _event) -> None:
        w = self.width()
        h = self.height()
        if w <= 2 or h <= 0:
            return
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 58))
        p.drawRect(0, 0, w, h)
        fill_w = max(4, int(round(w * self.ratio)))
        p.setBrush(QColor("#FF2B4A"))
        p.drawRect(0, 0, min(w, fill_w), h)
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
        progress_ratio: float = 0.0,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item = item
        self.progress_ratio = max(0.0, min(1.0, float(progress_ratio or 0.0)))
        self._progress_bar: _ThumbProgressStrip | None = None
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

        if 0.02 <= self.progress_ratio <= 0.99 and item.item_type == "video":
            bar = _ThumbProgressStrip(self.progress_ratio, height=3, parent=thumb_wrap)
            bar.setFixedWidth(tw)
            self._progress_bar = bar
            t_grid.addWidget(bar, 0, 0, Qt.AlignmentFlag.AlignBottom)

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
        lbl_title.setObjectName("ytCardTitle")
        lbl_title.setProperty("_i18n_skip", True)
        lbl_title.setWordWrap(True)
        lbl_title.setFixedHeight(44)
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lbl_title.setStyleSheet("QLabel#ytCardTitle { color: #F4F5F7; font-size: 14px; font-weight: 700; background: transparent; border: none; }")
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
        progress_ratio: float = 0.0,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item = item
        self.progress_ratio = max(0.0, min(1.0, float(progress_ratio or 0.0)))
        self._progress_bar: _ThumbProgressStrip | None = None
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

        if 0.02 <= self.progress_ratio <= 0.99 and item.item_type == "video":
            bar = _ThumbProgressStrip(self.progress_ratio, height=3, parent=thumb_wrap)
            bar.setFixedWidth(thumb_sz.width())
            self._progress_bar = bar
            t_grid.addWidget(bar, 0, 0, Qt.AlignmentFlag.AlignBottom)

        row.addWidget(thumb_wrap)

        col = QVBoxLayout()
        col.setContentsMargins(0, 1, 0, 1)
        col.setSpacing(2)

        lbl_t = QLabel(_elide_two_lines(item.title, 24 if index_num is not None else 27))
        lbl_t.setObjectName("ytRelTitle")
        lbl_t.setProperty("_i18n_skip", True)
        lbl_t.setWordWrap(True)
        lbl_t.setMaximumHeight(42)
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lbl_t.setStyleSheet(f"QLabel#ytRelTitle {{ color: {'#A7F3DC' if is_active else '#F2F4F8'}; font-size: 12.5px; font-weight: 600; background: transparent; border: none; }}")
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


