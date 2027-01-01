"""Audio-Only Hi-Fi Now Playing Stage for BoTube Offline playback.

Replaces the blank black ``QVideoWidget`` surface when playing audio-only
formats (FLAC, WAV, MP3, M4A, OPUS, OGG, AAC, ALAC, AIFF, etc.) in Large or
Fullscreen mode with:
  * Cached soft ambient blurred backdrop derived from cover art (or an
    obsidian-emerald studio radial gradient when no cover exists).
  * Crisp rounded album artwork (supports cached thumbnail, folder ``cover.*`` /
    ``folder.*`` art, or a sleek minimalist audiophile vinyl disc fallback).
  * Live Hi-Fi signal-path telemetry pills synced directly from
    ``AudioEffectsController`` (0 extra ffprobe calls, 0 background timers).
  * Generous bottom clearance so bilingual subtitles and kinetic effects stay
    unobstructed on top of the stage.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .i18n import get_language, tr_pair

_COVER_FILENAMES = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "cover.webp",
    "folder.jpg",
    "folder.jpeg",
    "folder.png",
    "front.jpg",
    "front.png",
    "album.jpg",
    "album.png",
)


_COVER_PATH_CACHE: dict[tuple, str | None] = {}
_COVER_PATH_CACHE_MAX = 256


def resolve_audio_cover_path(media_item) -> str | None:
    """Resolve the best available local artwork path for an audio item without spawning subprocesses."""
    if media_item is None:
        return None

    t1 = getattr(media_item, "thumbnail", None)
    t2 = getattr(media_item, "thumbnail_path", None)
    media_id = getattr(media_item, "id", None)
    media_path = getattr(media_item, "path", None)
    mtime = getattr(media_item, "mtime", None)
    cache_key = (media_id, t1, t2, media_path, mtime)
    if cache_key in _COVER_PATH_CACHE:
        cached_val = _COVER_PATH_CACHE[cache_key]
        if cached_val is None or os.path.isfile(cached_val):
            return cached_val
        _COVER_PATH_CACHE.pop(cache_key, None)

    result: str | None = None
    for cand in (t1, t2):
        if cand and os.path.isfile(cand):
            result = str(cand)
            break

    if result is None and media_id:
        try:
            from paths import storage_dir
            cached = storage_dir() / "thumbnails" / f"{media_id}.jpg"
            if cached.is_file() and cached.stat().st_size > 256:
                result = str(cached)
        except Exception:
            pass

    if result is None and media_path:
        try:
            p = Path(media_path)
            parent = p.parent
            if parent.is_dir():
                for ext in (".jpg", ".jpeg", ".png", ".webp"):
                    same_stem = parent / f"{p.stem}{ext}"
                    if same_stem.is_file():
                        result = str(same_stem)
                        break
                if result is None:
                    for fname in _COVER_FILENAMES:
                        cand = parent / fname
                        if cand.is_file():
                            result = str(cand)
                            break
        except OSError:
            pass

    if len(_COVER_PATH_CACHE) >= _COVER_PATH_CACHE_MAX:
        _COVER_PATH_CACHE.clear()
    _COVER_PATH_CACHE[cache_key] = result
    return result


class _HiFiCoverWidget(QWidget):
    """Crisp 240x240 album-art card with minimalist studio vinyl disc fallback."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(244, 244)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._pixmap: QPixmap | None = None
        self._format_tag: str = "HI-FI"

    def set_artwork(self, pixmap: QPixmap | None, format_tag: str = "HI-FI") -> None:
        self._pixmap = pixmap if (pixmap is not None and not pixmap.isNull()) else None
        self._format_tag = (format_tag or "HI-FI").strip().upper()[:8] or "HI-FI"
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(4.0, 4.0, self.width() - 8.0, self.height() - 8.0)

        # Subtle outer halo
        halo_path = QPainterPath()
        halo_path.addRoundedRect(rect.adjusted(-2.0, -2.0, 2.0, 2.0), 24.0, 24.0)
        p.fillPath(halo_path, QColor(119, 224, 190, 22))

        clip = QPainterPath()
        clip.addRoundedRect(rect, 22.0, 22.0)

        if self._pixmap is not None and not self._pixmap.isNull():
            p.save()
            p.setClipPath(clip)
            dpr = max(1.0, float(self.devicePixelRatioF()))
            tw = max(1, int(round(rect.width() * dpr)))
            th = max(1, int(round(rect.height() * dpr)))
            ckey = (self._pixmap.cacheKey(), tw, th, round(dpr, 3))
            cached = getattr(self, "_scaled_cover_cache", None)
            if cached is not None and cached[0] == ckey:
                scaled = cached[1]
            else:
                scaled = self._pixmap.scaled(
                    tw,
                    th,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                scaled.setDevicePixelRatio(dpr)
                self._scaled_cover_cache = (ckey, scaled)
            sx = (scaled.width() / dpr - rect.width()) / 2.0
            sy = (scaled.height() / dpr - rect.height()) / 2.0
            p.drawPixmap(QPointF(rect.left() - sx, rect.top() - sy), scaled)
            p.restore()
        else:
            # Obsidian studio disc plate
            p.save()
            p.setClipPath(clip)
            bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg.setColorAt(0.0, QColor("#141E2B"))
            bg.setColorAt(0.55, QColor("#0E1520"))
            bg.setColorAt(1.0, QColor("#0A1018"))
            p.fillRect(rect, bg)

            center = rect.center()
            disc_r = rect.width() * 0.39
            disc_grad = QRadialGradient(center, disc_r)
            disc_grad.setColorAt(0.0, QColor("#182433"))
            disc_grad.setColorAt(0.45, QColor("#0E141D"))
            disc_grad.setColorAt(0.92, QColor("#141D29"))
            disc_grad.setColorAt(1.0, QColor("#0A0F16"))
            p.setBrush(disc_grad)
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.2))
            p.drawEllipse(center, disc_r, disc_r)

            # Fine concentric vinyl grooves
            groove_pen = QPen(QColor(255, 255, 255, 13), 0.9)
            p.setPen(groove_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for frac in (0.86, 0.76, 0.66, 0.56):
                r = disc_r * frac
                p.drawEllipse(center, r, r)

            # Emerald center studio label
            lbl_r = disc_r * 0.36
            lbl_grad = QRadialGradient(center, lbl_r)
            lbl_grad.setColorAt(0.0, QColor("#77E0BE"))
            lbl_grad.setColorAt(0.65, QColor("#2D9D7E"))
            lbl_grad.setColorAt(1.0, QColor("#17594A"))
            p.setBrush(lbl_grad)
            p.setPen(QPen(QColor(255, 255, 255, 65), 1.0))
            p.drawEllipse(center, lbl_r, lbl_r)

            # Spindle hole
            p.setBrush(QColor("#0B1119"))
            p.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
            p.drawEllipse(center, 5.5, 5.5)

            # Format badge bottom-right inside card
            badge_w, badge_h = 62.0, 22.0
            badge_rect = QRectF(
                rect.right() - badge_w - 12.0,
                rect.bottom() - badge_h - 12.0,
                badge_w,
                badge_h,
            )
            p.setBrush(QColor(12, 18, 26, 215))
            p.setPen(QPen(QColor(119, 224, 190, 95), 1.0))
            p.drawRoundedRect(badge_rect, 8.0, 8.0)
            f = QFont("Segoe UI", 8)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#A9F1D9"))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, self._format_tag)
            p.restore()

        # Crisp specular rim
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(clip)
        p.end()


class AudioHiFiStage(QWidget):
    """Audiophile Now-Playing stage displayed in Large/Fullscreen mode for audio-only files."""

    clicked = Signal()
    double_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("audioHiFiStage")
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._cover_path: str | None = None
        self._cover_pixmap: QPixmap | None = None
        self._ambient_cache: QPixmap | None = None
        self._ambient_cache_size: tuple[int, int] = (0, 0)
        self._format_tag: str = "HI-FI"
        self._title_raw: str = ""
        self._artist_raw: str = ""
        self._signal_raw: tuple[str, str, str, str] = ("", "", "", "")
        self._corner_radius: int = 0
        self._compact_tier: int = -1

        root = QVBoxLayout(self)
        self._root_layout = root
        root.setContentsMargins(36, 28, 36, 108)
        root.setSpacing(14)

        root.addStretch(2)

        # Eyebrow studio tag
        self.lbl_eyebrow = QLabel()
        self.lbl_eyebrow.setObjectName("audioStageEyebrow")
        self.lbl_eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_eyebrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_eyebrow.setStyleSheet(
            "QLabel { color: #8DE8CA; background: rgba(119, 224, 190, 0.12); "
            "border: 1px solid rgba(119, 224, 190, 0.28); border-radius: 11px; "
            "padding: 3px 12px; font-size: 10px; font-weight: 700; letter-spacing: 1.2px; }"
        )
        eyebrow_row = QHBoxLayout()
        eyebrow_row.setContentsMargins(0, 0, 0, 0)
        eyebrow_row.addStretch()
        eyebrow_row.addWidget(self.lbl_eyebrow)
        eyebrow_row.addStretch()
        root.addLayout(eyebrow_row)

        # Centerpiece cover art
        self.cover_widget = _HiFiCoverWidget(self)
        cover_row = QHBoxLayout()
        cover_row.setContentsMargins(0, 6, 0, 6)
        cover_row.addStretch()
        cover_row.addWidget(self.cover_widget)
        cover_row.addStretch()
        root.addLayout(cover_row)

        # Track title + artist
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("audioStageTitle")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setMaximumWidth(720)
        self.lbl_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_title.setStyleSheet(
            "QLabel { color: #F5F9FF; background: transparent; border: none; "
            "font-size: 24px; font-weight: 700; }"
        )
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.addStretch()
        title_row.addWidget(self.lbl_title)
        title_row.addStretch()
        root.addLayout(title_row)

        self.lbl_artist = QLabel()
        self.lbl_artist.setObjectName("audioStageArtist")
        self.lbl_artist.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_artist.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_artist.setStyleSheet(
            "QLabel { color: rgba(218, 230, 244, 0.74); background: transparent; border: none; "
            "font-size: 14px; font-weight: 500; }"
        )
        root.addWidget(self.lbl_artist)

        # Live Hi-Fi signal-path telemetry pills
        self.signal_container = QFrame(self)
        self.signal_container.setObjectName("audioStageSignalRow")
        self.signal_container.setStyleSheet("QFrame { background: transparent; border: none; }")
        sig_layout = QHBoxLayout(self.signal_container)
        sig_layout.setContentsMargins(0, 6, 0, 0)
        sig_layout.setSpacing(8)
        sig_layout.addStretch()

        self.pill_source = self._make_pill(
            "audioStagePillSource",
            fg="#A9F1D9",
            bg="rgba(22, 42, 40, 0.80)",
            border="rgba(119, 224, 190, 0.36)",
        )
        self.pill_dsp = self._make_pill(
            "audioStagePillDsp",
            fg="#DCE8FA",
            bg="rgba(22, 30, 44, 0.80)",
            border="rgba(164, 196, 240, 0.24)",
        )
        self.pill_output = self._make_pill(
            "audioStagePillOutput",
            fg="#F5DFB0",
            bg="rgba(38, 34, 24, 0.78)",
            border="rgba(240, 200, 120, 0.30)",
        )
        for pill in (self.pill_source, self.pill_dsp, self.pill_output):
            sig_layout.addWidget(pill)
        sig_layout.addStretch()
        root.addWidget(self.signal_container)

        root.addStretch(3)
        self.retranslate_ui(get_language())

    @staticmethod
    def _make_pill(obj_name: str, *, fg: str, bg: str, border: str) -> QLabel:
        lbl = QLabel("")
        lbl.setObjectName(obj_name)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(
            f"QLabel {{ color: {fg}; background: {bg}; border: 1px solid {border}; "
            "border-radius: 12px; padding: 5px 12px; font-family: 'Segoe UI', Consolas, sans-serif; "
            "font-size: 12px; font-weight: 600; }"
        )
        lbl.hide()
        return lbl

    def set_track(
        self,
        *,
        title: str,
        artist: str = "",
        file_path: str = "",
        cover_path: str | None = None,
    ) -> None:
        self._title_raw = str(title or "").strip()
        self._artist_raw = str(artist or "").strip()
        ext = os.path.splitext(str(file_path or ""))[1].lstrip(".").upper()
        self._format_tag = ext or "HI-FI"

        self.lbl_title.setText(self._title_raw or tr_pair("Đang phát âm thanh", "Now Playing Audio"))
        artist_display = self._artist_raw
        if not artist_display or artist_display.lower() in ("unknown artist", "local media"):
            artist_display = f"{self._format_tag} · Hi-Fi Audio"
        self.lbl_artist.setText(artist_display)

        self.set_cover_art(cover_path)

    def set_cover_art(self, cover_path: str | None) -> None:
        clean = str(cover_path).strip() if cover_path else None
        if clean and not os.path.isfile(clean):
            clean = None
        if clean == self._cover_path and (clean is None or self._cover_pixmap is not None):
            self.cover_widget.set_artwork(self._cover_pixmap, self._format_tag)
            return

        self._cover_path = clean
        self._ambient_cache = None
        self._ambient_cache_size = (0, 0)

        if clean:
            reader = QImageReader(clean)
            reader.setAutoTransform(True)
            src_sz = reader.size()
            if src_sz.isValid() and (src_sz.width() > 640 or src_sz.height() > 640):
                reader.setScaledSize(src_sz.scaled(640, 640, Qt.AspectRatioMode.KeepAspectRatio))
            img = reader.read()
            pm = QPixmap.fromImage(img) if not img.isNull() else QPixmap(clean)
            self._cover_pixmap = pm if not pm.isNull() else None
        else:
            self._cover_pixmap = None

        self.cover_widget.set_artwork(self._cover_pixmap, self._format_tag)
        self.update()

    @staticmethod
    def _localize_signal_label(text: str, lang: str) -> str:
        val = str(text or "").strip()
        if not val or lang != "en":
            return val
        replacements = (
            ("Chưa phát", "Idle"),
            ("Đang đọc…", "Reading…"),
            ("Nguyên gốc", "Original"),
            ("Mặc định hệ thống", "System Default"),
            ("Mặc định", "Default"),
            ("Loa 30°", "Studio 30°"),
            ("Sống động", "Vivid"),
            ("Ấm", "Warm"),
            ("Nguồn:", "Source:"),
            ("Xử lý:", "DSP:"),
            ("Đầu ra:", "Output:"),
            ("dải", "bands"),
        )
        out = val
        for vi, en in replacements:
            out = out.replace(vi, en)
        return out

    def set_signal_path(
        self,
        src_text: str,
        dsp_text: str,
        out_text: str,
        tooltip: str = "",
    ) -> None:
        self._signal_raw = (
            str(src_text or "").strip(),
            str(dsp_text or "").strip(),
            str(out_text or "").strip(),
            str(tooltip or "").strip(),
        )
        self._apply_signal_texts(get_language())

    def _apply_signal_texts(self, lang: str) -> None:
        src, dsp, out, tip = self._signal_raw
        # If source hasn't been probed yet, show file format badge cleanly
        if not src and self._format_tag:
            src = self._format_tag

        pairs = (
            (self.pill_source, self._localize_signal_label(src, lang)),
            (self.pill_dsp, self._localize_signal_label(dsp, lang)),
            (self.pill_output, self._localize_signal_label(out, lang)),
        )
        any_visible = False
        for pill, label in pairs:
            if label:
                pill.setText(label)
                pill.show()
                any_visible = True
            else:
                pill.clear()
                pill.hide()
        self.signal_container.setVisible(any_visible)
        self.signal_container.setToolTip(self._localize_signal_label(tip, lang))

    def retranslate_ui(self, lang: str | None = None) -> None:
        lg = get_language() if lang is None else ("en" if str(lang).startswith("en") else "vi")
        self.lbl_eyebrow.setText(tr_pair("PHÒNG NGHE HI-FI", "HI-FI AUDIO STAGE", lg))
        if not self._title_raw:
            self.lbl_title.setText(tr_pair("Đang phát âm thanh", "Now Playing Audio", lg))
        self._apply_signal_texts(lg)

    def _ensure_ambient_backdrop(self) -> QPixmap | None:
        if self._cover_pixmap is None or self._cover_pixmap.isNull():
            return None
        if self._ambient_cache is not None:
            return self._ambient_cache

        # Keep a tiny 128x128 smooth ambient texture (~64 KB vs 14-33 MB) and scale smoothly in paintEvent
        tiny: QImage = self._cover_pixmap.toImage().scaled(
            48,
            48,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        soft = QPixmap.fromImage(tiny).scaled(
            128,
            128,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._ambient_cache = soft
        self._ambient_cache_size = (128, 128)
        return soft

    def set_compact_rounded(self, radius: int = 0) -> None:
        r = max(0, int(radius or 0))
        if r != self._corner_radius:
            self._corner_radius = r
            self.update()

    def _apply_responsive_metrics(self) -> None:
        h = self.height()
        if h <= 0:
            return
        if h < 420:
            tier = 0
            cover_sz = max(116, min(148, int(h * 0.36)))
            margins = (20, 12, 20, 56)
            spacing = 8
            title_px = 17
            artist_px = 12
        elif h < 580:
            tier = 1
            cover_sz = max(152, min(196, int(h * 0.38)))
            margins = (28, 18, 28, 76)
            spacing = 10
            title_px = 20
            artist_px = 13
        else:
            tier = 2
            cover_sz = 244
            margins = (36, 28, 36, 108)
            spacing = 14
            title_px = 24
            artist_px = 14

        if self.cover_widget.width() != cover_sz:
            self.cover_widget.setFixedSize(cover_sz, cover_sz)
        if tier != self._compact_tier:
            self._compact_tier = tier
            self._root_layout.setContentsMargins(*margins)
            self._root_layout.setSpacing(spacing)
            self.lbl_title.setStyleSheet(
                f"QLabel {{ color: #F5F9FF; background: transparent; border: none; "
                f"font-size: {title_px}px; font-weight: 700; }}"
            )
            self.lbl_artist.setStyleSheet(
                f"QLabel {{ color: rgba(218, 230, 244, 0.74); background: transparent; border: none; "
                f"font-size: {artist_px}px; font-weight: 500; }}"
            )

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()

        if self._corner_radius > 0:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(rect), float(self._corner_radius), float(self._corner_radius))
            p.setClipPath(clip)

        ambient = self._ensure_ambient_backdrop()
        if ambient is not None:
            p.drawPixmap(rect, ambient)
            veil = QLinearGradient(0.0, 0.0, 0.0, float(rect.height()))
            veil.setColorAt(0.0, QColor(9, 13, 20, 178))
            veil.setColorAt(0.50, QColor(8, 12, 18, 198))
            veil.setColorAt(1.0, QColor(6, 9, 14, 240))
            p.fillRect(rect, veil)
        else:
            bg = QLinearGradient(0.0, 0.0, 0.0, float(rect.height()))
            bg.setColorAt(0.0, QColor("#0C131D"))
            bg.setColorAt(0.55, QColor("#090E16"))
            bg.setColorAt(1.0, QColor("#06090E"))
            p.fillRect(rect, bg)

            cx = rect.width() * 0.5
            cy = rect.height() * 0.40
            aura_r = max(220.0, min(rect.width(), rect.height()) * 0.45)
            aura = QRadialGradient(QPointF(cx, cy), aura_r)
            aura.setColorAt(0.0, QColor(119, 224, 190, 34))
            aura.setColorAt(0.55, QColor(42, 128, 110, 14))
            aura.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(rect, aura)

        p.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_metrics()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class MiniAudioCoverWidget(QWidget):
    """Compact 140x80 Hi-Fi cover preview replacing the blank black mini QVideoWidget for audio tracks."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("miniAudioCover")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._cover_path: str | None = None
        self._pixmap: QPixmap | None = None
        self._ambient: QPixmap | None = None
        self._scaled_cache: QPixmap | None = None
        self._scaled_cache_key = None
        self._format_tag: str = "HI-FI"

    def set_track(self, *, cover_path: str | None = None, file_path: str = "") -> None:
        ext = os.path.splitext(str(file_path or ""))[1].lstrip(".").upper()
        new_tag = (ext or "HI-FI")[:6]
        clean = str(cover_path).strip() if cover_path else None
        if clean and not os.path.isfile(clean):
            clean = None
        if clean == self._cover_path and new_tag == self._format_tag and (clean is None or self._pixmap is not None):
            return
        self._format_tag = new_tag
        if clean != self._cover_path:
            self._cover_path = clean
            self._ambient = None
            self._scaled_cache = None
            self._scaled_cache_key = None
            if clean:
                reader = QImageReader(clean)
                reader.setAutoTransform(True)
                src_sz = reader.size()
                if src_sz.isValid() and (src_sz.width() > 256 or src_sz.height() > 256):
                    reader.setScaledSize(src_sz.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio))
                img = reader.read()
                pm = QPixmap.fromImage(img) if not img.isNull() else QPixmap(clean)
                self._pixmap = pm if not pm.isNull() else None
                if self._pixmap is not None:
                    tiny = self._pixmap.toImage().scaled(
                        24, 24,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self._ambient = QPixmap.fromImage(tiny).scaled(
                        64, 64,
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
            else:
                self._pixmap = None
        self.update()

    def paintEvent(self, _event) -> None:
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.0, 0.0, float(w), float(h))
        outer = QPainterPath()
        outer.addRoundedRect(rect, 6.0, 6.0)
        p.setClipPath(outer)

        if self._ambient is not None:
            p.drawPixmap(self.rect(), self._ambient)
            p.fillRect(self.rect(), QColor(8, 12, 18, 155))
        else:
            bg = QLinearGradient(0.0, 0.0, float(w), float(h))
            bg.setColorAt(0.0, QColor("#122230"))
            bg.setColorAt(1.0, QColor("#0A1019"))
            p.fillRect(self.rect(), bg)

        # Centered crisp square cover (or minimalist vinyl disc when no cover exists)
        side = max(24.0, float(min(w, h) - 10))
        cx = (w - side) * 0.5
        cy = (h - side) * 0.5
        art_rect = QRectF(cx, cy, side, side)
        art_clip = QPainterPath()
        art_clip.addRoundedRect(art_rect, 7.0, 7.0)

        if self._pixmap is not None and not self._pixmap.isNull():
            p.save()
            p.setClipPath(art_clip)
            dpr = max(1.0, float(self.devicePixelRatioF()))
            tw = max(1, int(round(side * dpr)))
            skey = (id(self._pixmap), tw)
            if self._scaled_cache is not None and self._scaled_cache_key == skey:
                scaled = self._scaled_cache
            else:
                scaled = self._pixmap.scaled(
                    tw, tw,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._scaled_cache = scaled
                self._scaled_cache_key = skey
            sx = max(0, (scaled.width() - tw) // 2)
            sy = max(0, (scaled.height() - tw) // 2)
            p.drawPixmap(art_rect, scaled, QRectF(sx, sy, tw, tw))
            p.restore()
            p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
            p.drawPath(art_clip)
        else:
            # Minimalist vinyl disc icon
            center = art_rect.center()
            r = side * 0.44
            p.setPen(QPen(QColor(119, 224, 190, 90), 1.2))
            p.setBrush(QColor("#101A26"))
            p.drawEllipse(center, r, r)
            p.setPen(QPen(QColor(119, 224, 190, 55), 0.9))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, r * 0.65, r * 0.65)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#77E0BE"))
            p.drawEllipse(center, r * 0.24, r * 0.24)
            p.setBrush(QColor("#0B1017"))
            p.drawEllipse(center, r * 0.09, r * 0.09)

        # Tiny top-right format badge (FLAC / MP3 / WAV)
        if self._format_tag:
            f = QFont("Segoe UI", 7)
            f.setWeight(QFont.Weight.Bold)
            p.setFont(f)
            fm = p.fontMetrics()
            bw = fm.horizontalAdvance(self._format_tag) + 8
            bh = 14
            brect = QRectF(w - bw - 4.0, 4.0, float(bw), float(bh))
            bpath = QPainterPath()
            bpath.addRoundedRect(brect, 4.0, 4.0)
            p.fillPath(bpath, QColor(11, 20, 28, 210))
            p.setPen(QPen(QColor(119, 224, 190, 120), 0.8))
            p.drawPath(bpath)
            p.setPen(QColor("#9EF0D6"))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, self._format_tag)

        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        p.drawPath(outer)
        p.end()
