"""Sleek Floating Studio Capsule AI progress & status overlay anchored cleanly above PlaybackBar.

Renders as an owned, focus-free frameless Windows-layered (`Tool` + `WA_TranslucentBackground`)
floating capsule centered above PlaybackBar so that:
- Zero layout shift (0 px impact on main content or PlaybackBar).
- True per-pixel antialiased rounded transparency with zero child-HWND GDI/backing-store tearing.
- Always composites crisply OVER hardware D3D11/DXGI `QVideoWidget` video in Home/Library/
  Settings/Download Large mode, For You, and Fullscreen (never swallowed by video surfaces).
- Automatically follows window move/resize/maximize/minimize, never steals focus, and never
  floats over unrelated applications on Alt-Tab.
"""
from __future__ import annotations

import re
import time
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QWidget,
)

# Strip raw monochrome emoji prefixes so the crisp halo dot + AI badge stay clean
_LEADING_EMOJI_RE = re.compile(
    r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF][\uFE0E\uFE0F\u200D]*\s*)+"
)

_OVERLAY_WINDOW_FLAGS = (
    Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.Tool
    | Qt.WindowType.WindowDoesNotAcceptFocus
)


class _AppOverlayGuard(QObject):
    """Lightweight app-level event watcher installed ONLY while AIProgressBar is non-idle.

    Immediately hides the floating Tool capsule whenever a modal/top-level QDialog,
    popup menu/panel opens, or the user Alt-Tabs away, and restores it cleanly afterward.
    """

    _WATCH_EVENTS = frozenset((
        QEvent.Type.ApplicationDeactivate,
        QEvent.Type.ApplicationActivate,
        QEvent.Type.Show,
        QEvent.Type.Hide,
        QEvent.Type.Close,
    ))

    def __init__(self, bar: "AIProgressBar"):
        super().__init__(bar)
        self._bar = bar
        self._installed = False

    def set_enabled(self, enabled: bool) -> None:
        want = bool(enabled)
        if self._installed == want:
            return
        app = QApplication.instance()
        if app is None:
            self._installed = False
            return
        if want:
            app.installEventFilter(self)
            self._installed = True
        else:
            try:
                app.removeEventFilter(self)
            except RuntimeError:
                pass
            self._installed = False

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype not in self._WATCH_EVENTS:
            return False
        bar = self._bar
        if watched is bar:
            return False
        if etype == QEvent.Type.ApplicationDeactivate:
            bar._app_deactivated = True
            if bar.isVisible():
                bar.hide()
            return False
        if etype == QEvent.Type.ApplicationActivate:
            bar._app_deactivated = False
            if bar._state != "idle" and not bar._hidden_by_controls:
                bar._geo_sync_timer.start(0)
            return False
        if isinstance(watched, QWidget) and watched is not bar._overlay_window:
            is_blocker = isinstance(watched, QDialog) or (
                watched.windowType() == Qt.WindowType.Popup
            )
            if is_blocker:
                if etype == QEvent.Type.Show:
                    if bar.isVisible():
                        bar.hide()
                elif etype in (QEvent.Type.Hide, QEvent.Type.Close):
                    if bar._state != "idle" and not bar._hidden_by_controls:
                        bar._geo_sync_timer.start(0)
        return False


