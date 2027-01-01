"""Gate the floating lyric window without changing video/window ownership."""
from bisect import bisect_right

from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from subtitle.mode import SubtitleMode


class SubtitlePresentationGuard(QObject):
    _EVENTS = frozenset((
        QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.ParentChange,
        QEvent.Type.WindowStateChange, QEvent.Type.WindowActivate,
        QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationActivate,
        QEvent.Type.ApplicationDeactivate,
    ))

    def __init__(self, owner, overlay):
        super().__init__(owner)
        self.owner = owner
        self.overlay = overlay
        self._closed = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self.application = QApplication.instance()
        self.application.installEventFilter(self)

    def _active_media_surface(self):
        owner = self.owner
        video = getattr(owner, 'video_display', None)
        if video is not None and video.isVisible() and video.window() is owner:
            return video
        audio_stage = getattr(owner, 'audio_hifi_stage', None)
        allow_audio_sub = bool(getattr(owner, '_audio_only_subtitles_enabled', False))
        if (
            allow_audio_sub
            and audio_stage is not None
            and audio_stage.isVisible()
            and audio_stage.window() is owner
        ):
            return audio_stage
        return None

    def context_allows(self):
        owner, overlay = self.owner, self.overlay
        effects = getattr(owner, 'audio_effects', None)
        if effects is not None and effects.switching:
            return False
        surface = self._active_media_surface()
        if (self._closed or not owner.isVisible() or owner.isMinimized()
                or getattr(owner, 'is_mini_mode', False)
                or getattr(owner, 'video_mode', None) == 'mini'
                or surface is None
                or not overlay.enable_render or overlay.mode.value == SubtitleMode.OFF.value):
            return False
        if self.application.activeModalWidget() or self.application.activePopupWidget():
            return False
        active = self.application.activeWindow()
        if active is not overlay and not owner.isActiveWindow():
            return False
        if any(isinstance(window, QDialog) and window.isVisible()
               for window in self.application.topLevelWidgets()):
            return False
        return True

    def allows(self):
        if not self.context_allows():
            return False
        overlay = self.overlay
        pts_ms = overlay._current_ms_cache
        idx = bisect_right(overlay._start_times, pts_ms) - 1
        if idx < 0 or idx >= len(overlay.subtitles):
            return False
        prefix_max = getattr(overlay, '_prefix_max_end', None)
        has_valid_prefix = prefix_max is not None and len(prefix_max) == len(overlay.subtitles)
        k = idx
        while k >= 0:
            cue = overlay.subtitles[k]
            if cue['start'] <= pts_ms <= cue['end']:
                return bool(overlay.build_text(cue).strip())
            if has_valid_prefix and prefix_max[k] < pts_ms:
                break
            if not has_valid_prefix and (idx - k) >= 4:
                break
            k -= 1
        return False

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.owner and kind == QEvent.Type.Close:
            self.shutdown()
            return False
        if self._closed or kind not in self._EVENTS:
            return False
        # Fast-path exit when floating subtitles are inactive (Home/Library/Mini/OFF)
        overlay = self.overlay
        if (
            not overlay.enable_render
            or not overlay.subtitles
            or overlay.mode.value == SubtitleMode.OFF.value
        ):
            if overlay.isVisible():
                overlay._smart_hide(instant=True)
            return False
        video = getattr(self.owner, 'video_display', None)
        audio_stage = getattr(self.owner, 'audio_hifi_stage', None)
        relevant = (watched is self.owner or watched is self.application
                    or isinstance(watched, QDialog)
                    or (isinstance(watched, QWidget) and watched.windowType() == Qt.WindowType.Popup)
                    or watched is video
                    or (audio_stage is not None and watched is audio_stage)
                    or (isinstance(watched, QWidget) and watched is not self.overlay and (
                        (video is not None and watched.isAncestorOf(video))
                        or (audio_stage is not None and watched.isAncestorOf(audio_stage))
                    )))
        if relevant:
            # Suppress before the dialog is painted. The queued refresh sees
            # the final activation/parent/visibility state, including paused video.
            if (isinstance(watched, QDialog) and kind == QEvent.Type.Show) or not self.allows():
                self.overlay._smart_hide(instant=True)
            self._refresh_timer.start(0)
        return False

    def schedule_refresh(self):
        if self._closed:
            return
        if not self.allows():
            self.overlay._smart_hide(instant=True)
        self._refresh_timer.start(0)

    def prepare_geometry(self):
        # For You can detach the Tool window from MainWindow. Its existing
        # VideoStage must place the newly sized cue before the first paint.
        stage = getattr(getattr(self.owner, 'foryou_page', None), 'video_container', None)
        surface = self._active_media_surface()
        if (stage is not None and surface is not None and surface.parentWidget() is stage
                and not self.overlay._user_moved):
            stage.update_layout_execution()

    def refresh(self):
        if self._closed:
            return
        self.overlay.update_position(self.overlay._current_ms_cache)

    def shutdown(self):
        self._closed = True
        self._refresh_timer.stop()
        self.application.removeEventFilter(self)
        self.overlay._smart_hide(instant=True)
