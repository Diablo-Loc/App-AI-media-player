"""Refresh the existing mini video surface when its layout/first frame is ready."""
from PySide6.QtCore import QObject, QEvent, QTimer, Slot
from PySide6.QtMultimedia import QVideoFrame


class MiniVideoDock(QObject):
    def __init__(self, container):
        super().__init__(container)
        self.container = container
        self.video = None
        self._audio_cover = None
        self._audio_mode = False
        self._awaiting_frame = True
        self._frame_connected = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        container.installEventFilter(self)

    def _connect_frame_hook(self):
        if self._frame_connected or self.video is None or self._audio_mode:
            return
        if self.video.parentWidget() is not self.container:
            return
        sink = self.video.videoSink() if hasattr(self.video, "videoSink") else None
        if sink is None:
            return
        try:
            sink.videoFrameChanged.connect(self._on_frame)
            self._frame_connected = True
        except Exception:
            self._frame_connected = False

    def _disconnect_frame_hook(self):
        if not self._frame_connected:
            return
        self._frame_connected = False
        if self.video is None:
            return
        try:
            sink = self.video.videoSink() if hasattr(self.video, "videoSink") else None
            if sink is not None:
                sink.videoFrameChanged.disconnect(self._on_frame)
        except (TypeError, RuntimeError):
            pass

    def set_audio_cover_widget(self, widget):
        self._audio_cover = widget
        if widget is not None:
            widget.hide()

    def set_audio_mode(self, enabled: bool):
        flag = bool(enabled)
        self._audio_mode = flag
        if flag:
            self._disconnect_frame_hook()
        self.refresh()

    def bind(self, video):
        if self.video is video:
            return
        if self.video is not None:
            try:
                self.video.removeEventFilter(self)
            except RuntimeError:
                pass
            self._disconnect_frame_hook()
        self.video = video
        if video is not None:
            video.installEventFilter(self)
            self.prepare_media()

    def prepare_media(self):
        self._awaiting_frame = True
        self._connect_frame_hook()
        self.refresh()
        self._timer.start(0)

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype in (QEvent.Type.Show, QEvent.Type.Resize,
                     QEvent.Type.LayoutRequest, QEvent.Type.ParentChange):
            if self.video is not None and self.video.parentWidget() is not self.container:
                self._disconnect_frame_hook()
            elif not self._audio_mode:
                self._awaiting_frame = True
                self._connect_frame_hook()
            self._timer.start(0)
        elif etype == QEvent.Type.Hide and watched is self.container:
            self._disconnect_frame_hook()
        return False

    @Slot(QVideoFrame)
    def _on_frame(self, frame):
        if self._audio_mode or self.video is None or self.video.parentWidget() is not self.container:
            self._disconnect_frame_hook()
            return
        if self._awaiting_frame and frame.isValid() and self.refresh():
            self._awaiting_frame = False
            self._disconnect_frame_hook()

    @Slot()
    def refresh(self):
        if self.container.layout():
            self.container.layout().activate()
        rect = self.container.rect()
        if self._audio_mode and self._audio_cover is not None:
            if self.video is not None and self.video.parentWidget() is self.container:
                self.video.hide()
            if self._audio_cover.geometry() != rect:
                self._audio_cover.setGeometry(rect)
            if self.container.isVisible():
                self._audio_cover.show()
                self._audio_cover.raise_()
                self._audio_cover.update()
            return True
        if self._audio_cover is not None and not self._audio_cover.isHidden():
            self._audio_cover.hide()
        video = self.video
        if video is None or video.parentWidget() is not self.container:
            return False
        if video.geometry() != rect:
            video.setGeometry(rect)
        if self.container.isVisible():
            # Startup lowered the native video surface. Restore it for the new
            # media and the first decoded frame without resetting the player.
            video.show()
            video.raise_()
            video.update()
        return True
