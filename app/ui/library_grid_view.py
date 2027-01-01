"""Viewport-sized Library cards; full metadata remains the playback source."""
import math
from collections import deque
from pathlib import Path
from PySide6.QtCore import QObject, QEvent, QRect, Qt, QTimer
from PySide6.QtWidgets import QToolTip
from .media_card import MediaCard

_AUDIO_EXTENSIONS = frozenset({
    '.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.opus',
    '.wma', '.alac', '.aiff', '.aif', '.ape', '.wv',
})


def _is_audio_media(item) -> bool:
    raw = str(getattr(item, 'path', '') or getattr(item, 'filepath', '') or '')
    if not raw:
        return False
    return Path(raw).suffix.lower() in _AUDIO_EXTENSIONS


class LibraryGridView(QObject):
    def __init__(self, window, page):
        super().__init__(page)
        self.window, self.page = window, page
        self.source, self.visible, self.cards = [], [], []
        self.order = []
        self.queries = deque()
        self.query = ''
        self.sort_mode = 'default'
        self.media_type = 'all'
        self.playing_media_id = getattr(page, '_pending_playing_media_id', None)
        self.job = None
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.render)
        self.filter_timer = QTimer(self)
        self.filter_timer.setSingleShot(True)
        self.filter_timer.timeout.connect(self._filter_chunk)
        self.layout = page.grid_layout
        self.layout.setEnabled(False)
        page.scroll_area.viewport().installEventFilter(self)
        page.scroll_area.verticalScrollBar().valueChanged.connect(self.schedule)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.schedule()
        elif event.type() == QEvent.Type.Hide:
            self.timer.stop()
        return False

    def schedule(self, *args):
        if not self.closed and not self.timer.isActive():
            self.timer.start(16)

    def _apply_sort_and_type(self, items):
        mt = getattr(self, 'media_type', 'all') or 'all'
        if mt == 'audio':
            filtered = [it for it in items if _is_audio_media(it)]
        elif mt == 'video':
            filtered = [it for it in items if not _is_audio_media(it)]
        else:
            filtered = list(items)

        sm = getattr(self, 'sort_mode', 'default') or 'default'
        if sm == 'name_asc':
            filtered.sort(key=lambda it: str(getattr(it, 'title', '') or '').lower())
        elif sm == 'newest':
            filtered.sort(key=lambda it: float(getattr(it, 'mtime', 0.0) or 0.0), reverse=True)
        elif sm == 'duration_desc':
            filtered.sort(key=lambda it: float(getattr(it, 'duration', 0.0) or 0.0), reverse=True)
        return filtered

    def set_view_filters(self, *, sort_mode: str | None = None, media_type: str | None = None):
        changed = False
        if sort_mode is not None and sort_mode in ('default', 'name_asc', 'newest', 'duration_desc'):
            if sort_mode != self.sort_mode:
                self.sort_mode = sort_mode
                changed = True
        if media_type is not None and media_type in ('all', 'video', 'audio'):
            if media_type != self.media_type:
                self.media_type = media_type
                changed = True
        if not changed:
            return
        self.filter_timer.stop()
        self.job = None
        self.queries.clear()
        self.order = self._apply_sort_and_type(self.source)
        if self.query:
            q = self.query
            self.visible = [it for it in self.order if q in str(getattr(it, 'title', '') or '').lower()]
        else:
            self.visible = list(self.order)
        self.page.scroll_area.verticalScrollBar().setValue(0)
        self.render()

    def load(self, items):
        self.closed = False
        self.filter_timer.stop()
        self.job = None
        self.queries.clear()
        self.source = list(items)
        self.order = self._apply_sort_and_type(self.source)
        self.visible = list(self.order)
        self.query = ''
        self.page.scroll_area.verticalScrollBar().setValue(0)
        self.render()

    def get_playback_playlist(self):
        # The old grid queue included hidden search cards as well.
        return list(self.order)

    def filter(self, text):
        query = text.lower().strip()
        if query == self.query:
            return
        self.query = query
        self.queries.append(query)
        if self.job is None:
            self._start_filter()

    def _start_filter(self):
        query = self.queries.popleft()
        if not query:
            self.job = None
            self.visible = list(self.order)
            if self.queries:
                self._start_filter()
            else:
                self.render()
            return
        self.job = dict(query=query, source=self.order, offset=0, results=[], misses=[])
        self.filter_timer.start(0)

    def _filter_chunk(self):
        job = self.job
        if job is None:
            return
        try:
            end = min(len(job['source']), job['offset'] + 500)
            query = job['query']
            for item in job['source'][job['offset']:end]:
                title_txt = str(getattr(item, 'title', None) or '').lower()
                if query in title_txt:
                    job['results'].append(item)
                else:
                    job['misses'].append(item)
            job['offset'] = end
            if end < len(job['source']):
                self.filter_timer.start(0)
            else:
                # QGridLayout re-adds matching cards at the end of its item order.
                # Preserve that legacy queue effect without allocating every card.
                if job['results']:
                    self.order = job['misses'] + job['results']
                self.job = None
                if self.queries:
                    self._start_filter()
                else:
                    self.visible = job['results']
                    self.render()
        except Exception:
            self.job = None
            if self.queries:
                self._start_filter()
            else:
                self.visible = list(self.order)
                self.render()

    def _publish(self):
        if getattr(self.window, 'grid_layout', None) is self.layout:
            live = [card for card in self.cards if not card.isHidden()]
            self.window.grid_widgets = live
            self.window.card_map = {card.id: card for card in live}

    def _sync_empty_state(self, viewport):
        lbl = getattr(self, '_empty_label', None)
        if len(self.visible) > 0:
            if lbl is not None and lbl.isVisible():
                lbl.hide()
            return
        if lbl is None:
            from PySide6.QtWidgets import QLabel
            lbl = QLabel(self.page.grid_container)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setStyleSheet(
                "QLabel { color: #8FA2B7; font-size: 14px; font-weight: 500; "
                "background: transparent; border: none; padding: 28px; }"
            )
            self._empty_label = lbl
        from ui.i18n import tr_pair
        has_any = len(self.order) > 0
        has_query = bool(self.query.strip() or self.media_type != 'all')
        if has_any and has_query:
            lbl.setText(tr_pair("Không tìm thấy video/nhạc nào phù hợp với bộ lọc hiện tại.", "No matching media files found for the current filter."))
        else:
            lbl.setText(tr_pair("Chưa có tệp media nào — bấm “Mở thư mục” phía trên để bắt đầu.", "No media files yet — click “Open Folder” above to get started."))
        w = max(240, viewport.width() - 32)
        h = max(140, min(260, viewport.height() - 40))
        lbl.setGeometry(16, 24, w, h)
        lbl.show()
        lbl.raise_()

    def render(self):
        if self.closed or not self.page.isVisible():
            return
        viewport = self.page.scroll_area.viewport()
        columns = max(1, viewport.width() // 230)
        margins = self.layout.contentsMargins()
        gap = self.layout.spacing()
        pitch = 210 + gap
        row_count = math.ceil(len(self.visible)/columns)
        height = margins.top() + margins.bottom() + max(0, row_count*pitch-gap)
        if len(self.visible) == 0:
            height = max(height, max(180, viewport.height() - 16))
        self.page.grid_container.setMinimumHeight(height)
        self.page.grid_container.setMinimumWidth(0)
        top = self.page.scroll_area.verticalScrollBar().value()
        first = max(0, (top-margins.top())//pitch-1)
        last = min(row_count, math.ceil((top+viewport.height()-margins.top())/pitch)+1)
        indices = range(first*columns, min(len(self.visible), last*columns))
        prev_by_key = {}
        spare_cards = []
        for card in self.cards:
            key = getattr(card, '_row_signature', None)
            if key is not None and key not in prev_by_key:
                prev_by_key[key] = card
            else:
                spare_cards.append(card)

        # Retain already-bound cards for items still in viewport (avoids rebinding 80%+ cards per scrolled row)
        ordered_cards = [None] * len(indices)
        wanted_keys = set()
        for pos, index in enumerate(indices):
            item = self.visible[index]
            sig = (id(item), item.id, item.title, item.mtime, item.thumbnail)
            if sig in prev_by_key and sig not in wanted_keys:
                ordered_cards[pos] = prev_by_key.pop(sig)
                wanted_keys.add(sig)
        spare_cards.extend(prev_by_key.values())

        for pos, index in enumerate(indices):
            if ordered_cards[pos] is None:
                if spare_cards:
                    ordered_cards[pos] = spare_cards.pop()
                else:
                    it = self.visible[index]
                    card = MediaCard(it, self.page.grid_container)
                    card._row_signature = (id(it), it.id, it.title, it.mtime, it.thumbnail)
                    card.clicked.connect(self.window.on_media_clicked)
                    card.clicked.connect(self.window.sync_to_foryou)
                    # Keep the established grid/widget API; geometry is managed here.
                    self.layout.addWidget(card)
                    ordered_cards[pos] = card

        for extra in spare_cards:
            extra.hide()
            self.layout.removeWidget(extra)
            extra.deleteLater()

        self.cards = ordered_cards
        available = max(0, viewport.width()-margins.left()-margins.right()-gap*(columns-1))
        width, remainder = divmod(available, columns)
        rebound = bool(spare_cards)
        playing_id = self.playing_media_id
        for card, index in zip(self.cards, indices):
            item = self.visible[index]
            is_playing = bool(playing_id and item.id == playing_id)
            signature = (id(item), item.id, item.title, item.mtime, item.thumbnail)
            if getattr(card, '_row_signature', None) != signature:
                card.bind_media(item, is_active=is_playing)
                card._row_signature = signature
                rebound = True
            else:
                card.set_active(is_playing)
            row, column = divmod(index, columns)
            x = margins.left()+column*(width+gap)+min(column, remainder)
            card.setGeometry(QRect(x, margins.top()+row*pitch,
                                   max(200, width+(column < remainder)), 210))
            card.show()
        if rebound and QToolTip.isVisible():
            QToolTip.hideText()
        self._sync_empty_state(viewport)
        self._publish()

    def set_playing_media_id(self, media_id):
        self.playing_media_id = media_id
        for card in self.cards:
            try:
                card.set_active(bool(media_id and card.id == media_id))
            except RuntimeError:
                pass

    def refresh_thumbnail(self, media_id, thumb_path):
        if not media_id or not thumb_path:
            return
        for seq in (self.source, self.order, self.visible):
            for it in seq:
                if getattr(it, 'id', None) == media_id and getattr(it, 'thumbnail', None) != thumb_path:
                    it.thumbnail = thumb_path
        for card in self.cards:
            try:
                if card.id == media_id:
                    card.update_thumbnail(thumb_path)
                    it = card.metadata
                    card._row_signature = (id(it), it.id, it.title, it.mtime, it.thumbnail)
            except RuntimeError:
                pass

    def retranslate_ui(self, lang=None):
        for card in self.cards:
            try:
                card.retranslate_ui(lang)
            except RuntimeError:
                pass
        lbl = getattr(self, '_empty_label', None)
        if lbl is not None and lbl.isVisible():
            self._sync_empty_state(self.page.scroll_area.viewport())

    def clear(self):
        self.timer.stop()
        self.filter_timer.stop()
        self.job = None
        self.queries.clear()
        self.order = []
        self.source, self.visible = [], []
        self.query = ''
        if QToolTip.isVisible():
            QToolTip.hideText()
        for card in self.cards:
            card.hide()
            card.set_active(False)
            card.thumb_label.clear()
            card._row_signature = None
            card._is_loaded = False
            card._attempt_key = None
            card._missing_thumb_path = None
        self.page.grid_container.setMinimumHeight(0)
        self._publish()


def library_grid(window, page):
    if not hasattr(page, '_library_grid_view'):
        page._library_grid_view = LibraryGridView(window, page)
    return page._library_grid_view
