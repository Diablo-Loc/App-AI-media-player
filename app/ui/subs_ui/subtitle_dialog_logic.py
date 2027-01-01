import os
import re
import json
from PySide6.QtWidgets import (
    QMessageBox, QApplication, QInputDialog, QFileDialog, QMenu,QAbstractItemView
)
from PySide6.QtCore import Qt, QSettings, QPoint
from PySide6.QtGui import QAction
from ui.subs_ui.subtitle_utils import _parse_time_str, _format_time, _get_app_root
from ui.subs_ui.subtitle_io import load_subs, save_subs
from ui.subs_ui.subtitle_model import SnapshotCommand
from ui.subs_ui.subtitle_commands import (
    InsertRowsCommand, RemoveRowsCommand, ReplaceSegmentsCommand,
    BatchShiftCommand, SplitRowCommand, MergeRowsCommand
)
from ui.subs_ui.subtitle_workers import AlignWorker, TranslationWorker


class SubtitleToolsDialogLogic:
    def _resolve_subtitle_path(self) -> str:
        if not self.media_path and not self.media_id:
            return ""

        filename = os.path.splitext(os.path.basename(self.media_path))[0] if self.media_path else self.media_id
        media_dir = os.path.dirname(self.media_path) if self.media_path else ""
        app_root = _get_app_root()
        storage_dir = os.path.join(app_root, "storage")
        sub_storage_dir = os.path.join(storage_dir, "subtitles")
        os.makedirs(sub_storage_dir, exist_ok=True)

        candidates = [
            os.path.join(sub_storage_dir, "json", f"{self.media_id}.json") if self.media_id else "",
            os.path.join(sub_storage_dir, f"{self.media_id}.json") if self.media_id else "",
            os.path.join(sub_storage_dir, "ass", f"{self.media_id}.ass") if self.media_id else "",
            os.path.join(sub_storage_dir, f"{self.media_id}.ass") if self.media_id else "",
            os.path.join(sub_storage_dir, "source", "srt", f"{filename}.srt"),
            os.path.join(media_dir, "subtitles", f"{filename}.ass") if media_dir else "",
            (os.path.splitext(self.media_path)[0] + ".ass") if self.media_path else ""
        ]

        for candidate in candidates:
            if candidate and os.path.exists(candidate):
                return candidate
        return os.path.join(sub_storage_dir, "json", f"{self.media_id or filename}.json")

    def sync_context_from_parent(self):
        parent = self.parent()
        if parent:
            if hasattr(parent, 'current_media_id') and parent.current_media_id:
                self.media_id = parent.current_media_id
            if hasattr(parent, 'current_media_path') and parent.current_media_path:
                self.media_path = parent.current_media_path
            if hasattr(parent, 'app_controller'):
                ctrl = parent.app_controller
                ctrl_lang = getattr(ctrl, 'detected_lang', '')
                if ctrl_lang:
                    self.detected_lang = ctrl_lang
                if not self.media_id and getattr(ctrl, 'current_media_item', None):
                    self.media_id = getattr(ctrl.current_media_item, 'id', '')
                    self.media_path = getattr(ctrl.current_media_item, 'path', '')

        self.sub_path = self._resolve_subtitle_path()
        idx = self.combo_lang.findText(self.detected_lang.upper())
        if idx >= 0:
            self.combo_lang.setCurrentIndex(idx)

    def _disconnect_player_signals(self):
        if getattr(self, '_connected_player', None):
            try:
                self._connected_player.positionChanged.disconnect(self._on_player_position_changed)
            except Exception:
                pass
            try:
                self._connected_player.playbackStateChanged.disconnect(self._on_playback_state_changed)
            except Exception:
                pass
            self._connected_player = None

    def _on_tab_changed(self, index: int):
        if index != 1:
            self._disconnect_player_signals()
            try:
                if self.playback_timer.isActive():
                    self.playback_timer.stop()
            except Exception:
                pass
            return

        parent = self.parent()
        if not parent or not hasattr(parent, 'app_controller'):
            try:
                if not self.playback_timer.isActive():
                    self.playback_timer.start()
                self._sync_active_sub_highlight()
            except Exception:
                pass
            return

        ctrl = parent.app_controller
        player = getattr(ctrl, 'player', None)
        if player is not None:
            if hasattr(player, 'positionChanged'):
                try:
                    player.positionChanged.connect(self._on_player_position_changed)
                    self._connected_player = player
                except Exception:
                    self._connected_player = None
            if hasattr(player, 'playbackStateChanged'):
                try:
                    player.playbackStateChanged.connect(self._on_playback_state_changed)
                except Exception:
                    pass

        try:
            if not self.playback_timer.isActive():
                self.playback_timer.start()
            self._sync_active_sub_highlight()
        except Exception:
            pass

    def closeEvent(self, event):
        self._cancel_editor_workers()
        try:
            self._disconnect_player_signals()
        except Exception:
            pass
        # Disconnect undo/redo signals if present to avoid callbacks after destruction
        try:
            us = getattr(self, 'undo_stack', None)
            if us is not None:
                try:
                    us.canUndoChanged.disconnect()
                except Exception:
                    pass
                try:
                    us.canRedoChanged.disconnect()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if self.playback_timer.isActive():
                self.playback_timer.stop()
        except Exception:
            pass
        return super().closeEvent(event)

    def _own_editor_worker(self, worker):
        from control.worker_lifecycle import editor_worker_owner
        self._workers_closed = False
        if not getattr(self, '_worker_close_connected', False):
            self.finished.connect(self._cancel_editor_workers)
            self._worker_close_connected = True
        editor_worker_owner().own(worker)

    def _cancel_editor_workers(self):
        self._workers_closed = True
        for name in ('trans_worker', 'align_worker'):
            worker = getattr(self, name, None)
            if worker is not None:
                try:
                    if worker.isRunning():
                        worker.requestInterruption()
                except RuntimeError:
                    pass

    def _on_playback_state_changed(self, state):
        if self.tabs.currentIndex() != 1:
            return
        try:
            self._sync_active_sub_highlight()
        except Exception:
            pass

    def load_from_media_file(self, media_id: str) -> bool:
        parent = self.parent()
        subtitle_mgr = None
        if parent and hasattr(parent, 'app_controller'):
            subtitle_mgr = getattr(parent.app_controller, 'subtitle_mgr', None)

        if subtitle_mgr and media_id:
            self.raw_data = subtitle_mgr.get_raw_data(media_id)

        if not self.raw_data and self.sub_path and self.sub_path.endswith('.json') and os.path.exists(self.sub_path):
            try:
                with open(self.sub_path, 'r', encoding='utf-8') as f:
                    self.raw_data = json.load(f)
            except Exception:
                pass

        if not self.raw_data or not isinstance(self.raw_data.get('segments'), list):
            return False

        if 'language' in self.raw_data and self.raw_data['language']:
            self.detected_lang = self.raw_data['language']
            idx = self.combo_lang.findText(self.detected_lang.upper())
            if idx >= 0:
                self.combo_lang.setCurrentIndex(idx)

        segments = self.raw_data.get('segments', [])
        lines_orig = []
        for seg in segments:
            start = seg.get('start', 0.0)
            end = seg.get('end', 0.0)
            orig_text = seg.get('text', '') or seg.get('orig', '') or seg.get('jp', '')
            lines_orig.append(f"[{start:.2f} --> {end:.2f}] {orig_text}")

        self.editor_orig.setPlainText("\n".join(lines_orig))
        self._update_combined_table_ui(segments)
        import html as _html
        parent = self.parent()
        cur_item = getattr(getattr(parent, "app_controller", None), "current_media_item", None) if parent else None
        display_name = getattr(cur_item, "title", None) or media_id or "Đã nạp"
        self.lbl_info.setText(f"<b>📂 Bài hiện tại:</b> {_html.escape(str(display_name))}")
        self._loaded_media_id = media_id
        return True

    def on_reload_clicked(self):
        self.sync_context_from_parent()
        if not self.load_from_media_file(self.media_id):
            self.load_subtitle_content()

    def _update_combined_table_ui(self, segments: list):
        self.table_model.set_segments(segments or [])
        self.table_model.set_active_row(-1)
        # keep a cached snapshot representing current known state
        try:
            self._last_snapshot = self.table_model.snapshot()
        except Exception:
            self._last_snapshot = []

        try:
            self.table_combined.resizeColumnsToContents()
        except Exception:
            pass

    def _on_model_data_changed(self, topLeft, bottomRight, roles=None):
        # Ignore highlight-only BackgroundRole repaints triggered by set_active_row()
        if roles and all(r == Qt.BackgroundRole for r in roles):
            return
        # Called after model data changes (cell edits). Create a snapshot undo
        try:
            after = self.table_model.snapshot()
        except Exception:
            return

        # If the latest command already recorded this 'after' state, skip
        try:
            cnt = self.undo_stack.count()
            if cnt > 0:
                top_cmd = self.undo_stack.command(cnt - 1)
                if hasattr(top_cmd, 'after') and top_cmd.after == after:
                    self._last_snapshot = after
                    return
        except Exception:
            pass

        before = getattr(self, '_last_snapshot', []) or []
        if before == after:
            return

        try:
            cmd = SnapshotCommand(self.table_model, before, after, "Edit Cell")
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, "Edit Cell")

        self._last_snapshot = after

    def _sync_active_sub_highlight(self):
        if self.tabs.currentIndex() != 1:
            return

        parent = self.parent()
        if not parent or not hasattr(parent, 'app_controller'):
            return

        ctrl = parent.app_controller
        curr_time = None
        if hasattr(parent, 'authoritative_subtitle_position_ms') and callable(getattr(parent, 'authoritative_subtitle_position_ms')):
            try:
                curr_time = parent.authoritative_subtitle_position_ms() / 1000.0
            except Exception:
                curr_time = None
        if curr_time is None and hasattr(ctrl, 'get_current_position_seconds') and callable(getattr(ctrl, 'get_current_position_seconds')):
            try:
                curr_time = ctrl.get_current_position_seconds()
            except Exception:
                curr_time = None
        elif curr_time is None and hasattr(ctrl, 'player') and hasattr(ctrl.player, 'position'):
            try:
                curr_time = ctrl.player.position() / 1000.0
            except Exception:
                curr_time = None

        if curr_time is None:
            return

        self._sync_active_sub_for_time(float(curr_time))

    def _sync_active_sub_for_time(self, curr_time: float):
        from bisect import bisect_right

        row_count = self.table_model.rowCount()
        if row_count <= 0:
            current_active = -1
        else:
            # Fast O(log N) lookup with live cache invalidated on any model edit
            cache = getattr(self, "_active_row_interval_cache", None)
            if not getattr(self, "_active_row_cache_wired", False):
                self._active_row_cache_wired = True
                def _inv(*args):
                    # dataChanged(topLeft, bottomRight, roles): skip pure highlight-role repaints
                    if len(args) >= 3 and args[2] and all(r == Qt.BackgroundRole for r in args[2]):
                        return
                    self._active_row_interval_cache = None
                for sig_name in ("dataChanged", "modelReset", "rowsInserted", "rowsRemoved"):
                    sig = getattr(self.table_model, sig_name, None)
                    if sig is not None:
                        try:
                            sig.connect(_inv)
                        except Exception:
                            pass
            if cache is None or len(cache[0]) != row_count:
                starts: list[float] = []
                ends: list[float] = []
                prefix_max_end: list[float] = []
                monotonic = True
                prev_st = -1e18
                running_max_end = -1e18
                for row in range(row_count):
                    st_text = self.table_model.data(self.table_model.index(row, 0), Qt.DisplayRole) or ""
                    et_text = self.table_model.data(self.table_model.index(row, 1), Qt.DisplayRole) or ""
                    try:
                        st = _parse_time_str(st_text)
                        et = _parse_time_str(et_text)
                    except Exception:
                        st, et = -1.0, -1.0
                    if st < prev_st:
                        monotonic = False
                    prev_st = st
                    if et > running_max_end:
                        running_max_end = et
                    starts.append(st)
                    ends.append(et)
                    prefix_max_end.append(running_max_end)
                cache = (starts, ends, prefix_max_end, monotonic)
                self._active_row_interval_cache = cache

            starts, ends, prefix_max_end, monotonic = cache
            current_active = -1
            if monotonic:
                idx = bisect_right(starts, curr_time) - 1
                while idx >= 0:
                    if starts[idx] <= curr_time <= ends[idx]:
                        current_active = idx
                        break
                    if prefix_max_end[idx] < curr_time:
                        break
                    idx -= 1
            else:
                for row in range(row_count):
                    if starts[row] <= curr_time <= ends[row]:
                        current_active = row

        if current_active != self.active_row_index:
            self.table_model.set_active_row(current_active)
            if current_active >= 0:
                try:
                    idx = self.table_model.index(current_active, 2)
                    self.table_combined.scrollTo(idx, QAbstractItemView.PositionAtCenter)
                except Exception:
                    pass
            self.active_row_index = current_active

    def _on_player_position_changed(self, pos_ms: int):
        try:
            parent = self.parent()
            if parent and hasattr(parent, 'authoritative_subtitle_position_ms') and callable(getattr(parent, 'authoritative_subtitle_position_ms')):
                curr_sec = float(parent.authoritative_subtitle_position_ms()) / 1000.0
            else:
                curr_sec = float(pos_ms) / 1000.0
            self._sync_active_sub_for_time(curr_sec)
        except Exception:
            pass

    def _sync_orig_editor_from_segments(self, segments: list):
        if not hasattr(self, 'editor_orig'):
            return
        lines_orig = []
        for seg in segments or []:
            start = float(seg.get('start', 0.0) or 0.0)
            end = float(seg.get('end', 0.0) or 0.0)
            orig_text = seg.get('text', '') or seg.get('orig', '') or seg.get('jp', '')
            lines_orig.append(f"[{start:.2f} --> {end:.2f}] {orig_text}")
        self.editor_orig.setPlainText("\n".join(lines_orig))

    def _highlight_active_row(self, row: int):
        self.table_model.set_active_row(row)

    def _on_table_data_changed(self, topLeft, bottomRight, roles=None):
        pass

    def _snap_times(self):
        sel = self.table_combined.selectionModel().selectedRows()
        if sel:
            rows = sorted(set(idx.row() for idx in sel))
        else:
            rows = list(range(self.table_model.rowCount()))

        for r in rows:
            st_text = self.table_model.data(self.table_model.index(r, 0), Qt.DisplayRole) or "0"
            et_text = self.table_model.data(self.table_model.index(r, 1), Qt.DisplayRole) or "0"
            try:
                st = _parse_time_str(st_text)
                et = _parse_time_str(et_text)
            except Exception:
                continue

            def snap(x):
                return round(round(x / 0.05) * 0.05, 2)

            new_st = snap(st)
            new_et = snap(et)
            if new_et < new_st:
                new_et = round(new_st + 0.05, 2)

            self.table_model.setData(self.table_model.index(r, 0), _format_time(new_st))
            self.table_model.setData(self.table_model.index(r, 1), _format_time(new_et))

    def _push_undo(self, before: list, after: list, text: str):
        try:
            cmd = SnapshotCommand(self.table_model, before, after, text)
            self.undo_stack.push(cmd)
        except Exception:
            pass

    def _on_row_double_clicked(self, index):
        row = index.row()
        self._seek_to_row(row)

    def _seek_to_row(self, row: int):
        parent = self.parent()
        if not parent or not hasattr(parent, 'app_controller'):
            return
        ctrl = parent.app_controller
        st_text = self.table_model.data(self.table_model.index(row, 0), Qt.DisplayRole) or "0"
        try:
            sec = _parse_time_str(st_text)
        except Exception:
            return

        try:
            if hasattr(ctrl, 'seek') and callable(getattr(ctrl, 'seek')):
                ctrl.seek(sec)
            elif hasattr(ctrl, 'player') and hasattr(ctrl.player, 'setPosition'):
                ctrl.player.setPosition(int(sec * 1000))
        except Exception:
            pass

    def _on_row_clicked(self, index):
        row = index.row()
        mods = QApplication.keyboardModifiers()
        if mods & Qt.ControlModifier:
            self._seek_to_row(row)

    def _hide_and_return(self):
        self._hidden_for_return = True
        try:
            self._disconnect_player_signals()
        except Exception:
            pass

        try:
            if self.playback_timer.isActive():
                self.playback_timer.stop()
        except Exception:
            pass

        self.hide()

    def _on_table_context_menu(self, point: QPoint):
        from ui.i18n import tr_pair
        idx = self.table_combined.indexAt(point)
        row = idx.row() if idx.isValid() else -1
        menu = QMenu(self)

        act_seek = QAction(tr_pair("Tua đến đầu câu", "Seek to Start"), self)
        act_seek.triggered.connect(lambda: self._seek_to_row(row) if row >= 0 else None)
        menu.addAction(act_seek)

        act_split = QAction(tr_pair("Tách dòng (giữa)", "Split Row (mid)"), self)
        act_split.triggered.connect(lambda: self._action_split(row))
        menu.addAction(act_split)

        act_merge = QAction(tr_pair("Gộp với dòng kế", "Merge with Next"), self)
        act_merge.triggered.connect(lambda: self._action_merge(row))
        menu.addAction(act_merge)

        menu.addSeparator()

        act_shift_plus = QAction(tr_pair("Dịch +0.5 giây", "Shift +0.5s"), self)
        act_shift_plus.triggered.connect(lambda: self._action_shift_selected(0.5))
        menu.addAction(act_shift_plus)

        act_shift_minus = QAction(tr_pair("Dịch -0.5 giây", "Shift -0.5s"), self)
        act_shift_minus.triggered.connect(lambda: self._action_shift_selected(-0.5))
        menu.addAction(act_shift_minus)

        act_batch = QAction(tr_pair("Dịch thời gian hàng loạt...", "Batch Shift..."), self)
        act_batch.triggered.connect(self._action_batch_shift)
        menu.addAction(act_batch)

        menu.addSeparator()
        act_delete = QAction(tr_pair("Xóa dòng", "Delete Row"), self)
        act_delete.triggered.connect(self._delete_table_row)
        menu.addAction(act_delete)

        menu.exec(self.table_combined.viewport().mapToGlobal(point))

    def _action_split(self, row: int):
        if row < 0 or row >= self.table_model.rowCount():
            return
        before = self.table_model.snapshot()
        st = float(self.table_model._segments[row]['start'])
        et = float(self.table_model._segments[row]['end'])
        mid = round((st + et) / 2.0, 2)
        seg = dict(self.table_model._segments[row])
        self.table_model._segments[row]['end'] = mid
        new_seg = dict(seg)
        new_seg['start'] = mid
        new_seg['end'] = et
        self.table_model.insertRows(row + 1, 1)
        self.table_model._segments[row + 1] = new_seg
        self.table_model.dataChanged.emit(self.table_model.index(row, 0), self.table_model.index(row + 1, 4), [Qt.DisplayRole])
        after = self.table_model.snapshot()
        try:
            cmd = SplitRowCommand(self.table_model, before, after, "Split Row")
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, "Split Row")

    def _action_merge(self, row: int):
        if row < 0 or row + 1 >= self.table_model.rowCount():
            return
        before = self.table_model.snapshot()
        first = dict(self.table_model._segments[row])
        second = dict(self.table_model._segments[row + 1])
        merged = {
            'start': first['start'],
            'end': second['end'],
            'text': (first.get('text', '') or '') + ' ' + (second.get('text', '') or ''),
            'orig': (first.get('orig', '') or '') + ' ' + (second.get('orig', '') or ''),
            'en': (first.get('en', '') or '') + ' ' + (second.get('en', '') or ''),
            'vi': (first.get('vi', '') or '') + ' ' + (second.get('vi', '') or '')
        }
        self.table_model._segments[row] = merged
        self.table_model.removeRows(row + 1, 1)
        self.table_model.dataChanged.emit(self.table_model.index(row, 0), self.table_model.index(row, 4), [Qt.DisplayRole])
        after = self.table_model.snapshot()
        try:
            cmd = MergeRowsCommand(self.table_model, before, after, "Merge Rows")
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, "Merge Rows")

    def _action_shift_selected(self, delta_seconds: float):
        sel = self.table_combined.selectionModel().selectedRows()
        if sel:
            rows = sorted(set(idx.row() for idx in sel))
        else:
            rows = list(range(self.table_model.rowCount()))
        before = self.table_model.snapshot()
        for r in rows:
            try:
                self.table_model._segments[r]['start'] = round(float(self.table_model._segments[r]['start']) + delta_seconds, 3)
                self.table_model._segments[r]['end'] = round(float(self.table_model._segments[r]['end']) + delta_seconds, 3)
            except Exception:
                pass
        self.table_model.dataChanged.emit(self.table_model.index(0, 0), self.table_model.index(self.table_model.rowCount()-1, 4), [Qt.DisplayRole])
        after = self.table_model.snapshot()
        try:
            cmd = BatchShiftCommand(self.table_model, before, after, delta_seconds)
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, f"Shift {delta_seconds}s")

    def _action_batch_shift(self):
        from ui.i18n import tr_pair
        val, ok = QInputDialog.getDouble(
            self,
            tr_pair("Dịch thời gian hàng loạt", "Batch Shift"),
            tr_pair("Số giây dịch (nhập số âm để sớm hơn):", "Shift seconds (use negative to move earlier):"),
            0.5,
            -3600.0,
            3600.0,
            2,
        )
        if not ok:
            return
        delta = float(val)
        sel = self.table_combined.selectionModel().selectedRows()
        if sel:
            rows = sorted(set(idx.row() for idx in sel))
        else:
            rows = list(range(self.table_model.rowCount()))
        before = self.table_model.snapshot()
        for r in rows:
            try:
                self.table_model._segments[r]['start'] = round(float(self.table_model._segments[r]['start']) + delta, 3)
                self.table_model._segments[r]['end'] = round(float(self.table_model._segments[r]['end']) + delta, 3)
            except Exception:
                pass
        self.table_model.dataChanged.emit(self.table_model.index(0, 0), self.table_model.index(self.table_model.rowCount()-1, 4), [Qt.DisplayRole])
        after = self.table_model.snapshot()
        try:
            cmd = BatchShiftCommand(self.table_model, before, after, delta)
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, f"Batch Shift {delta}s")

    def _can_run_table_shortcut(self) -> bool:
        if hasattr(self, "tabs") and self.tabs.currentIndex() != 1:
            return False
        fw = QApplication.focusWidget()
        if fw is not None:
            from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QTextEdit
            if isinstance(fw, (QLineEdit, QPlainTextEdit, QTextEdit)):
                return False
        return True

    def _shortcut_split_current(self):
        if not self._can_run_table_shortcut():
            return
        idx = self.table_combined.currentIndex()
        row = idx.row() if idx.isValid() else -1
        self._action_split(row)

    def _shortcut_merge_current(self):
        if not self._can_run_table_shortcut():
            return
        idx = self.table_combined.currentIndex()
        row = idx.row() if idx.isValid() else -1
        self._action_merge(row)

    def _shortcut_shift_current(self, delta: float):
        if not self._can_run_table_shortcut():
            return
        self._action_shift_selected(delta)

    def _reset_row_style(self, row: int):
        self.table_model.set_active_row(-1)

    def _add_table_row(self):
        before = self.table_model.snapshot()
        current_index = self.table_combined.currentIndex()
        current_row = current_index.row() if current_index.isValid() else -1
        insert_row = current_row + 1 if current_row >= 0 else self.table_model.rowCount()

        self.table_model.insertRows(insert_row, 1)

        if insert_row > 0 and self.table_model.rowCount() > 1:
            prev_end_text = self.table_model.data(self.table_model.index(insert_row - 1, 1), Qt.DisplayRole)
            prev_end_str = prev_end_text if prev_end_text else "0.00"
            start_val = _format_time(_parse_time_str(prev_end_str))
        else:
            start_val = "0.00"

        end_val = _format_time(_parse_time_str(start_val) + 3.0)

        self.table_model.setData(self.table_model.index(insert_row, 0), start_val)
        self.table_model.setData(self.table_model.index(insert_row, 1), end_val)
        self.table_model.setData(self.table_model.index(insert_row, 2), "")
        self.table_model.setData(self.table_model.index(insert_row, 3), "")
        self.table_model.setData(self.table_model.index(insert_row, 4), "")

        self.table_combined.selectRow(insert_row)
        self.table_combined.setCurrentIndex(self.table_model.index(insert_row, 2))
        after = self.table_model.snapshot()
        try:
            cmd = InsertRowsCommand(self.table_model, before, after, "Insert Row")
            self.undo_stack.push(cmd)
        except Exception:
            self._push_undo(before, after, "Insert Row")

    def _delete_table_row(self):
        current_index = self.table_combined.currentIndex()
        current_row = current_index.row() if current_index.isValid() else -1
        if current_row >= 0:
            before = self.table_model.snapshot()
            self.table_model.removeRows(current_row, 1)
            after = self.table_model.snapshot()
            try:
                cmd = RemoveRowsCommand(self.table_model, before, after, "Delete Row")
                self.undo_stack.push(cmd)
            except Exception:
                self._push_undo(before, after, "Delete Row")
            next_row = min(current_row, self.table_model.rowCount() - 1)
            if next_row >= 0:
                self.table_combined.selectRow(next_row)
                self.table_combined.setCurrentIndex(self.table_model.index(next_row, 2))

    def _handle_paste_shortcut(self):
        if self.tabs.currentIndex() == 1 and self.table_combined.hasFocus():
            self.paste_to_table()

    def paste_to_table(self):
        from ui.i18n import tr_pair
        text = QApplication.clipboard().text().strip()
        if not text:
            return

        parsed_segments = self._parse_text_to_segments(text)
        if not parsed_segments:
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair(
                    "Nội dung dán không hợp lệ hoặc không nhận diện được phụ đề!",
                    "Pasted content is invalid or no subtitle lines were recognized!",
                ),
            )
            return

        reply = QMessageBox.question(
            self,
            tr_pair("Xác nhận dán", "Confirm Paste"),
            tr_pair(
                f"Bạn có muốn THAY THẾ toàn bộ bảng bằng {len(parsed_segments)} dòng phụ đề từ Clipboard không?\n\n(Chọn No để CHÈN Nối Tiếp vào cuối bảng)",
                f"Do you want to REPLACE the entire table with {len(parsed_segments)} subtitle line(s) from the Clipboard?\n\n(Choose No to APPEND to the end of the table)",
            ),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
        )

        if reply == QMessageBox.Cancel:
            return
        elif reply == QMessageBox.Yes:
            before = self.table_model.snapshot()
            self._update_combined_table_ui(parsed_segments)
            after = self.table_model.snapshot()
            try:
                cmd = ReplaceSegmentsCommand(self.table_model, before, after, "Replace Table")
                self.undo_stack.push(cmd)
            except Exception:
                self._push_undo(before, after, "Replace Table")
        else:
            before = self.table_model.snapshot()
            for seg in parsed_segments:
                row = self.table_model.rowCount()
                self.table_model.insertRows(row, 1)
                self.table_model.setData(self.table_model.index(row, 0), _format_time(seg.get('start', 0.0)))
                self.table_model.setData(self.table_model.index(row, 1), _format_time(seg.get('end', 0.0)))
                self.table_model.setData(self.table_model.index(row, 2), seg.get('text', ''))
                self.table_model.setData(self.table_model.index(row, 3), seg.get('en', ''))
                self.table_model.setData(self.table_model.index(row, 4), seg.get('vi', ''))
            after = self.table_model.snapshot()
            try:
                cmd = ReplaceSegmentsCommand(self.table_model, before, after, "Paste Append Segments")
                self.undo_stack.push(cmd)
            except Exception:
                self._push_undo(before, after, "Paste Segments")

    def _import_subs(self):
        from ui.i18n import tr_pair
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr_pair("Nhập phụ đề", "Import Subtitles"),
            "",
            tr_pair("Tệp phụ đề (*.json *.lrc *.srt *.ass);;Tất cả tệp (*)", "Subtitle Files (*.json *.lrc *.srt *.ass);;All Files (*)"),
        )
        if not path:
            return
        try:
            segments = load_subs(path)
        except Exception:
            QMessageBox.warning(self, tr_pair("Lỗi", "Error"), tr_pair("Không thể đọc file phụ đề.", "Could not read subtitle file."))
            return

        if not segments:
            QMessageBox.warning(self, tr_pair("Lỗi", "Error"), tr_pair("File không chứa phụ đề hợp lệ.", "File does not contain valid subtitles."))
            return

        before = self.table_model.snapshot()
        self.table_model.set_segments(segments)
        self._sync_orig_editor_from_segments(segments)
        after = self.table_model.snapshot()
        self._push_undo(before, after, "Import Subtitles")

    def _export_subs(self):
        from ui.i18n import tr_pair
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr_pair("Xuất phụ đề", "Export Subtitles"),
            "",
            tr_pair("Tệp phụ đề (*.json *.lrc *.srt *.ass);;Tất cả tệp (*)", "Subtitle Files (*.json *.lrc *.srt *.ass);;All Files (*)"),
        )
        if not path:
            return
        try:
            segments = self.table_model.get_segments()
            save_subs(path, segments)
        except Exception:
            QMessageBox.warning(self, tr_pair("Lỗi", "Error"), tr_pair("Không thể lưu file phụ đề.", "Could not save subtitle file."))

    def _parse_text_to_segments(self, text: str) -> list:
        normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
        blocks = re.split(r'\n\s*\n', normalized_text)
        parsed = []
        for i, block in enumerate(blocks):
            lines = [l.strip() for l in block.splitlines() if l.strip()]
            if not lines:
                continue

            start, end = round(i * 3.0, 2), round(i * 3.0 + 2.8, 2)
            orig_text, en, vi = "", "", ""
            time_match = re.search(r'\[\s*([\d:.,]+)\s*-->\s*([\d:.,]+)\s*\]', lines[0])
            start_idx = 0
            if time_match:
                start = _parse_time_str(time_match.group(1))
                end = _parse_time_str(time_match.group(2))
                start_idx = 1

            for line in lines[start_idx:]:
                if ':' in line:
                    parts = line.split(':', 1)
                    tag = parts[0].strip().upper()
                    val = parts[1].strip()
                    if tag == 'EN':
                        en = val
                    elif tag == 'VI':
                        vi = val
                    else:
                        orig_text = val
                else:
                    if not orig_text:
                        orig_text = line
                    elif not en:
                        en = line
                    elif not vi:
                        vi = line

            parsed.append({
                "start": start,
                "end": end,
                "text": orig_text or en or vi,
                "orig": orig_text or en or vi,
                "en": en,
                "vi": vi
            })
        return parsed

    def load_subtitle_content(self):
        if self.sub_path and os.path.exists(self.sub_path):
            from ui.i18n import tr_pair
            try:
                with open(self.sub_path, "r", encoding="utf-8-sig", errors="ignore") as f:
                    content = f.read()
                self.editor_orig.setPlainText(content)
                self.lbl_info.setText(tr_pair(f"<b>📂 File phụ đề:</b> {self.sub_path}", f"<b>📂 Subtitle file:</b> {self.sub_path}"))
            except Exception as e:
                QMessageBox.warning(self, tr_pair("Lỗi đọc file", "Read Error"), tr_pair(f"Không thể đọc file: {e}", f"Could not read file: {e}"))

    def start_auto_translation(self):
        from ui.i18n import tr_pair
        # Always translate from the active tab (Table when on Tab 2 after edits/import, Orig when on Tab 1)
        if self.tabs.currentIndex() == 1:
            parsed_orig = self._parse_table_combined() or self._parse_tab_orig()
            if parsed_orig:
                self._sync_orig_editor_from_segments(parsed_orig)
        else:
            parsed_orig = self._parse_tab_orig() or self._parse_table_combined()
        if not parsed_orig:
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair("Không có dữ liệu phụ đề để dịch!", "No subtitle data available to translate!"),
            )
            return

        settings = QSettings("MyStudio", "AI_Music_Player")
        online_provider = str(settings.value("online_provider", "Local Default") or "Local Default").strip()
        api_key = ""
        parent = self.parent()
        if parent and hasattr(parent, 'app_controller'):
            ctrl = parent.app_controller
            online_provider = str(getattr(ctrl, 'online_provider', online_provider) or online_provider).strip()
            api_key = str(getattr(ctrl, 'api_key', '') or '').strip()
        if not api_key:
            api_key = self._resolve_provider_api_key(settings, online_provider)

        app_settings = {
            "use_online_translation": bool(api_key and online_provider != "Local Default"),
            "online_provider": online_provider,
            "api_key": api_key,
            "detected_lang": self.detected_lang,
            "song_title_raw": getattr(parent.app_controller, 'song_title_raw', '') if (parent and hasattr(parent, 'app_controller')) else '',
            "translate_mode": "default",
        }

        self.btn_translate.setEnabled(False)
        self.btn_translate.setText(tr_pair("Đang dịch...", "Translating..."))
        self.progress_bar.show()

        self.trans_worker = TranslationWorker(parsed_orig, app_settings, self)
        self._own_editor_worker(self.trans_worker)
        self.trans_worker.finished_signal.connect(self._on_translation_finished)
        self.trans_worker.error_signal.connect(self._on_translation_error)
        self.trans_worker.start()

    def _on_translation_finished(self, updated_segments):
        if getattr(self, '_workers_closed', False): return
        from ui.i18n import tr_pair
        self.btn_translate.setEnabled(True)
        self.btn_translate.setText(tr_pair("Tự động dịch (AI)", "Auto Translate (AI)"))
        self.progress_bar.hide()

        self._update_combined_table_ui(updated_segments)
        self._sync_orig_editor_from_segments(updated_segments)
        self.tabs.setCurrentIndex(1)

        QMessageBox.information(
            self,
            tr_pair("Dịch Hoàn Tất", "Translation Complete"),
            tr_pair(
                "✅ Đã tự động dịch xong!\nKết quả đã được cập nhật lên Bảng Phụ Đề.\n\nHãy nhấn 'Lưu & Cập Nhật' để hoàn tất.",
                "✅ Auto translation finished!\nResults have been updated in the Subtitle Table.\n\nClick 'Save & Update' to apply changes.",
            ),
        )

    def _on_translation_error(self, err_msg):
        if getattr(self, '_workers_closed', False): return
        from ui.i18n import tr_pair
        self.btn_translate.setEnabled(True)
        self.btn_translate.setText(tr_pair("Tự động dịch (AI)", "Auto Translate (AI)"))
        self.progress_bar.hide()
        QMessageBox.critical(
            self,
            tr_pair("Lỗi Dịch Thuật", "Translation Error"),
            tr_pair(f"Không thể hoàn tất dịch thuật:\n{err_msg}", f"Could not complete translation:\n{err_msg}"),
        )

    def copy_text(self):
        from ui.i18n import tr_pair
        if self.tabs.currentIndex() == 0:
            text = self.editor_orig.toPlainText()
        else:
            lines = []
            lang_tag = self.detected_lang.upper() if self.detected_lang and self.detected_lang != "AUTO" else "JA"
            for r in range(self.table_model.rowCount()):
                st = self.table_model.data(self.table_model.index(r, 0), Qt.DisplayRole) or "0.00"
                et = self.table_model.data(self.table_model.index(r, 1), Qt.DisplayRole) or "0.00"
                orig = self.table_model.data(self.table_model.index(r, 2), Qt.DisplayRole) or ""
                en = self.table_model.data(self.table_model.index(r, 3), Qt.DisplayRole) or ""
                vi = self.table_model.data(self.table_model.index(r, 4), Qt.DisplayRole) or ""
                lines.append(f"[{st} --> {et}]\n{lang_tag}: {orig}\nEN: {en}\nVI: {vi}")
            text = "\n\n".join(lines)

        QApplication.clipboard().setText(text)
        QMessageBox.information(
            self,
            tr_pair("Thông báo", "Copied"),
            tr_pair("📋 Đã copy nội dung tab vào Clipboard!", "📋 Copied current tab content to Clipboard!"),
        )

    def _parse_tab_orig(self) -> list:
        raw_text = self.editor_orig.toPlainText().strip()
        if not raw_text:
            return []

        parsed = []
        for i, line in enumerate(raw_text.splitlines()):
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            match = re.search(r'\[\s*([\d:.,]+)\s*-->\s*([\d:.,]+)\s*\]\s*(.*)', line)
            if match:
                start = _parse_time_str(match.group(1))
                end = _parse_time_str(match.group(2))
                text = match.group(3).strip()
            else:
                start = round(i * 3.0, 2)
                end = round(i * 3.0 + 2.8, 2)
                text = line
            parsed.append({"start": start, "end": end, "text": text, "orig": text})
        return parsed

    def _parse_table_combined(self) -> list:
        try:
            self.table_combined.clearFocus()
        except Exception:
            pass
        parsed = []
        for r in range(self.table_model.rowCount()):
            st_text = self.table_model.data(self.table_model.index(r, 0), Qt.DisplayRole) or ""
            et_text = self.table_model.data(self.table_model.index(r, 1), Qt.DisplayRole) or ""
            orig = self.table_model.data(self.table_model.index(r, 2), Qt.DisplayRole) or ""
            en = self.table_model.data(self.table_model.index(r, 3), Qt.DisplayRole) or ""
            vi = self.table_model.data(self.table_model.index(r, 4), Qt.DisplayRole) or ""
            start = _parse_time_str(st_text) if st_text else 0.0
            end = _parse_time_str(et_text) if et_text else start + 2.8
            if orig or en or vi:
                parsed.append({
                    "start": start,
                    "end": end,
                    "text": orig or en or vi,
                    "orig": orig or en or vi,
                    "en": en,
                    "vi": vi
                })
        return parsed

    def save_subtitle_content(self):
        self.sync_context_from_parent()
        self.sub_path = self._resolve_subtitle_path()
        if hasattr(self, 'table_combined'):
            try:
                self.table_combined.clearSelection()
                self.table_combined.clearFocus()
            except Exception:
                pass
        current_idx = self.tabs.currentIndex()
        if current_idx == 0:
            parsed_data = self._parse_tab_orig()
            if not parsed_data:
                parsed_data = self._parse_table_combined()
        else:
            parsed_data = self._parse_table_combined()
            if not parsed_data:
                parsed_data = self._parse_tab_orig()
        if not parsed_data:
            from ui.i18n import tr_pair
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair("Không có dữ liệu phụ đề để lưu!", "No subtitle data to save!"),
            )
            return
        parent = self.parent()
        subtitle_mgr = None
        media_id = self.media_id
        if parent and hasattr(parent, 'app_controller'):
            subtitle_mgr = getattr(parent.app_controller, 'subtitle_mgr', None)
        if media_id and subtitle_mgr:
            raw = subtitle_mgr.get_raw_data(media_id) or {"media_id": media_id, "segments": []}
            existing_segments = raw.get('segments', [])
            new_segments = []
            for idx, item in enumerate(parsed_data):
                existing = existing_segments[idx] if idx < len(existing_segments) else {}
                seg_dict = dict(existing)
                seg_start = max(0.0, float(item.get('start', 0.0)))
                seg_end = max(seg_start + 0.05, float(item.get('end', seg_start + 0.05)))
                seg_dict["start"] = round(seg_start, 3)
                seg_dict["end"] = round(seg_end, 3)
                new_text = item.get('text') or item.get('orig') or ''
                seg_dict["text"] = new_text
                seg_dict["orig"] = new_text
                if "jp" in seg_dict:
                    seg_dict["jp"] = new_text
                if current_idx == 1 or 'en' in item:
                    seg_dict["en"] = item.get('en', '')
                    seg_dict["vi"] = item.get('vi', '')
                new_segments.append(seg_dict)
            raw['segments'] = new_segments
            raw['language'] = self.detected_lang if self.detected_lang != "auto" else "en"
            try:
                from ui.i18n import tr_pair
                if subtitle_mgr.save_raw_data(media_id, raw) is not True:
                    QMessageBox.warning(
                        self,
                        tr_pair("Không lưu được", "Save Failed"),
                        tr_pair(
                            "Không thể lưu phụ đề. Bản đã lưu trước đó được giữ nguyên; hãy thử lại.",
                            "Could not save subtitles. The previously saved copy was preserved; please try again.",
                        ),
                    )
                    return
                if hasattr(subtitle_mgr, 'cache'):
                    subtitle_mgr.cache.pop(media_id, None)
                if hasattr(subtitle_mgr, 'raw_cache'):
                    subtitle_mgr.raw_cache.pop(media_id, None)
                if parent and hasattr(parent, 'app_controller'):
                    ctrl = parent.app_controller
                    if hasattr(ctrl, '_load_subtitle_to_ui'):
                        if hasattr(ctrl, 'current_subtitle_id'):
                            ctrl.current_subtitle_id = None
                        ctrl._load_subtitle_to_ui(media_id)
                    if hasattr(ctrl, 'sub_layer') and ctrl.sub_layer:
                        if hasattr(parent, 'authoritative_subtitle_position_ms') and callable(getattr(parent, 'authoritative_subtitle_position_ms')):
                            try:
                                ctrl.sub_layer.update_position(int(parent.authoritative_subtitle_position_ms()))
                            except Exception:
                                pass
                        ctrl.sub_layer.update()
                QMessageBox.information(
                    self,
                    tr_pair("Thành công", "Saved"),
                    tr_pair(
                        f"✅ Đã lưu và cập nhật {len(new_segments)} câu phụ đề thành công!",
                        f"✅ Saved and updated {len(new_segments)} subtitle line(s) successfully!",
                    ),
                )
                self.accept()
                return
            except Exception as e:
                from ui.i18n import tr_pair
                QMessageBox.warning(
                    self,
                    tr_pair("Không lưu được", "Save Failed"),
                    tr_pair(f"Không thể lưu phụ đề: {e}", f"Could not save subtitles: {e}"),
                )
                return
        if self.sub_path:
            from ui.i18n import tr_pair
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.sub_path)), exist_ok=True)
                if self.sub_path.endswith('.json'):
                    json_data = {"media_id": media_id or "default", "language": self.detected_lang, "segments": parsed_data}
                    from core.subtitle_persistence import atomic_bytes
                    atomic_bytes(self.sub_path, json.dumps(json_data, ensure_ascii=False, indent=2).encode('utf-8'))
                else:
                    from core.subtitle_persistence import atomic_bytes
                    atomic_bytes(self.sub_path, self.editor_orig.toPlainText().encode('utf-8'))
                QMessageBox.information(
                    self,
                    tr_pair("Thành công", "Saved"),
                    tr_pair("✅ Đã ghi file phụ đề thành công!", "✅ Subtitle file saved successfully!"),
                )
                self.accept()
            except Exception as e:
                QMessageBox.critical(
                    self,
                    tr_pair("Lỗi ghi file", "Write Error"),
                    tr_pair(f"Không thể lưu file: {e}", f"Could not save file: {e}"),
                )

    def show_above_widget(self, target_widget=None):
        self.sync_context_from_parent()
        self.on_reload_clicked()
        top_window = target_widget.window() if target_widget else None
        if top_window:
            geo = top_window.geometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + (geo.height() - self.height()) // 2
        else:
            scr = QApplication.primaryScreen()
            if scr is not None:
                screen = scr.geometry()
                x = screen.x() + (screen.width() - self.width()) // 2
                y = screen.y() + (screen.height() - self.height()) // 2
            else:
                x, y = 120, 120
        self.move(x, y)
        self.exec()

    @staticmethod
    def _resolve_provider_api_key(settings, online_provider: str) -> str:
        prov_l = str(online_provider or "Local Default").strip().lower()
        if "gemini" in prov_l:
            key_name = "gemini_key"
        elif "openai" in prov_l or "gpt" in prov_l:
            key_name = "openai_key"
        elif "claude" in prov_l or "anthropic" in prov_l:
            key_name = "claude_key"
        else:
            return ""
        specific = str(settings.value(key_name, "") or "").strip()
        if specific:
            return specific
        return str(settings.value("api_key", "") or "").strip()

    def align_whisper_with_reference(self):
        from ui.i18n import tr_pair
        whisper_lines = self._parse_tab_orig()
        if not whisper_lines:
            QMessageBox.warning(
                self,
                tr_pair("Cảnh báo", "Warning"),
                tr_pair("Tab Phụ Đề Gốc đang rỗng!", "Original Subtitles tab is empty!"),
            )
            return

        default_ref = getattr(self, "reference_lyric", "") or ""
        ref_text, ok = QInputDialog.getMultiLineText(
            self,
            tr_pair("✨ Khớp & Sửa Lời Chuẩn", "✨ Align & Fix Lyrics"),
            tr_pair("Dán Lời Bài Hát Chuẩn vào đây:", "Paste official reference lyrics here:"),
            default_ref
        )
        if not ok or not ref_text.strip():
            return

        settings = QSettings("MyStudio", "AI_Music_Player")
        provider = str(settings.value("online_provider", "Local Default") or "Local Default").strip()
        api_key = self._resolve_provider_api_key(settings, provider)
        # Instant offline/local DP lyric snapping works with ZERO API key!
        if provider == "Local Default" or not api_key:
            from pipeline.lyric_reference_snap import snap_asr_cues_to_reference
            snapped, snap_rep = snap_asr_cues_to_reference(
                whisper_lines,
                ref_text,
                lang=self.detected_lang if self.detected_lang != "auto" else "",
            )
            lines_output = [
                f"[{seg['start']:.2f} --> {seg['end']:.2f}] {seg['text']}"
                for seg in snapped
            ]
            self.editor_orig.setPlainText("\n".join(lines_output))
            # Keep Table tab in sync with updated orig text while preserving existing EN/VI translations
            table_segs = self._parse_table_combined()
            if len(table_segs) == len(snapped):
                merged_table = []
                for idx_s, seg in enumerate(snapped):
                    row_d = dict(table_segs[idx_s])
                    row_d["text"] = seg["text"]
                    row_d["orig"] = seg["text"]
                    merged_table.append(row_d)
                self._update_combined_table_ui(merged_table)
            QMessageBox.information(
                self,
                tr_pair("✅ Hoàn tất (Local)", "✅ Completed (Local)"),
                tr_pair(
                    f"Đã khớp chuẩn {snap_rep.get('snapped_cues', 0)}/{len(snapped)} dòng theo Lời Chuẩn (giữ nguyên 100% mốc giờ)!",
                    f"Aligned {snap_rep.get('snapped_cues', 0)}/{len(snapped)} line(s) to reference lyrics (100% original timestamps preserved)!",
                ),
            )
            return

        self.btn_align.setEnabled(False)
        self.btn_align.setText(tr_pair("Đang khớp lời...", "Aligning..."))
        self.progress_bar.show()

        self.align_worker = AlignWorker(whisper_lines, ref_text, provider, api_key, self)
        self._own_editor_worker(self.align_worker)
        self.align_worker.finished_signal.connect(self._on_align_finished)
        self.align_worker.error_signal.connect(self._on_align_error)
        self.align_worker.start()

    def _on_align_finished(self, lines_output, count_updated):
        if getattr(self, '_workers_closed', False): return
        from ui.i18n import tr_pair
        self.btn_align.setEnabled(True)
        self.btn_align.setText(tr_pair("Khớp & Sửa Lời Chuẩn", "Align & Fix Lyrics"))
        self.progress_bar.hide()
        self.editor_orig.setPlainText("\n".join(lines_output))
        parsed_new = self._parse_tab_orig()
        table_segs = self._parse_table_combined()
        if parsed_new and len(table_segs) == len(parsed_new):
            merged_table = []
            for idx_s, seg in enumerate(parsed_new):
                row_d = dict(table_segs[idx_s])
                row_d["text"] = seg["text"]
                row_d["orig"] = seg["text"]
                merged_table.append(row_d)
            self._update_combined_table_ui(merged_table)
        QMessageBox.information(
            self,
            tr_pair("✅ Hoàn tất", "✅ Completed"),
            tr_pair(
                f"Đã sửa {count_updated}/{len(lines_output)} dòng theo Lời Chuẩn!",
                f"Updated {count_updated}/{len(lines_output)} line(s) from reference lyrics!",
            ),
        )

    def _on_align_error(self, err_msg):
        if getattr(self, '_workers_closed', False): return
        from ui.i18n import tr_pair
        self.btn_align.setEnabled(True)
        self.btn_align.setText(tr_pair("Khớp & Sửa Lời Chuẩn", "Align & Fix Lyrics"))
        self.progress_bar.hide()
        QMessageBox.critical(
            self,
            tr_pair("❌ Lỗi Align Lyrics", "❌ Align Lyrics Error"),
            tr_pair(f"Không thể xử lý:\n{err_msg}", f"Could not process:\n{err_msg}"),
        )