class _PulseHaloDot(QWidget):
    """Antialiased studio status dot with soft radial glow halo."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._core = QColor("#8EF0D2")
        self._halo_alpha = 95

    def set_appearance(self, color: str, *, halo_alpha: int = 95) -> None:
        self._core = QColor(color)
        self._halo_alpha = max(0, min(255, int(halo_alpha)))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._halo_alpha > 0:
            grad = QRadialGradient(QPointF(cx, cy), 6.8)
            glow = QColor(self._core)
            glow.setAlpha(self._halo_alpha)
            edge = QColor(self._core)
            edge.setAlpha(0)
            grad.setColorAt(0.0, glow)
            grad.setColorAt(1.0, edge)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy), 6.8, 6.8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._core)
        p.drawEllipse(QPointF(cx, cy), 3.1, 3.1)
        p.end()


class _StudioPillCard(QFrame):
    """Sculpted antialiased glass-obsidian capsule painted on a true layered surface."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("aiPillCard")
        self.setFixedHeight(26)
        self._state = "notice"
        self._percent = 0

    def set_visual(self, state: str, percent: int) -> None:
        self._state = state
        self._percent = max(0, min(100, int(percent)))
        self.update()

    def paintEvent(self, _event) -> None:
        w = float(self.width())
        h = float(self.height())
        if w <= 2.0 or h <= 2.0:
            return
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = (h - 1.0) / 2.0
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        bg = QLinearGradient(0.0, 0.0, w, 0.0)
        if self._state == "running":
            bg.setColorAt(0.0, QColor(20, 41, 41, 246))
            bg.setColorAt(0.45, QColor(19, 30, 44, 246))
            bg.setColorAt(1.0, QColor(17, 25, 37, 246))
            border_top = QColor("#3A7B6C")
            border_bot = QColor("#254C44")
        elif self._state == "success":
            bg.setColorAt(0.0, QColor(19, 44, 36, 246))
            bg.setColorAt(0.55, QColor(18, 33, 41, 246))
            bg.setColorAt(1.0, QColor(17, 25, 37, 246))
            border_top = QColor("#419479")
            border_bot = QColor("#275E4D")
        elif self._state == "error":
            bg.setColorAt(0.0, QColor(45, 23, 30, 246))
            bg.setColorAt(0.55, QColor(29, 23, 35, 246))
            bg.setColorAt(1.0, QColor(21, 24, 35, 246))
            border_top = QColor("#964756")
            border_bot = QColor("#5F2B36")
        else:
            bg.setColorAt(0.0, QColor(22, 33, 48, 244))
            bg.setColorAt(1.0, QColor(17, 25, 37, 244))
            border_top = QColor("#394E68")
            border_bot = QColor("#26364A")

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawPath(path)

        rim = QLinearGradient(0.0, 0.0, 0.0, h)
        rim.setColorAt(0.0, border_top)
        rim.setColorAt(1.0, border_bot)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 1.0))
        p.drawPath(path)
        p.end()


