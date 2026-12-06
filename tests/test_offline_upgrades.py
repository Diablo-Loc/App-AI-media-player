"""Comprehensive unit & integration tests for BoTube v6.2 Offline fixes & UX upgrades."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from core.cache_manager import cleanup_safe_cache, format_bytes_human, inspect_storage_cache
from core.media_library import MediaMetadata
from tools.ui_preview import isolated_window, pump
from ui.i18n import set_language
from ui.library_grid_view import library_grid
from ui.playback_bar import OfflineSeekSlider


def _has_vietnamese_diacritics(text: str) -> bool:
    vi_chars = (
        "ăâđêôơưĂÂĐÊÔƠƯ"
        "áàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩị"
        "óòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"
    )
    return any(ch in vi_chars for ch in str(text or ""))


class CacheManagerUnitTests(unittest.TestCase):
    def test_inspect_and_smart_clean_preserve_user_data_and_referenced_thumbs(self):
        with tempfile.TemporaryDirectory(prefix="botube-cache-") as td:
            root = Path(td)
            (root / "thumbnails").mkdir()
            (root / "temp").mkdir()
            (root / "audio-playback-cache").mkdir()
            (root / "subtitles").mkdir()
            (root / "youtube_online_subs").mkdir()

            # Referenced thumbnail + orphan thumbnail
            (root / "thumbnails" / "keep_song.jpg").write_bytes(b"A" * 4096)
            (root / "thumbnails" / "orphan_deleted.jpg").write_bytes(b"B" * 8192)
            # Library index referencing keep_song.jpg
            (root / "library_cache.json").write_text(
                json.dumps({"id1": {"thumbnail": "storage/thumbnails/keep_song.jpg"}}),
                encoding="utf-8",
            )
            # Temp files + legacy 0-byte db
            (root / "temp" / "partial.tmp").write_bytes(b"C" * 2048)
            (root / "audio-playback-cache" / "old.pcm").write_bytes(b"D" * 1024)
            (root / "media_library.db").write_bytes(b"")
            # Protected user data (MUST NEVER BE DELETED!)
            (root / "subtitles" / "song.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            (root / "user_collections.json").write_text('{"favorites": ["id1"]}', encoding="utf-8")
            (root / "lrclib-cache.json").write_text('{"k": "v"}', encoding="utf-8")

            rep = inspect_storage_cache(root)
            self.assertEqual(rep.thumbnails_total_files, 2)
            self.assertEqual(rep.thumbnails_orphan_files, 1)
            self.assertEqual(rep.thumbnails_orphan_bytes, 8192)
            self.assertEqual(rep.temp_files, 3)  # partial.tmp + old.pcm + 0-byte media_library.db
            self.assertEqual(rep.cleanable_files, 4)
            self.assertEqual(format_bytes_human(1536), "1.5 KB")

            res = cleanup_safe_cache(root, include_all_thumbnails=False)
            self.assertEqual(res.removed_files, 4)
            self.assertEqual(res.freed_bytes, 8192 + 2048 + 1024)
            # Referenced thumb & all user data strictly intact!
            self.assertTrue((root / "thumbnails" / "keep_song.jpg").is_file())
            self.assertFalse((root / "thumbnails" / "orphan_deleted.jpg").is_file())
            self.assertFalse((root / "temp" / "partial.tmp").exists())
            self.assertFalse((root / "media_library.db").exists())
            self.assertTrue((root / "subtitles" / "song.srt").is_file())
            self.assertTrue((root / "user_collections.json").is_file())
            self.assertTrue((root / "lrclib-cache.json").is_file())
            self.assertEqual(res.after.cleanable_files, 0)


class OfflineUpgradesIntegrationTests(unittest.TestCase):
    def test_repeat_3_modes_endofmedia_speed_seek_slider_hotkeys_drag_drop_sort_filter_and_cache_ui(self):
        with isolated_window() as (w, root):
            bar = w.playback_bar
            items = [
                MediaMetadata(id="m1", path=str(root / "zeta.mp4"), title="Zeta MV", artist="A", duration=240.0, mtime=100.0),
                MediaMetadata(id="m2", path=str(root / "alpha.flac"), title="Alpha Hi-Fi", artist="B", duration=180.0, mtime=300.0),
                MediaMetadata(id="m3", path=str(root / "beta.mp3"), title="Beta Acoustic", artist="C", duration=320.0, mtime=200.0),
            ]
            for it in items:
                Path(it.path).write_bytes(b"fake")

            # 1. Clean tooltip spelling & OfflineSeekSlider click-to-seek + wheel guard
            self.assertIn("Thông tin chi tiết", bar.btn_info.toolTip())
            self.assertIsInstance(bar.time_slider, OfflineSeekSlider)
            bar.time_slider.resize(200, 20)
            bar.time_slider.setRange(0, 100000)
            seeks = []
            bar.seek_requested.connect(seeks.append)
            press_ev = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(100.0, 10.0),
                QPointF(100.0, 10.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            rel_ev = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(100.0, 10.0),
                QPointF(100.0, 10.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.time_slider.mousePressEvent(press_ev)
            bar.time_slider.mouseReleaseEvent(rel_ev)
            self.assertTrue(45000 <= bar.time_slider.value() <= 55000)
            self.assertTrue(len(seeks) >= 1)

            before_wheel = bar.time_slider.value()
            wev = QWheelEvent(
                QPointF(50, 10),
                QPointF(50, 10),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            bar.time_slider.wheelEvent(wev)
            self.assertEqual(bar.time_slider.value(), before_wheel)

            # 2. 3-mode Repeat cycle (off -> all -> one -> off) & EndOfMedia behavior
            w.set_repeat_mode("off", persist=False)
            self.assertEqual(w._repeat_mode, "off")
            bar.btn_repeat.click()
            self.assertEqual(w._repeat_mode, "all")
            self.assertEqual(bar.btn_repeat.property("iconName"), "repeat")
            bar.btn_repeat.click()
            self.assertEqual(w._repeat_mode, "one")
            self.assertEqual(bar.btn_repeat.property("iconName"), "repeat-1")
            self.assertEqual(w.foryou_page.btn_repeat.property("iconName"), "repeat-1")

            # EndOfMedia under repeat='one' replays current track instead of skipping
            w.active_playlist = list(items)
            w.current_media_item = items[2]
            w._track_switch_guard_until = 0.0
            with patch.object(w.media_player.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
                 patch.object(w, "_replay_current_media_item") as mock_replay, \
                 patch.object(w, "play_next") as mock_next:
                w.handle_media_status(QMediaPlayer.MediaStatus.EndOfMedia)
                mock_replay.assert_called_once()
                mock_next.assert_not_called()

            # EndOfMedia at last track under repeat='off' stops instead of wrapping
            bar.btn_repeat.click()
            self.assertEqual(w._repeat_mode, "off")
            with patch.object(w.media_player.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
                 patch.object(w, "play_next") as mock_next:
                w.handle_media_status(QMediaPlayer.MediaStatus.EndOfMedia)
                mock_next.assert_not_called()

            # EndOfMedia at last track under repeat='all' advances (wraps to 0)
            w.set_repeat_mode("all", persist=False)
            with patch.object(w.media_player.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
                 patch.object(w, "play_next") as mock_next:
                w.handle_media_status(QMediaPlayer.MediaStatus.EndOfMedia)
                mock_next.assert_called_once()

            # 3. Offline playback speed still works programmatically/from Subtitle Settings,
            # while the redundant 1x pill button is kept off the music PlaybackBar.
            self.assertFalse(hasattr(bar, "btn_speed"))
            w.change_playback_speed(1.5)
            self.assertAlmostEqual(w._offline_playback_rate, 1.5, places=2)
            w.change_playback_speed(1.0)
            self.assertAlmostEqual(w._offline_playback_rate, 1.0, places=2)

            # 4. Spacebar & Offline hotkeys (K/J/L/M/0-9) + text input guards
            w.content_stack.setCurrentIndex(0)
            with patch.object(QApplication, "focusWidget", return_value=w.search_input), \
                 patch.object(w, "toggle_play_pause") as mock_pp:
                w._spacebar_toggle_play_pause()
                mock_pp.assert_not_called()
                ev_k = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_K, Qt.KeyboardModifier.NoModifier, "k")
                w.keyPressEvent(ev_k)
                mock_pp.assert_not_called()

            with patch.object(QApplication, "focusWidget", return_value=None), \
                 patch.object(w, "toggle_play_pause") as mock_pp, \
                 patch.object(w, "seek_relative") as mock_sr, \
                 patch.object(w.media_player.player, "duration", return_value=100000), \
                 patch.object(w.media_player.player, "setPosition") as mock_pos:
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_K, Qt.KeyboardModifier.NoModifier, "k"))
                mock_pp.assert_called_once()
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"))
                mock_sr.assert_called_with(-10000)
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier, "l"))
                mock_sr.assert_called_with(10000)
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_M, Qt.KeyboardModifier.NoModifier, "m"))
                self.assertTrue(w.audio_output.isMuted())
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_M, Qt.KeyboardModifier.NoModifier, "m"))
                self.assertFalse(w.audio_output.isMuted())
                w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_5, Qt.KeyboardModifier.NoModifier, "5"))
                mock_pos.assert_called_with(50000)

            # 5. Library Sort & Media-Type filter
            grid = library_grid(w, w.library_page)
            grid.load(items)
            grid.set_view_filters(media_type="audio")
            self.assertEqual([it.id for it in grid.visible], ["m2", "m3"])
            grid.set_view_filters(media_type="video")
            self.assertEqual([it.id for it in grid.visible], ["m1"])
            grid.set_view_filters(media_type="all", sort_mode="name_asc")
            self.assertEqual([it.id for it in grid.visible], ["m2", "m3", "m1"])
            grid.set_view_filters(sort_mode="duration_desc")
            self.assertEqual([it.id for it in grid.visible], ["m3", "m1", "m2"])
            grid.set_view_filters(sort_mode="newest")
            self.assertEqual([it.id for it in grid.visible], ["m2", "m3", "m1"])

            # 6. Drag & Drop media file playback + unsupported file rejection
            bad_file = root / "notes.txt"
            bad_file.write_text("hello", encoding="utf-8")
            mime_bad = QMimeData()
            mime_bad.setUrls([QUrl.fromLocalFile(str(bad_file))])
            drag_bad = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime_bad, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            w.dragEnterEvent(drag_bad)
            self.assertFalse(drag_bad.isAccepted())

            mime_ok = QMimeData()
            mime_ok.setUrls([QUrl.fromLocalFile(items[1].path)])
            drag_ok = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime_ok, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            w.dragEnterEvent(drag_ok)
            self.assertTrue(drag_ok.isAccepted())
            drop_ok = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime_ok, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            with patch.object(w, "on_media_clicked") as mock_play:
                w.dropEvent(drop_ok)
                mock_play.assert_called_once()
                self.assertEqual(Path(mock_play.call_args.args[0].path).name, "alpha.flac")

            # 7. Settings Studio Cache Card geometry (zero overlap!) + Toolbar/PlaybackBar 100% EN i18n
            studio = getattr(w.audio_effects, "settings_studio", None)
            self.assertIsNotNone(studio)
            self.assertTrue(hasattr(studio, "cache_card"))
            self.assertTrue(hasattr(studio, "btn_clean_cache"))
            settings_row = w.sidebar.row_for_page("settings")
            w.sidebar.setCurrentRow(settings_row)
            w.handle_sidebar_click(w.sidebar.item(settings_row))
            w.resize(1280, 800)
            w.show()
            pump(60)
            card_widgets = [
                studio.cards_layout.itemAt(i).widget()
                for i in range(studio.cards_layout.count())
                if studio.cards_layout.itemAt(i).widget() is not None
                and not studio.cards_layout.itemAt(i).widget().isHidden()
            ]
            self.assertGreaterEqual(len(card_widgets), 7)
            for idx in range(len(card_widgets) - 1):
                c_cur, c_nxt = card_widgets[idx], card_widgets[idx + 1]
                self.assertLessEqual(
                    c_cur.y() + c_cur.height(),
                    c_nxt.y(),
                    f"Settings card {idx} overlaps card {idx + 1}: {c_cur.geometry()} vs {c_nxt.geometry()}",
                )
            set_language("en")
            try:
                pump(30)
                self.assertEqual(studio.btn_clean_cache.text(), "Smart Clean Cache")
                self.assertFalse(_has_vietnamese_diacritics(studio.lbl_cache_status.text()))
                self.assertEqual(w.combo_lib_type.itemText(0), "All")
                self.assertEqual(w.combo_lib_sort.itemText(0), "Default")
                self.assertFalse(_has_vietnamese_diacritics(bar.btn_repeat.toolTip()))
            finally:
                set_language("vi")

    def test_overlay_ai_progress_bar_zero_layout_shift_and_auto_collapse_hover_sidebar(self):
        with isolated_window() as (w, _root):
            w.resize(1200, 800)
            w.showNormal()
            pump(120)

            # --- PART 1: AIProgressBar floats flush above PlaybackBar with 0px layout shift ---
            self.assertEqual(w.root_layout.indexOf(w.ai_progress_bar), -1)
            self.assertIs(w.ai_progress_bar.parentWidget(), w.central_widget)
            self.assertTrue(w.ai_progress_bar.isHidden())

            pb_geo_idle = w.playback_bar.geometry()
            main_geo_idle = w.main_area.geometry()
            w.sync_subtitle_margin()
            sub_margin_idle = w.sub_layer._current_margin

            w.ai_progress_bar.start_job("🤖 Đang xử lý AI phụ đề...")
            pump(250)
            self.assertTrue(w.ai_progress_bar.isVisible())
            self.assertEqual(w.playback_bar.geometry(), pb_geo_idle)
            self.assertEqual(w.main_area.geometry(), main_geo_idle)
            self.assertLessEqual(w.ai_progress_bar.width(), w.central_widget.width())
            pb_top_global = w.playback_bar.mapToGlobal(QPoint(0, 0)).y()
            self.assertEqual(w.ai_progress_bar.y() + w.ai_progress_bar.height(), pb_top_global)
            pb_global_rect = w.playback_bar.rect().translated(w.playback_bar.mapToGlobal(QPoint(0, 0)))
            self.assertFalse(w.ai_progress_bar.geometry().intersects(pb_global_rect))
            w.sync_subtitle_margin()
            self.assertEqual(w.sub_layer._current_margin, sub_margin_idle + w.ai_progress_bar.height())

            # Resizing window keeps overlay centered & flush above PlaybackBar without overlap
            w.resize(1020, 740)
            pump(60)
            self.assertLessEqual(w.ai_progress_bar.width(), w.central_widget.width())
            pb_top_global_resized = w.playback_bar.mapToGlobal(QPoint(0, 0)).y()
            self.assertEqual(w.ai_progress_bar.y() + w.ai_progress_bar.height(), pb_top_global_resized)

            # Finishing job smoothly slides overlay back down and hides cleanly
            w.ai_progress_bar.finish_job("✨ Hoàn tất (12 câu)", hide_delay_ms=500)
            pump(800)
            self.assertTrue(w.ai_progress_bar.isHidden())
            w.sync_subtitle_margin()
            self.assertEqual(w.sub_layer._current_margin, sub_margin_idle)

            # --- PART 2: Auto-collapse slim BoTube sidebar + hover overlay (0px push) + pin button ---
            self.assertFalse(w._nav_pinned)
            self.assertFalse(w._nav_expanded)
            self.assertEqual(w.sidebar_container.width(), 70)
            self.assertEqual(w._sidebar_rail_slot.width(), 70)
            self.assertTrue(w.brand_label.isHidden())
            self.assertFalse(bool(w.btn_menu.property("pinned")))

            grid_geo_before = w.grid_main_page.geometry()
            sidebar_y_before = w.sidebar.y()

            # Hover expand slides overlay to 160px over content without moving grid_main_page or sidebar icons vertically
            w._set_nav_hover_expanded(True, animate=True)
            pump(260)
            self.assertEqual(w.sidebar_container.width(), 160)
            self.assertFalse(w.brand_label.isHidden())
            self.assertTrue(bool(w.sidebar_container.property("overlayExpanded")))
            self.assertEqual(w._sidebar_rail_slot.width(), 70)
            self.assertEqual(w.grid_main_page.geometry(), grid_geo_before)
            self.assertEqual(w.sidebar.y(), sidebar_y_before)

            # Selecting a page while unpinned automatically collapses sidebar back to 70px
            lib_row = w.sidebar.row_for_page("library")
            w.sidebar.setCurrentRow(lib_row)
            w.handle_sidebar_click(w.sidebar.item(lib_row))
            pump(260)
            self.assertEqual(w.sidebar_container.width(), 70)
            self.assertTrue(w.brand_label.isHidden())
            self.assertEqual(w.grid_main_page.geometry(), grid_geo_before)

            # Clicking ☰ pins sidebar open at 160px (docked) and persists across page clicks
            w.btn_menu.click()
            pump(260)
            self.assertTrue(w._nav_pinned)
            self.assertEqual(w.sidebar_container.width(), 160)
            self.assertEqual(w._sidebar_rail_slot.width(), 160)
            self.assertTrue(bool(w.btn_menu.property("pinned")))
            self.assertFalse(w.brand_label.isHidden())
            home_row = w.sidebar.row_for_page("home")
            w.sidebar.setCurrentRow(home_row)
            w.handle_sidebar_click(w.sidebar.item(home_row))
            pump(120)
            self.assertEqual(w.sidebar_container.width(), 160)

            # Clicking ☰ again unpins & collapses cleanly back to 70px
            w.btn_menu.click()
            pump(260)
            self.assertFalse(w._nav_pinned)
            self.assertEqual(w.sidebar_container.width(), 70)
            self.assertEqual(w._sidebar_rail_slot.width(), 70)
            self.assertFalse(bool(w.btn_menu.property("pinned")))
            self.assertTrue(w.brand_label.isHidden())

            # Switching to YouTube Online hides both sidebar_container and its 70px slot (0px blank left gap)
            yt_row = w.sidebar.row_for_page("youtube_online")
            w.sidebar.setCurrentRow(yt_row)
            w.handle_sidebar_click(w.sidebar.item(yt_row))
            pump(80)
            self.assertTrue(w.sidebar_container.isHidden())
            self.assertTrue(w._sidebar_rail_slot.isHidden())

            # Notice overlay on YouTube tab (where PlaybackBar is hidden) anchors cleanly at bottom edge
            w.ai_progress_bar.show_notice("⬇ Đã chuyển sang Tải về", hide_delay_ms=600)
            pump(250)
            self.assertTrue(w.ai_progress_bar.isVisible())
            cw_bottom_global = w.central_widget.mapToGlobal(QPoint(0, w.central_widget.height())).y()
            self.assertEqual(w.ai_progress_bar.y() + w.ai_progress_bar.height(), cw_bottom_global)
            w.ai_progress_bar.reset_idle()

            # Returning to Home restores both sidebar_container and its 70px slot cleanly
            w.sidebar.setCurrentRow(home_row)
            w.handle_sidebar_click(w.sidebar.item(home_row))
            pump(80)
            self.assertFalse(w.sidebar_container.isHidden())
            self.assertFalse(w._sidebar_rail_slot.isHidden())
            self.assertEqual(w.sidebar_container.width(), 70)


if __name__ == "__main__":
    unittest.main()