class AIProgressBar(QFrame):
    """Floating centered Studio Capsule overlay for AI subtitle jobs and concise status notices."""

    cancel_requested = Signal()
    visibility_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("aiProgressStrip")
        self.setFixedHeight(30)
        self._running = False
        self._started_mono = 0.0
        self._percent = 0
        self._state = "idle"  # idle | running | notice | success | error

        # Overlay anchor & smooth float-in animation state (0.0 = hidden, 1.0 = emerged)
        self._overlay_host: QWidget | None = None
        self._overlay_anchor: QWidget | None = None
        self._overlay_window: QWidget | None = None
        self._slide_progress: float = 0.0
        self._hiding_anim: bool = False
        self._preparing_slide_in: bool = False
        self._hidden_by_controls: bool = False
        self._anim_target: float = 0.0
        self._full_status_text: str = ""
        self._app_deactivated: bool = False
        self._click_through: bool = False
        self._app_guard = _AppOverlayGuard(self)

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.valueChanged.connect(self._on_slide_value_changed)
        self._slide_anim.finished.connect(self._on_slide_finished)

        self._geo_sync_timer = QTimer(self)
        self._geo_sync_timer.setSingleShot(True)
        self._geo_sync_timer.timeout.connect(self._on_deferred_geo_sync)

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(500)
        self._elapsed_timer.timeout.connect(self._tick_elapsed)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._auto_hide)

        self._build_ui()
        self.setStyleSheet(self._stylesheet())
        self.hide()

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 1, 2, 3)
        outer.setSpacing(0)

        self._pill = _StudioPillCard(self)
        self._pill.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self._pill)
        layout.setContentsMargins(10, 0, 4, 0)
        layout.setSpacing(7)

        self.lbl_dot = _PulseHaloDot(self._pill)
        self.lbl_dot.setObjectName("aiDot")

        self.lbl_badge = QLabel("AI")
        self.lbl_badge.setObjectName("aiBadge")
        self.lbl_badge.setFixedHeight(17)
        self.lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_status = QLabel("Đang chuẩn bị...")
        self.lbl_status.setObjectName("aiStatusText")
        self.lbl_status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.lbl_status.setMinimumWidth(40)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("aiBar")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setFixedWidth(108)

        self.lbl_percent = QLabel("0%")
        self.lbl_percent.setObjectName("aiPercent")
        self.lbl_percent.setFixedWidth(40)
        self.lbl_percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.lbl_sep = QLabel("·")
        self.lbl_sep.setObjectName("aiSep")
        self.lbl_sep.setFixedWidth(6)
        self.lbl_sep.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_elapsed = QLabel("00:00")
        self.lbl_elapsed.setObjectName("aiElapsed")
        self.lbl_elapsed.setFixedWidth(44)
        self.lbl_elapsed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.btn_cancel = QPushButton("× Hủy")
        self.btn_cancel.setObjectName("aiCancelBtn")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setFixedHeight(20)
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)

        layout.addWidget(self.lbl_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_status, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addSpacing(4)
        layout.addWidget(self.progress_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_percent, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_sep, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_elapsed, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addSpacing(2)
        layout.addWidget(self.btn_cancel, 0, Qt.AlignmentFlag.AlignVCenter)

        outer.addWidget(self._pill, 1, Qt.AlignmentFlag.AlignVCenter)

    @staticmethod
    def _stylesheet() -> str:
        return """
        QFrame#aiProgressStrip {
            background: transparent;
            border: none;
        }
        QFrame#aiPillCard {
            background: transparent;
            border: none;
        }
        QLabel#aiBadge {
            background: rgba(119, 224, 190, 0.14);
            color: #93F0D4;
            border: none;
            border-radius: 5px;
            padding: 0 6px;
            font-size: 10px;
            font-weight: 700;
        }
        QLabel#aiBadge[barState="success"] {
            background: rgba(119, 224, 190, 0.20);
            color: #B2F7E2;
        }
        QLabel#aiBadge[barState="error"] {
            background: rgba(248, 113, 113, 0.18);
            color: #FCA5A5;
        }
        QLabel#aiStatusText {
            color: #EBF3FC;
            font-size: 12px;
            font-weight: 500;
            background: transparent;
            border: none;
        }
        QLabel#aiStatusText[barState="error"] {
            color: #FDE0E3;
        }
        QLabel#aiPercent {
            color: #9AF0D6;
            font-size: 11.5px;
            font-weight: 700;
            background: transparent;
            border: none;
        }
        QLabel#aiSep {
            color: #465B73;
            font-size: 11px;
            font-weight: 700;
            background: transparent;
            border: none;
        }
        QLabel#aiElapsed {
            color: #8BA0B8;
            font-size: 11.5px;
            font-family: 'Segoe UI', 'Consolas', sans-serif;
            background: transparent;
            border: none;
        }
        QProgressBar#aiBar {
            background: rgba(255, 255, 255, 0.10);
            border: none;
            border-radius: 2px;
        }
        QProgressBar#aiBar::chunk {
            background: qlineargradient(
                x1:0, y1:0, x2:1, y2:0,
                stop:0 #45C69F, stop:1 #A3F4DC
            );
            border-radius: 2px;
        }
        QPushButton#aiCancelBtn {
            background: rgba(255, 255, 255, 0.06);
            color: #B4C5D8;
            border: none;
            border-radius: 10px;
            padding: 0 9px;
            font-size: 11px;
            font-weight: 600;
        }
        QPushButton#aiCancelBtn:hover {
            background: rgba(224, 108, 117, 0.25);
            color: #FFE0E3;
        }
        QPushButton#aiCancelBtn:pressed {
            background: rgba(224, 108, 117, 0.40);
            color: #FFFFFF;
        }
        """

    def _apply_visual_state(self, state: str):
        for widget in (self.lbl_badge, self.lbl_status):
            if widget.property("barState") != state:
                widget.setProperty("barState", state)
                style = widget.style()
                if style is not None:
                    style.unpolish(widget)
                    style.polish(widget)
        self._pill.set_visual(state, self._percent)

    def _set_click_through(self, enabled: bool) -> None:
        """Enable mouse click-through on non-interactive notice/success/error toast pills."""
        want = bool(enabled)
        if self._click_through == want:
            return
        self._click_through = want
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, want)
        if self.isWindow():
            was_vis = self.isVisible()
            if was_vis:
                self.hide()
            self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, want)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _host_window_ready(self) -> bool:
        host = self._overlay_host
        if host is None or not host.isVisible() or host.width() <= 0 or host.height() <= 0:
            return False
        top = self._overlay_window or host.window()
        if top is None or not top.isVisible() or top.isMinimized():
            return False
        if getattr(top, "is_mini_mode", False):
            return False
        # Never show/flicker when YouTube Online Fullscreen has auto-hidden its control bar
        if hasattr(top, "_is_on_youtube_online_tab") and top._is_on_youtube_online_tab():
            yt = getattr(top, "youtube_online_page", None)
            if yt is not None and getattr(yt, "_is_fullscreen_stage", False):
                ctrl_box = getattr(yt, "ctrl_box", None)
                if ctrl_box is None or ctrl_box.isHidden():
                    return False
        if self._app_deactivated:
            return False
        app = QApplication.instance()
        if app is not None:
            if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
                return False
            for win in app.topLevelWidgets():
                if win is not self and win is not top and isinstance(win, QDialog) and win.isVisible():
                    return False
            active = app.activeWindow()
            if active is not None and active is not top and active is not self:
                return False
            try:
                pname = (app.platformName() or "").lower()
                if pname not in ("offscreen", "minimal"):
                    if app.applicationState() != Qt.ApplicationState.ApplicationActive:
                        return False
                    if active is None and not top.isActiveWindow():
                        return False
            except Exception:
                pass
        return True

    def attach_overlay_anchor(self, host: QWidget, anchor: QWidget | None = None):
        """Attach as an owned frameless layered Tool capsule floating crisply above `anchor`."""
        for prev in (self._overlay_window, self._overlay_host, self._overlay_anchor):
            if prev is not None:
                try:
                    prev.removeEventFilter(self)
                except RuntimeError:
                    pass
        self._overlay_host = host
        self._overlay_anchor = anchor
        self._overlay_window = host.window() if host is not None else None

        if host is not None:
            was_visible = self.isVisible()
            flags = _OVERLAY_WINDOW_FLAGS
            if self._click_through:
                flags = flags | Qt.WindowType.WindowTransparentForInput
            self.setParent(host, flags)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self._click_through)
            if not was_visible:
                self.hide()
            host.installEventFilter(self)
        if self._overlay_window is not None and self._overlay_window is not host:
            self._overlay_window.installEventFilter(self)
        if anchor is not None and anchor is not host and anchor is not self._overlay_window:
            anchor.installEventFilter(self)
        self.sync_overlay_geometry()

    def is_effectively_visible(self) -> bool:
        return bool(self.isVisible() and not self._hiding_anim)

    def suspend_for_controls_hide(self):
        """Hide cleanly alongside PlaybackBar in Fullscreen/Large idle without losing active job state."""
        if self._state != "idle":
            self._hidden_by_controls = True
        if self.isVisible():
            self.hide()

    def resume_with_controls(self, *, animate: bool = True):
        """Restore immediately whenever PlaybackBar becomes visible again during an active job/notice."""
        self._hidden_by_controls = False
        if self._state != "idle":
            self.reveal_overlay(animate=animate)

    def _compute_target_width(self, host_w: int) -> int:
        pill_lay = self._pill.layout()
        if pill_lay is not None:
            right_m = 4 if not self.btn_cancel.isHidden() else 12
            pill_lay.setContentsMargins(10, 0, right_m, 0)
        side_pad = 164 if host_w >= 900 else 28
        max_w = max(220, min(660 if self._state in ("running", "success") else 520, host_w - side_pad))
        # Calculate exact natural width of visible inner elements with DPI-safe padding so text never clips
        chrome_w = 46  # outer margins + inner pill margins + halo dot + inner spacings
        if not self.lbl_badge.isHidden():
            chrome_w += self.lbl_badge.sizeHint().width() + 8
        if not self.progress_bar.isHidden():
            chrome_w += self.progress_bar.width() + 12
        if not self.lbl_percent.isHidden():
            chrome_w += self.lbl_percent.width() + 8
        if not self.lbl_sep.isHidden():
            chrome_w += self.lbl_sep.width() + 8
        if not self.lbl_elapsed.isHidden():
            chrome_w += self.lbl_elapsed.width() + 8
        if not self.btn_cancel.isHidden():
            chrome_w += self.btn_cancel.sizeHint().width() + 10
        display = self._display_status_text()
        text_w = self.lbl_status.fontMetrics().horizontalAdvance(display) + 14 if display else 0
        natural_w = chrome_w + text_w
        target_w = max(150, min(max_w, natural_w))
        text_max = max(72, target_w - chrome_w)
        self.lbl_status.setMaximumWidth(text_max)
        return target_w

    def sync_overlay_geometry(self, *, restack: bool = True):
        """Position the floating Tool capsule centered directly above PlaybackBar in global coords."""
        host = self._overlay_host
        if host is None:
            return
        top = self._overlay_window or host.window()
        if not self._host_window_ready():
            if self.isVisible():
                self.hide()
            return
        host_w = max(0, host.width())
        host_h = max(0, host.height())
        if host_w <= 0 or host_h <= 0:
            return
        h = self.height() or 30
        host_tl = host.mapToGlobal(QPoint(0, 0))

        anchor = self._overlay_anchor
        anchor_visible = bool(anchor is not None and anchor.isVisible())
        if anchor_visible and anchor is not None:
            anchor_tl = anchor.mapToGlobal(QPoint(0, 0))
            anchor_y = anchor_tl.y()
            if anchor.y() <= 0 and host_h > anchor.height():
                anchor_y = host_tl.y() + host_h - anchor.height()
        else:
            anchor_y = host_tl.y() + host_h
            # On YouTube Online tab (playback_bar hidden), avoid overlapping YT controls / mini-bar
            if top is not None and hasattr(top, "_is_on_youtube_online_tab") and top._is_on_youtube_online_tab():
                yt = getattr(top, "youtube_online_page", None)
                if yt is not None:
                    if getattr(yt, "_is_fullscreen_stage", False):
                        ctrl_box = getattr(yt, "ctrl_box", None)
                        if ctrl_box is None or ctrl_box.isHidden():
                            if self.isVisible():
                                self.hide()
                            return
                        anchor_y = ctrl_box.mapToGlobal(QPoint(0, 0)).y() - 6
                    elif getattr(yt, "mini_bar", None) is not None and yt.mini_bar.isVisible():
                        anchor_y = yt.mini_bar.mapToGlobal(QPoint(0, 0)).y() - 6
                    elif (
                        getattr(yt, "stack", None) is not None
                        and yt.stack.currentIndex() == getattr(yt, "VIEW_WATCH", -1)
                        and getattr(yt, "ctrl_box", None) is not None
                        and yt.ctrl_box.isVisible()
                    ):
                        anchor_y = yt.ctrl_box.mapToGlobal(QPoint(0, 0)).y() - 6

        target_w = self._compute_target_width(host_w)
        progress = max(0.0, min(1.0, float(self._slide_progress)))
        # Subtle 6px upward float paired with opacity fade — zero overlap into PlaybackBar!
        rise_offset = int(round(6.0 * (1.0 - progress)))
        x = host_tl.x() + max(0, (host_w - target_w) // 2)
        y = anchor_y - h + rise_offset

        if self.x() != x or self.y() != y or self.width() != target_w or self.height() != h:
            self.setGeometry(x, y, target_w, h)
        if self.isWindow():
            self.setWindowOpacity(max(0.0, min(1.0, progress)))
        if restack and self.isVisible():
            self.raise_()

    def _on_deferred_geo_sync(self):
        if self._state != "idle" and not self._hidden_by_controls and self._host_window_ready():
            if not self.isVisible() and not self._hiding_anim:
                self.reveal_overlay(animate=False)
                return
        if self.isVisible():
            self.sync_overlay_geometry(restack=True)
            self._apply_elided_status()

    def _on_slide_value_changed(self, value):
        self._slide_progress = max(0.0, min(1.0, float(value)))
        self.sync_overlay_geometry(restack=False)

    def _display_status_text(self) -> str:
        full = self._full_status_text
        if not full:
            return ""
        cleaned = _LEADING_EMOJI_RE.sub("", full).strip()
        return cleaned if cleaned else full

    def _set_status_text(self, message: str):
        full = str(message or "")
        self._full_status_text = full
        self.lbl_status.setToolTip(full)
        self._apply_elided_status()

    def _apply_elided_status(self):
        display = self._display_status_text()
        if not display:
            self.lbl_status.setText("")
            return
        if self._overlay_host is not None and self.isVisible():
            self.sync_overlay_geometry(restack=False)
            max_w = self.lbl_status.maximumWidth()
            if 72 <= max_w < 10000:
                fm = self.lbl_status.fontMetrics()
                if fm.horizontalAdvance(display) > max_w - 2:
                    elided = fm.elidedText(display, Qt.TextElideMode.ElideRight, max(48, max_w - 2))
                    self.lbl_status.setText(elided)
                    return
        self.lbl_status.setText(display)

    def retranslate_ui(self, lang: str | None = None):
        from ui.i18n import tr_pair
        self.btn_cancel.setText(tr_pair("× Hủy", "× Cancel", lang))
        if self.isVisible():
            self.sync_overlay_geometry(restack=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._full_status_text and self._overlay_host is None:
            self.lbl_status.setText(self._display_status_text())

    def _on_slide_finished(self):
        if self._hiding_anim:
            self._hiding_anim = False
            self._slide_progress = 0.0
            self.hide()
        else:
            self._slide_progress = 1.0
            self.sync_overlay_geometry(restack=True)
            self._apply_elided_status()

    def reveal_overlay(self, *, animate: bool = True):
        """Fade & float smoothly upward above PlaybackBar (zero layout shift, works over D3D11 video)."""
        self._hiding_anim = False
        self._hidden_by_controls = False
        if self._state == "running" and not self._elapsed_timer.isActive():
            self._elapsed_timer.start()
        host = self._overlay_host
        if host is None:
            self._slide_progress = 1.0
            if not self.isVisible():
                self.show()
            return
        if not self._host_window_ready():
            self._slide_progress = 1.0
            self._geo_sync_timer.start(50)
            return
        if (
            animate
            and self.isVisible()
            and self._slide_anim.state() == QVariantAnimation.State.Running
            and self._anim_target >= 0.99
        ):
            self.sync_overlay_geometry(restack=True)
            return
        start_p = float(self._slide_progress) if self.isVisible() else 0.15
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._slide_anim.stop()
        if not animate or (1.0 - start_p) < 0.01:
            self._slide_progress = 1.0
            self._anim_target = 1.0
            self.sync_overlay_geometry(restack=False)
            if not self.isVisible():
                self.show()
            else:
                self.visibility_changed.emit(True)
            self.sync_overlay_geometry(restack=True)
            self._apply_elided_status()
            if self.isVisible():
                self._geo_sync_timer.start(0)
            return
        self._slide_progress = start_p
        self._anim_target = 1.0
        self.sync_overlay_geometry(restack=False)
        self._preparing_slide_in = True
        try:
            if not self.isVisible():
                self.show()
            else:
                self.visibility_changed.emit(True)
            self.sync_overlay_geometry(restack=True)
            self._apply_elided_status()
            self._slide_anim.setDuration(max(60, int(round(160 * (1.0 - start_p)))))
            self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._slide_anim.setStartValue(float(start_p))
            self._slide_anim.setEndValue(1.0)
            self._slide_anim.start()
        finally:
            self._preparing_slide_in = False

    def collapse_overlay(self, *, animate: bool = True):
        """Fade & float smoothly back down and hide cleanly."""
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._slide_anim.stop()
        if not self.isVisible():
            self._hiding_anim = False
            self._slide_progress = 0.0
            self._anim_target = 0.0
            return
        if not animate or not self._host_window_ready() or self._slide_progress <= 0.01:
            self._hiding_anim = False
            self._slide_progress = 0.0
            self._anim_target = 0.0
            self.hide()
            return
        self._hiding_anim = True
        self._anim_target = 0.0
        self.visibility_changed.emit(False)
        self._slide_anim.setDuration(max(60, int(round(140 * self._slide_progress))))
        self._slide_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide_anim.setStartValue(float(self._slide_progress))
        self._slide_anim.setEndValue(0.0)
        self._slide_anim.start()

    def _keep_fullscreen_controls_awake(self) -> None:
        top = self._overlay_window
        if top is not None and top.isFullScreen():
            timer = getattr(top, "mouse_hide_timer", None)
            if timer is not None and hasattr(timer, "start"):
                timer.start(3000)

    def enterEvent(self, event):
        self._keep_fullscreen_controls_awake()
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        self._keep_fullscreen_controls_awake()
        super().mouseMoveEvent(event)

    def eventFilter(self, watched, event):
        etype = event.type()
        if watched is self._overlay_window:
            if etype in (QEvent.Type.Move, QEvent.Type.Resize):
                if self.isVisible():
                    self.sync_overlay_geometry(restack=False)
                    self._geo_sync_timer.start(0)
            elif etype == QEvent.Type.WindowStateChange:
                top = self._overlay_window
                if top is not None and top.isMinimized():
                    if self._elapsed_timer.isActive():
                        self._elapsed_timer.stop()
                    if self.isVisible():
                        self.hide()
                else:
                    if self._state == "running" and not self._elapsed_timer.isActive():
                        self._elapsed_timer.start()
                    if self._state != "idle" and not self._hidden_by_controls and self._host_window_ready():
                        self._geo_sync_timer.start(0)
            elif etype == QEvent.Type.Hide:
                if self.isVisible():
                    self.hide()
            elif etype == QEvent.Type.WindowDeactivate:
                if self.isVisible() and not self._host_window_ready():
                    self.hide()
            elif etype in (QEvent.Type.Show, QEvent.Type.WindowActivate):
                self._app_deactivated = False
                if self._state == "running" and not self._elapsed_timer.isActive():
                    self._elapsed_timer.start()
                if self._state != "idle" and not self._hidden_by_controls and self._host_window_ready():
                    self._geo_sync_timer.start(0)
        elif watched is self._overlay_anchor and etype == QEvent.Type.Show:
            if self._hidden_by_controls and self._state != "idle":
                self._hidden_by_controls = False
                self.reveal_overlay(animate=True)
            elif self.isVisible():
                self.sync_overlay_geometry(restack=True)
                self._geo_sync_timer.start(0)
        elif watched in (self._overlay_host, self._overlay_anchor):
            if etype in (
                QEvent.Type.Resize,
                QEvent.Type.Move,
                QEvent.Type.Show,
                QEvent.Type.Hide,
                QEvent.Type.LayoutRequest,
            ):
                if self.isVisible():
                    self.sync_overlay_geometry(restack=False)
                    self._geo_sync_timer.start(0)
                elif self._running and not self._hidden_by_controls and etype == QEvent.Type.Show:
                    self._geo_sync_timer.start(0)
        return super().eventFilter(watched, event)

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        total = max(0, int(seconds))
        m, s = divmod(total, 60)
        return f"{m:02d}:{s:02d}"

    def _set_dot_color(self, color: str, *, halo_alpha: int = 95):
        self.lbl_dot.set_appearance(color, halo_alpha=halo_alpha)

    def _tick_elapsed(self):
        if not self._running:
            return
        elapsed = time.monotonic() - self._started_mono
        self.lbl_elapsed.setText(self._format_elapsed(elapsed))
        pulse = int(elapsed * 2) % 2 == 0
        self._set_dot_color("#96F4D8" if pulse else "#56B99B", halo_alpha=125 if pulse else 45)
        if not self._hidden_by_controls and self._host_window_ready():
            if self._needs_reveal():
                self.reveal_overlay(animate=False)
            else:
                self.sync_overlay_geometry(restack=True)
        elif self.isVisible():
            self.hide()

    def _needs_reveal(self) -> bool:
        if not self.isVisible() or self._hiding_anim:
            return True
        if self._overlay_host is not None and self._slide_anim.state() != QVariantAnimation.State.Running:
            if self._slide_progress < 0.99:
                return True
        return False

    def start_job(self, message: str = "🤖 Đang khởi động AI phụ đề..."):
        self._hide_timer.stop()
        self._hidden_by_controls = False
        self._running = True
        self._state = "running"
        self._app_guard.set_enabled(True)
        self._set_click_through(False)
        self._started_mono = time.monotonic()
        self._percent = 2
        self._apply_visual_state("running")
        self._set_dot_color("#96F4D8", halo_alpha=120)
        self.lbl_badge.setText("AI")
        self.lbl_badge.show()
        self._set_status_text(str(message or "🤖 Đang xử lý phụ đề..."))
        self.progress_bar.setValue(2)
        self.progress_bar.show()
        self.lbl_percent.setText("2%")
        self.lbl_percent.show()
        self.lbl_sep.show()
        self.lbl_elapsed.setText("00:00")
        self.lbl_elapsed.show()
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.show()
        if not self._elapsed_timer.isActive():
            self._elapsed_timer.start()
        self.reveal_overlay(animate=True)

    def show_notice(self, message: str, hide_delay_ms: int = 3000):
        """Show a brief, compact centered toast pill above PlaybackBar."""
        if not message or self._running:
            return
        self._hide_timer.stop()
        self._hidden_by_controls = False
        self._state = "notice"
        self._app_guard.set_enabled(True)
        self._set_click_through(True)
        self._percent = 0
        self._apply_visual_state("notice")
        self._set_dot_color("#77E0BE", halo_alpha=75)
        self.lbl_badge.hide()
        self._set_status_text(str(message))
        self.progress_bar.hide()
        self.lbl_percent.hide()
        self.lbl_sep.hide()
        self.lbl_elapsed.hide()
        self.btn_cancel.hide()
        self.reveal_overlay(animate=True)
        self._hide_timer.start(max(600, int(hide_delay_ms)))

    def update_progress(self, percent: int, message: str | None = None):
        if not self._running:
            self.start_job(message or "🤖 Đang xử lý phụ đề...")
        clamped = max(0, min(100, int(percent)))
        self._percent = clamped
        self.progress_bar.setValue(clamped)
        self.lbl_percent.setText(f"{clamped}%")
        self._pill.set_visual(self._state, clamped)
        if message:
            self._set_status_text(str(message))
        self.lbl_elapsed.setText(self._format_elapsed(time.monotonic() - self._started_mono))
        if not self._hidden_by_controls and self._needs_reveal():
            self.reveal_overlay(animate=True)

    def update_message(self, message: str):
        if not message:
            return
        if not self._running:
            self.start_job(message)
            return
        self._set_status_text(str(message))
        if not self._hidden_by_controls and self._needs_reveal():
            self.reveal_overlay(animate=True)

    def finish_job(self, message: str, hide_delay_ms: int = 4000):
        elapsed = time.monotonic() - self._started_mono if self._started_mono > 0 else 0.0
        self._running = False
        self._hidden_by_controls = False
        self._state = "success"
        self._app_guard.set_enabled(True)
        self._set_click_through(True)
        self._percent = 100
        self._elapsed_timer.stop()
        self._apply_visual_state("success")
        self._set_dot_color("#77E0BE", halo_alpha=110)
        self.lbl_badge.setText("✓ AI")
        self.lbl_badge.show()
        self.progress_bar.setValue(100)
        self.progress_bar.show()
        self.lbl_percent.setText("100%")
        self.lbl_percent.show()
        self.lbl_sep.show()
        if elapsed >= 0.1 and "s)" not in message:
            self._set_status_text(f"{message} · {elapsed:.1f}s")
        else:
            self._set_status_text(str(message))
        self.lbl_elapsed.setText(self._format_elapsed(elapsed))
        self.lbl_elapsed.show()
        self.btn_cancel.hide()
        self.reveal_overlay(animate=True)
        self._hide_timer.start(max(500, int(hide_delay_ms)))

    def fail_job(self, message: str, hide_delay_ms: int = 5000):
        elapsed = time.monotonic() - self._started_mono if self._started_mono > 0 else 0.0
        self._running = False
        self._hidden_by_controls = False
        self._state = "error"
        self._app_guard.set_enabled(True)
        self._set_click_through(True)
        self._percent = 0
        self._elapsed_timer.stop()
        self._apply_visual_state("error")
        self._set_dot_color("#F87171", halo_alpha=105)
        self.lbl_badge.setText("AI")
        self.lbl_badge.show()
        raw = str(message or "Lỗi xử lý AI").strip()
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if len(lines) > 1 and "Traceback (" in raw:
            prefix = lines[0].split("Traceback (", 1)[0].strip()
            tail = lines[-1]
            short_msg = f"{prefix} {tail}".strip()[:160] if prefix else tail[:160]
        else:
            short_msg = (lines[0] if lines else "Lỗi xử lý AI")[:160]
        self._set_status_text(short_msg)
        self.progress_bar.hide()
        self.lbl_percent.hide()
        self.lbl_sep.hide()
        if elapsed >= 0.1:
            self.lbl_elapsed.setText(self._format_elapsed(elapsed))
            self.lbl_elapsed.show()
        else:
            self.lbl_elapsed.hide()
        self.btn_cancel.hide()
        self.reveal_overlay(animate=True)
        self._hide_timer.start(max(800, int(hide_delay_ms)))

    def reset_idle(self):
        self._running = False
        self._hidden_by_controls = False
        self._state = "idle"
        self._app_guard.set_enabled(False)
        self._hiding_anim = False
        self._anim_target = 0.0
        self._elapsed_timer.stop()
        self._hide_timer.stop()
        self._geo_sync_timer.stop()
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._slide_anim.stop()
        self._slide_progress = 0.0
        self.hide()

    def _auto_hide(self):
        if not self._running:
            self._state = "idle"
            self._app_guard.set_enabled(False)
            self.collapse_overlay(animate=True)

    def showEvent(self, event):
        if self._state == "idle" and not self._running and not self._preparing_slide_in:
            super().showEvent(event)
            self.hide()
            return
        if (
            self._overlay_host is not None
            and not self._preparing_slide_in
            and self._slide_anim.state() != QVariantAnimation.State.Running
            and self._slide_progress <= 0.01
            and not self._hiding_anim
        ):
            self._slide_progress = 1.0
        self.sync_overlay_geometry()
        super().showEvent(event)
        self._apply_elided_status()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        was_dismissing = bool(self._hiding_anim or (self._state == "idle" and not self._running))
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._slide_anim.stop()
        self._geo_sync_timer.stop()
        self._hiding_anim = False
        if was_dismissing:
            self._slide_progress = 0.0
        elif self._state != "idle":
            self._slide_progress = 1.0
        self._anim_target = 0.0
        super().hideEvent(event)
        if was_dismissing and not self.isHidden():
            self.hide()
        self.visibility_changed.emit(False)

    def shutdown(self):
        self._running = False
        self._hidden_by_controls = False
        self._hiding_anim = False
        self._state = "idle"
        self._app_guard.set_enabled(False)
        self._elapsed_timer.stop()
        self._hide_timer.stop()
        self._geo_sync_timer.stop()
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._slide_anim.stop()
        self.hide()
