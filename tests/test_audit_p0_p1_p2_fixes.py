"""Focused regression suite covering all P0 + P1 + P2 audit fixes across BoTube."""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from core.app_updater import ReleaseInfo, download_installer_atomic
from core.audio_stream_engine import AudioStreamEngine
from core.media_library import MediaMetadata
from core.youtube_online_client import YouTubeOnlineClient
from download_core.yt_dlp import ensure_ytdlp_exists
from tools.ui_preview import APPLICATION, isolated_window, pump
from ui.ai_progress_bar import AIProgressBar
from ui.playback_bar import PlaybackBar


class AIProgressBarReliabilityTests(unittest.TestCase):
    def test_hide_mid_collapse_does_not_resurrect_idle_bar(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1280, 760)
            pump(60)
            bar = w.ai_progress_bar

            bar.start_job("🎧 Đang tách âm...")
            pump(40)
            self.assertFalse(bar.isHidden())

            # Begin collapse animation, then hide parent window (simulating minimize/tray)
            bar.collapse_overlay(animate=True)
            bar._state = "idle"
            w.hide()
            pump(30)
            w.show()
            pump(60)
            self.assertTrue(bar.isHidden())

    def test_fail_and_finish_progress_widget_visibility_and_elide(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1200, 720)
            pump(60)
            bar = w.ai_progress_bar

            long_msg = "📝 Đang nhận diện lời bài hát rất dài " + ("abc " * 40)
            bar.start_job(long_msg)
            pump(50)
            self.assertEqual(bar.lbl_status.toolTip(), long_msg)
            self.assertFalse(bar.progress_bar.isHidden())
            self.assertFalse(bar.lbl_percent.isHidden())

            bar.fail_job("❌ Lỗi lưu phụ đề", hide_delay_ms=5000)
            self.assertTrue(bar.progress_bar.isHidden())
            self.assertTrue(bar.lbl_percent.isHidden())

            bar.finish_job("✅ Hoàn tất", hide_delay_ms=5000)
            self.assertFalse(bar.progress_bar.isHidden())
            self.assertFalse(bar.lbl_percent.isHidden())
            self.assertEqual(bar.progress_bar.value(), 100)
            bar.reset_idle()

    def test_consecutive_notices_update_and_never_clobber_running_job(self):
        from control.app_controller import AppController

        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            pump(40)
            ctrl = AppController.__new__(AppController)
            ctrl.window = w
            bar = w.ai_progress_bar

            ctrl._show_status("Notice 1")
            self.assertEqual(bar._state, "notice")
            self.assertIn("Notice 1", bar.lbl_status.toolTip())

            # Second notice while first is visible MUST replace instead of being dropped!
            ctrl._show_status("Notice 2")
            self.assertIn("Notice 2", bar.lbl_status.toolTip())

            # Active AI running job MUST NOT be overwritten by a plain status notice
            bar.start_job("🧠 Running Whisper...")
            ctrl._show_status("Unrelated toast")
            self.assertEqual(bar._state, "running")
            self.assertIn("Whisper", bar.lbl_status.toolTip())

            # _on_ai_done save failure MUST call fail_job instead of leaving bar stuck running
            ctrl.current_media_id = "m1"
            ctrl.current_media_item = None
            ctrl.subtitle_mgr = MagicMock()
            ctrl.subtitle_mgr.save_segments.side_effect = OSError("disk full")
            ctrl._on_ai_done("m1", [{"start": 0, "end": 1, "text": "hi"}])
            self.assertEqual(bar._state, "error")
            self.assertFalse(bar._running)

            # MainWindow._show_status must NOT overwrite finish_job/fail_job states
            bar.finish_job("✨ Phụ đề sẵn sàng", hide_delay_ms=5000)
            w._show_status("Unrelated toast after finish")
            self.assertEqual(bar._state, "success")

            # hide_controls() -> playback_bar re-shown via sidebar click auto-restores active AI bar
            bar.start_job("🎧 Running across controls toggle")
            pump(40)
            w.hide_controls()
            self.assertTrue(bar.isHidden())
            self.assertTrue(bar._hidden_by_controls)
            w.handle_sidebar_click(w.sidebar.item(w.sidebar.row_for_page("home")))
            pump(40)
            self.assertFalse(bar.isHidden())
            self.assertFalse(bar._hidden_by_controls)

            # Watchdog self-heals if active bar is unexpectedly hidden while host is visible
            bar.hide()
            bar._tick_elapsed()
            self.assertFalse(bar.isHidden())
            bar.reset_idle()


class OfflineShellAndDialogRegressionTests(unittest.TestCase):
    def test_mute_volume_sync_fullscreen_escape_and_foryou_geometry_once(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1240, 760)
            pump(80)

            # P0-10: Raising volume while muted unmutes cleanly
            w._offline_user_muted = True
            w.media_player.audio_output.setMuted(True)
            w.update_volume_from_popup(65)
            self.assertFalse(w._offline_user_muted)
            self.assertFalse(w.media_player.audio_output.isMuted())

            # P0-1: Fullscreen preserves/restores video mode & never traps idle large mode
            w.manage_video_state("large")
            pump(40)
            w.toggle_fullscreen()
            pump(40)
            self.assertTrue(w.isFullScreen())
            w.toggle_fullscreen()
            pump(40)
            self.assertFalse(w.isFullScreen())
            # Clicking panel exits large mode even when stopped
            w.manage_video_state("large")
            pump(40)
            w.handle_panel_click()
            pump(40)
            self.assertNotEqual(w.video_mode, "large")

            # P0-2: Leaving For You clears _normal_geometry so later tab switches don't hijack window size
            w._normal_geometry = QRect(40, 40, 1000, 620)
            w._normal_window_state = Qt.WindowState.WindowNoState
            w.handle_sidebar_click(w.sidebar.item(w.sidebar.row_for_page("for_you")))
            pump(60)
            w.handle_sidebar_click(w.sidebar.item(w.sidebar.row_for_page("library")))
            pump(60)
            self.assertIsNone(w._normal_geometry)

    def test_playback_bar_html_escape_and_hour_formatting(self):
        bar = PlaybackBar()
        self.addCleanup(bar.deleteLater)
        self.addCleanup(bar.cleanup)

        bar.set_media_info("<script>alert(1)</script> & Rock", "A < B")
        rendered = bar.lbl_song_info.text()
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("&amp;", rendered)

        self.assertEqual(bar.format_time(3661_000), "1:01:01")
        self.assertEqual(bar.format_time(125_000), "02:05")

    def test_download_settings_preserve_appearance_and_null_artist_search_safe(self):
        from ui.pages.settings_dialog import SettingMenu

        with tempfile.TemporaryDirectory(prefix="botube-dl-cfg-") as td:
            cfg = Path(td) / "setting.json"
            cfg.write_text(
                json.dumps({"appearance": {"font_size": 34, "accent": "#77E0BE"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            host = QWidget()
            host.settings_file = str(cfg)
            self.addCleanup(host.deleteLater)
            # Stale in-memory dict simulates appearance edited elsewhere during session
            stale_settings = {"appearance": {"font_size": 12}, "download": {}}
            menu = SettingMenu(host, stale_settings)
            self.addCleanup(menu.deleteLater)
            menu.save_settings()
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved["appearance"]["font_size"], 34)
            self.assertIn("download", saved)

        # P0-8: Collections & History search with artist=None never crashes
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            item = MediaMetadata(
                id="null_art_1",
                title="Solo Piano",
                artist=None,  # type: ignore[arg-type]
                path="C:/nonexistent/solo.mp3",
                duration=180.0,
            )
            w.collections_page._full_tracks = [item]
            w.collections_page.search_input.setText("solo")
            w.collections_page._apply_track_filter()
            self.assertEqual(len(w.collections_page._viewport.items), 1)

    def test_subtitle_tools_single_ctrl_s_and_batch_shift_unpack(self):
        from ui.subs_ui.lyric_settings_dialog import SubtitleToolsDialog

        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            dlg = SubtitleToolsDialog("C:/nonexistent/<b>Song</b>.mp4", "m_test", parent=w)
            self.addCleanup(dlg.deleteLater)
            self.addCleanup(dlg.close)

            # Exactly one Ctrl+S shortcut (no ambiguous button shortcut duplicate)
            ctrl_s = QKeySequence("Ctrl+S")
            qshortcuts = [s for s in dlg.findChildren(QShortcut) if s.key() == ctrl_s]
            btn_shortcuts = [b for b in dlg.findChildren(QPushButton) if b.shortcut() == ctrl_s]
            self.assertEqual(len(qshortcuts), 1)
            self.assertEqual(len(btn_shortcuts), 0)

            # Batch shift unpacks (val, ok) cleanly
            dlg.table_model.set_segments([{"start": 1.0, "end": 2.0, "text": "Hello", "text_en": "", "text_vi": ""}])
            with patch("ui.subs_ui.subtitle_dialog_logic.QInputDialog.getDouble", return_value=(0.5, True)):
                dlg._action_batch_shift()
            self.assertAlmostEqual(dlg.table_model._segments[0]["start"], 1.5, places=2)
            self.assertAlmostEqual(dlg.table_model._segments[0]["end"], 2.5, places=2)

    def test_settings_studio_syncs_immediately_on_reset(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            studio = w.audio_effects.settings_studio
            studio.compute_device_combo.setCurrentIndex(studio.compute_device_combo.findData("cuda"))
            pump(20)
            with patch("ui.pages.settings.QMessageBox.question", return_value=QMessageBox.Yes), \
                 patch("ui.pages.settings.QMessageBox.information"):
                w.settings_page.reset_to_defaults()
            pump(20)
            self.assertEqual(studio.compute_device_combo.currentData(), "cpu")


class CoreYouTubeAudioUpdaterRegressionTests(unittest.TestCase):
    def test_youtube_shutdown_from_fullscreen_and_clear_home_cache(self):
        client = YouTubeOnlineClient()
        self.addCleanup(client.close)
        client._cache_set("home:all:vi", [{"id": "1"}])
        client._cache_set("home_page:all:vi:guest", {"items": []})
        client._cache_set("watch:abc", {"id": "abc"})
        client.clear_home_cache()
        self.assertIsNone(client._cache_get("home:all:vi", 60))
        self.assertIsNone(client._cache_get("home_page:all:vi:guest", 60))
        self.assertIsNotNone(client._cache_get("watch:abc", 60))

        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            yt = w.youtube_online_page
            yt._is_fullscreen_stage = True
            # Must not raise AttributeError when shutting down while fullscreen stage is active
            yt.shutdown()
            self.assertFalse(yt._is_fullscreen_stage)

    def test_audio_engine_zero_byte_prebuffer_sets_error_and_portaudio_guard(self):
        eng = AudioStreamEngine()
        eng._playing = True
        eng._paused = False
        eng._op_id = 7
        fake_stream = MagicMock()
        fake_proc = MagicMock()
        fake_proc.stdout = io.BytesIO(b"")
        fake_proc.poll.return_value = 1
        fake_proc.wait.return_value = 1
        cancel_ev = threading.Event()

        eng._writer_loop(
            7, fake_stream, fake_proc, 48000, "float32", cancel_ev, threading.Lock(), [False]
        )
        self.assertTrue(eng.has_stream_error())
        self.assertIn("0 audio bytes", eng.consume_stream_error())

        # PortAudio global guard skips _terminate when a sibling live engine is actively streaming
        eng_a = AudioStreamEngine()
        eng_b = AudioStreamEngine()
        eng_b._active_stream = object()
        calls = []

        class _FakeSD:
            @staticmethod
            def _terminate():
                calls.append("term")

            @staticmethod
            def _initialize():
                calls.append("init")

        ran = eng_a._reinit_portaudio_global(_FakeSD, stop_others=False)
        self.assertFalse(ran)
        self.assertEqual(calls, [])
        eng_b._active_stream = None

    def test_updater_single_byte_chunks_and_ytdlp_verified_ssl(self):
        with tempfile.TemporaryDirectory(prefix="botube-upd-") as td:
            dest = Path(td)
            rel = ReleaseInfo(
                version="6.3.0",
                tag_name="v6.3.0",
                title="BoTube 6.3.0",
                notes="",
                html_url="https://github.com/tnhai04/BoTube/releases/tag/v6.3.0",
                published_at="2026-12-06T00:00:00Z",
                asset_name="BoTube_Setup.exe",
                download_url="https://github.com/tnhai04/BoTube/releases/download/v6.3.0/BoTube_Setup.exe",
                asset_size=0,
            )
            chunks = [b"M", b"Z", b"\x00" * 2048, b""]

            class _FakeResp:
                headers = {"Content-Length": "not-a-number"}

                def geturl(self):
                    return rel.download_url

                def read(self, _n):
                    return chunks.pop(0) if chunks else b""

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            with patch("core.app_updater.urllib.request.urlopen", return_value=_FakeResp()):
                out = download_installer_atomic(rel, dest_dir=dest, min_bytes=1024)
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes()[:2], b"MZ")

        # yt_dlp.ensure_ytdlp_exists: creates parent dir, uses verified SSL context, validates PE header
        with tempfile.TemporaryDirectory(prefix="botube-ytdlp-") as td:
            target = Path(td) / "nested" / "bin" / "yt-dlp.exe"
            seen_ctx = []
            payload = b"MZ" + (b"\x90" * (1024 * 1024 + 16))
            buf = io.BytesIO(payload)

            class _FakeYtdlpResp:
                def getheader(self, _k, default=0):
                    return str(len(payload))

                def read(self, n):
                    return buf.read(n)

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def _fake_open(_req, **kwargs):
                seen_ctx.append(kwargs.get("context"))
                return _FakeYtdlpResp()

            with patch("download_core.yt_dlp.urllib.request.urlopen", side_effect=_fake_open):
                ok = ensure_ytdlp_exists(str(target))
            self.assertTrue(ok)
            self.assertTrue(target.is_file())
            self.assertEqual(len(seen_ctx), 1)
            self.assertTrue(seen_ctx[0].check_hostname)


class FinalAuditPerformanceAndStabilityTests(unittest.TestCase):
    def test_youtube_client_bounded_session_pool_reuses_across_threads(self):
        client = YouTubeOnlineClient()
        self.addCleanup(client.close)
        seen_ids = []

        def _worker():
            with client._borrow_session() as sess:
                seen_ids.append(id(sess))

        # Sequential short-lived threads (just like _TaskWorker) MUST reuse the same warm session!
        for _ in range(6):
            t = threading.Thread(target=_worker)
            t.start()
            t.join()
        self.assertEqual(len(set(seen_ids)), 1)
        self.assertLessEqual(client._session_pool.qsize(), client._SESSION_POOL_MAX)

        # Overflow burst beyond pool max closes surplus sessions cleanly
        held = [client._get_session() for _ in range(client._SESSION_POOL_MAX + 2)]
        for s in held:
            client._release_session(s)
        self.assertEqual(client._session_pool.qsize(), client._SESSION_POOL_MAX)
        client.close()
        self.assertEqual(client._session_pool.qsize(), 0)

    def test_youtube_hifi_wasapi_fallback_uses_qt_direct_audio_out_without_crash(self):
        from core.youtube_online_client import ResolvedStream
        from core.youtube_online_player import OnlineVideoSurface, YouTubeOnlinePlaybackController

        surface = OnlineVideoSurface()
        self.addCleanup(surface.deleteLater)
        ctrl = YouTubeOnlinePlaybackController(surface)
        self.addCleanup(ctrl.shutdown)
        stream = ResolvedStream(
            video_id="dQw4w9WgXcQ",
            title="Test",
            audio_url="https://example.com/a.webm",
            audio_m4a_url="https://example.com/a.m4a",
        )
        ctrl._stream = stream
        ctrl._op_gen = 5
        ctrl._is_playing = True
        ctrl._is_paused = False
        ctrl._using_hifi = True
        ctrl._audio_only = False
        ctrl._muted = False
        ctrl._volume = 0.6
        fake_qt = MagicMock()
        fake_qt.source.return_value.isValid.return_value = True
        ctrl._qt_player = fake_qt
        ctrl._ensure_direct_audio_player()
        ctrl._qt_direct_audio_player.play = MagicMock()
        ctrl._qt_direct_audio_player.setSource = MagicMock()

        # Must NOT raise AttributeError on _qt_direct_audio_output!
        ctrl._on_hifi_op_completed(5, {}, stream, "WASAPI error")
        self.assertTrue(ctrl._using_direct_dual)
        self.assertFalse(ctrl._using_hifi)
        self.assertAlmostEqual(ctrl._qt_direct_audio_out.volume(), 0.6, places=2)
        ctrl._qt_direct_audio_player.play.assert_called_once()

    def test_ai_progress_bar_hides_for_dialog_deactivation_and_toggles_click_through(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QDialog

        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1200, 720)
            pump(50)
            bar = w.ai_progress_bar

            bar.start_job("🎧 Running Whisper...")
            pump(40)
            self.assertFalse(bar.isHidden())
            self.assertFalse(bar.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

            # Opening a modal/top-level QDialog immediately hides the floating Tool capsule
            dlg = QDialog(w)
            dlg.resize(260, 140)
            dlg.show()
            pump(40)
            self.assertTrue(bar.isHidden())
            # Even if 500ms tick fires while dialog is open, bar stays hidden!
            bar._tick_elapsed()
            self.assertTrue(bar.isHidden())

            dlg.close()
            dlg.deleteLater()
            pump(60)
            self.assertFalse(bar.isHidden())

            # ApplicationDeactivate (Alt-Tab) hides bar; ApplicationActivate restores it
            APPLICATION.sendEvent(APPLICATION, QEvent(QEvent.Type.ApplicationDeactivate))
            pump(20)
            self.assertTrue(bar.isHidden())
            APPLICATION.sendEvent(APPLICATION, QEvent(QEvent.Type.ApplicationActivate))
            pump(50)
            self.assertFalse(bar.isHidden())

            # Non-interactive finish/notice states enable click-through
            bar.finish_job("✅ Xong", hide_delay_ms=5000)
            self.assertTrue(bar.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
            bar.reset_idle()
            self.assertFalse(bar._app_guard._installed)

    def test_update_dialog_reject_cleans_listener_and_worker(self):
        from ui.i18n import _LISTENERS
        from ui.update_dialog import UpdateDialog

        before = len(_LISTENERS)
        rel = ReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            title="Test",
            notes="Notes",
            html_url="https://github.com/example/repo/releases/tag/v9.9.9",
            download_url="https://github.com/example/repo/releases/download/v9.9.9/BoTube.exe",
            asset_name="BoTube.exe",
            asset_size=1024,
            published_at="2026-01-01T00:00:00Z",
        )
        dlg = UpdateDialog(rel, current_version="6.2.2")
        self.assertEqual(len(_LISTENERS), before + 1)
        dlg.reject()
        self.assertEqual(len(_LISTENERS), before)
        dlg.deleteLater()

    def test_youtube_back_forward_restores_search_channel_and_playlist(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            yt = w.youtube_online_page
            with patch.object(yt, "_perform_search") as mock_search, \
                 patch.object(yt, "open_channel") as mock_chan, \
                 patch.object(yt, "open_playlist") as mock_pl:
                yt._restore_nav_entry({"view": yt.VIEW_HOME, "search_query": "lofi", "search_filter": "videos"})
                mock_search.assert_called_once_with("lofi", "videos", record_nav=False)

                yt._restore_nav_entry({"view": yt.VIEW_CHANNEL, "channel_id": "UC123", "channel_name": "Chan", "channel_tab": "playlists"})
                mock_chan.assert_called_once_with("UC123", "Chan", tab="playlists", record_nav=False)

                yt._restore_nav_entry({"view": yt.VIEW_PLAYLIST, "playlist_url": "https://www.youtube.com/playlist?list=PL1", "playlist_title": "Mix", "seed_video_id": ""})
                mock_pl.assert_called_once_with("https://www.youtube.com/playlist?list=PL1", title_hint="Mix", seed_video_id="", record_nav=False)

    def test_static_subtitle_skips_redundant_repaints_and_collections_interval(self):
        from core.user_collections import UserCollectionsStore
        from ui.subs_ui.subtitle_layer import SubtitleLayer

        layer = SubtitleLayer()
        self.addCleanup(layer.deleteLater)
        layer.load_subtitles([{"start": 1000, "end": 5000, "orig": "Hello world", "en": "Hello world", "vi": "Xin chào"}])
        layer.update_position(1200)
        layer.show()
        pump(30)
        with patch.object(layer, "update") as mock_upd:
            for t in range(1250, 2500, 25):
                layer.update_position(t)
            self.assertEqual(mock_upd.call_count, 0)

        with tempfile.TemporaryDirectory() as td:
            store = UserCollectionsStore(Path(td) / "user_collections.json")
            self.addCleanup(store.shutdown)
            self.assertGreaterEqual(store._coalesce_timer.interval(), 30000)

    def test_lazy_benchmark_page_focus_subclass_and_provider_key_isolation(self):
        from ui.main_window import MainWindow
        from ui.pages.download import SmartLinkPasteTextEdit
        from ui.subs_ui.subtitle_dialog_logic import SubtitleToolsDialogLogic

        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            # P1.1: Benchmark page MUST NOT be eagerly constructed at boot
            self.assertIsNone(w.audio_effects._benchmark_page)
            # Accessing .benchmark_page lazily constructs & returns it cleanly
            bp = w.audio_effects.benchmark_page
            self.assertIsNotNone(bp)
            self.assertIs(w.audio_effects._benchmark_page, bp)

            # P2.1: In default 'vi' mode, AppLanguageManager does not install QApplication eventFilter
            lang_mgr = getattr(w, "_app_language_manager", None)
            if lang_mgr is not None:
                self.assertFalse(lang_mgr._app_filter_installed)

            # P1.10: SmartLinkPasteTextEdit subclass detected as text input
            ed = SmartLinkPasteTextEdit(w)
            with patch("ui.main_window.QApplication.focusWidget", return_value=ed):
                self.assertTrue(MainWindow._is_text_input_focused())

        # P1.11: Provider API key lookup handles None safely and isolates provider keys
        fake_settings = MagicMock()
        vals = {"api_key": None, "gemini_key": "GEM-123", "openai_key": None, "claude_key": "CLD-456"}
        fake_settings.value.side_effect = lambda k, d="": vals.get(k, d)
        self.assertEqual(SubtitleToolsDialogLogic._resolve_provider_api_key(fake_settings, "OpenAI (GPT-4o)"), "")
        self.assertEqual(SubtitleToolsDialogLogic._resolve_provider_api_key(fake_settings, "Google Gemini"), "GEM-123")
        self.assertEqual(SubtitleToolsDialogLogic._resolve_provider_api_key(fake_settings, "Claude 3.5"), "CLD-456")
        self.assertEqual(SubtitleToolsDialogLogic._resolve_provider_api_key(fake_settings, "Local Default"), "")

    def test_p0_packaging_script_sorts_fresh_build_and_checks_version_info(self):
        script_path = Path(__file__).resolve().parents[1] / "packaging" / "build_release_installer.ps1"
        src = script_path.read_text(encoding="utf-8")
        self.assertIn("file_version_info.txt", src)
        self.assertIn("LastWriteTime", src)
        self.assertIn("if ($BuildPortable)", src)

    def test_p0_ai_progress_bar_youtube_fullscreen_hidden_controls_no_loop(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1200, 720)
            pump(40)
            bar = w.ai_progress_bar
            yt = w.youtube_online_page
            yt._is_fullscreen_stage = True
            yt.ctrl_box.hide()
            w.content_stack.setCurrentWidget(yt)
            pump(20)

            self.assertFalse(bar._host_window_ready())
            with patch.object(bar, "show", wraps=bar.show) as mock_show:
                bar.start_job("🎧 Running Whisper...")
                pump(90)
                self.assertEqual(mock_show.call_count, 0)
            self.assertTrue(bar.isHidden())
            self.assertFalse(bar._geo_sync_timer.isActive())
            yt._is_fullscreen_stage = False
            bar.reset_idle()

    def test_p0_design_system_dark_qmenu_and_run_app_handoff_before_temp_wipe(self):
        from ui.design_system import DIALOG_STYLE, FORM_STYLE

        for qss in (FORM_STYLE, DIALOG_STYLE):
            self.assertIn("QMenu {", qss)
            self.assertIn("#151C26", qss)

        run_app_src = (Path(__file__).resolve().parents[1] / "app" / "run_app.py").read_text(encoding="utf-8")
        handoff_idx = run_app_src.index("instance_bridge.try_handoff(")
        temp_idx = run_app_src.index("TempFileManager.initialize()")
        mw_import_idx = run_app_src.index("from ui.main_window import MainWindow")
        self.assertLess(handoff_idx, temp_idx)
        self.assertLess(handoff_idx, mw_import_idx)

    def test_p1_youtube_cancel_recovery_library_clear_and_history_sig(self):
        from types import SimpleNamespace
        from core.youtube_online_player import YouTubeOnlinePlaybackController
        from ui.library_grid_view import LibraryGridView
        from ui.pages.history_page import HistoryPage

        host = QWidget()
        self.addCleanup(host.deleteLater)
        ctrl = YouTubeOnlinePlaybackController(host)
        self.addCleanup(ctrl.shutdown)
        # P1.11: idle controller MUST NOT eagerly construct QMediaPlayer or AudioOps thread
        self.assertIsNone(ctrl._YouTubeOnlinePlaybackController__qt_player)
        self.assertIsNone(ctrl._op_thread)

        # P1.1: cancel_stream_recovery stops clock, pauses, sets dirty, and emits state/buffering False
        states = []
        bufs = []
        ctrl.state_changed.connect(states.append)
        ctrl.buffering_changed.connect(bufs.append)
        ctrl._is_playing = True
        ctrl._is_paused = False
        ctrl._last_buffering = True
        ctrl._clock_timer.start()
        ctrl.cancel_stream_recovery()
        self.assertFalse(ctrl._clock_timer.isActive())
        self.assertTrue(ctrl._is_paused)
        self.assertTrue(ctrl._source_dirty)
        self.assertIn(False, states)
        self.assertIn(False, bufs)

        # P1.3: LibraryGridView.clear() resets pooled card signatures
        from ui.library_grid_view import library_grid
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1100, 720)
            w.content_stack.setCurrentWidget(w.library_page)
            pump(30)
            grid = library_grid(w, w.library_page)
            fake_item = SimpleNamespace(
                id="id_1",
                title="Track 1",
                artist="Artist",
                path="C:/nonexistent/track1.mp4",
                duration=120.0,
                duration_str="02:00",
                mtime=100.0,
                thumbnail=None,
                media_type="video",
            )
            grid.load([fake_item])
            pump(40)
            self.assertGreaterEqual(len(grid.cards), 1)
            grid.clear()
            for card in grid.cards:
                self.assertIsNone(getattr(card, "_row_signature", None))
                self.assertFalse(getattr(card, "_is_loaded", False))

        # P1.4: _HistoryViewport rebinds row when watched_at/time_text/watch_count changes
        from core.user_collections import HistoryItemView
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1100, 720)
            w.content_stack.setCurrentWidget(w.history_page)
            pump(30)
            vh = w.history_page._viewport
            fake_media = SimpleNamespace(
                id="hist_1",
                title="History Track",
                artist="Artist",
                path="C:/nonexistent/hist1.mp4",
                duration=180.0,
                duration_str="03:00",
                mtime=100.0,
                thumbnail=None,
                media_type="video",
            )
            iv1 = HistoryItemView(media=fake_media, watched_at=100.0, date_key="today", time_text="1m ago", watch_count=1)
            iv2 = HistoryItemView(media=fake_media, watched_at=200.0, date_key="today", time_text="Just now", watch_count=2)
            vh.set_grouped_data([("today", "Today", [iv1])])
            pump(30)
            row1 = next(iter(vh.active_rows.values()))
            sig1 = row1._row_bind_sig
            vh.set_grouped_data([("today", "Today", [iv2])])
            pump(30)
            row2 = next(iter(vh.active_rows.values()))
            self.assertNotEqual(sig1, row2._row_bind_sig)
            self.assertIn(2, row2._row_bind_sig)
            self.assertIn("Just now", row2._row_bind_sig)

    def test_p1_ui_geometry_wheel_guard_and_client_session_close_race(self):
        from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QScrollArea, QVBoxLayout
        from core.youtube_online_client import YouTubeOnlineClient
        from ui.pages.download import DownloadPage
        from ui.pages.yt_dialogs import _YouTubePillWindow
        from ui.vol_panel import VolumePopup
        from ui.wheel_guard import install_wheel_guard

        # P1.5: Download buttons allow expansion for EN labels
        dp = DownloadPage()
        self.addCleanup(dp.shutdown_workers)
        self.addCleanup(dp.deleteLater)
        for btn in (dp.btn_get_name, dp.btn_start, dp.btn_stop, dp.btn_clear, dp.btn_refresh_all):
            self.assertGreaterEqual(btn.minimumWidth(), 90)
            self.assertGreater(btn.maximumWidth(), 200)

        # P1.6: _YouTubePillWindow title does not overlap prev button
        pill = _YouTubePillWindow()
        self.addCleanup(pill.deleteLater)
        pill.show()
        pump(30)
        self.assertLess(pill.lbl_title.geometry().right(), pill.btn_prev.geometry().left())

        # P1.7: VolumePopup value label wide enough for "100"
        vp = VolumePopup()
        self.addCleanup(vp.deleteLater)
        self.assertGreaterEqual(vp.lbl_value.width(), 40)

        # P1.9: WheelGuard only attaches to guarded controls, not plain QLabels/containers
        area = QScrollArea()
        self.addCleanup(area.deleteLater)
        box = QWidget()
        lay = QVBoxLayout(box)
        lbl = QLabel("Plain text")
        cb = QComboBox()
        cb.addItems(["A", "B"])
        lay.addWidget(lbl)
        lay.addWidget(cb)
        area.setWidget(box)
        install_wheel_guard(area)
        self.assertTrue(bool(cb.property("_botube_wheel_guarded")))
        self.assertFalse(bool(lbl.property("_botube_wheel_guarded")))
        self.assertFalse(bool(lbl.property("_botube_wheel_container")))

        # P2.2: YouTubeOnlineClient._release_session closes pooled session if close() races
        client = YouTubeOnlineClient()
        fake_sess = MagicMock()
        client._closed = True
        client._release_session(fake_sess)
        fake_sess.close.assert_called_once()

        # P1.8: SubtitleToolsDialog table shortcut guard ignores Tab 0 and QLineEdit focus
        from ui.subs_ui.subtitle_dialog_logic import SubtitleToolsDialogLogic

        dummy = SimpleNamespace(tabs=SimpleNamespace(currentIndex=lambda: 0))
        self.assertFalse(SubtitleToolsDialogLogic._can_run_table_shortcut(dummy))
        dummy_tab1 = SimpleNamespace(tabs=SimpleNamespace(currentIndex=lambda: 1))
        le = QLineEdit()
        self.addCleanup(le.deleteLater)
        with patch("ui.subs_ui.subtitle_dialog_logic.QApplication.focusWidget", return_value=le):
            self.assertFalse(SubtitleToolsDialogLogic._can_run_table_shortcut(dummy_tab1))
        with patch("ui.subs_ui.subtitle_dialog_logic.QApplication.focusWidget", return_value=None):
            self.assertTrue(SubtitleToolsDialogLogic._can_run_table_shortcut(dummy_tab1))


class AudioOnlyStageAndAutoNextTests(unittest.TestCase):
    def test_audio_only_stage_visible_across_mini_foryou_large_and_restores_video(self):
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1200, 720)
            pump(40)

            audio_item = SimpleNamespace(
                id="aud_1",
                title="Best friends",
                artist="Maon Kurosaki",
                path="C:/nonexistent/Best friends.flac",
                duration=298.0,
                duration_str="04:58",
                thumbnail=None,
                media_type="audio",
            )
            video_item = SimpleNamespace(
                id="vid_2",
                title="Morning Star",
                artist="Akane Rin",
                path="C:/nonexistent/Morning Star.mp4",
                duration=187.0,
                duration_str="03:07",
                thumbnail=None,
                media_type="video",
            )

            # 1. Home (Mini mode) -> mini_audio_cover visible, video_display hidden
            w.current_media_item = audio_item
            w.content_stack.setCurrentWidget(w.home_page)
            w.manage_video_state("mini")
            pump(280)
            self.assertFalse(w.playback_bar.mini_audio_cover.isHidden())
            self.assertTrue(w.playback_bar.mini_video_dock._audio_mode)
            self.assertTrue(w.video_display.isHidden())
            self.assertTrue(w.audio_hifi_stage.isHidden())

            # 2. Large mode -> AudioHiFiStage stays visible even AFTER 200ms final_show timer
            w.manage_video_state("large")
            pump(300)
            self.assertFalse(w.audio_hifi_stage.isHidden())
            self.assertIs(w.audio_hifi_stage.parent(), w.video_container)
            self.assertEqual(w.audio_hifi_stage._corner_radius, 0)
            self.assertTrue(w.video_display.isHidden())

            # 3. For You tab (normal mode) -> AudioHiFiStage mounted in foryou video_container with 12px radius
            fy_row = next(i for i in range(w.sidebar.count()) if w.sidebar.page_key_at(i) == "for_you")
            w.handle_sidebar_click(w.sidebar.item(fy_row))
            pump(320)
            self.assertFalse(w.audio_hifi_stage.isHidden())
            self.assertIs(w.audio_hifi_stage.parent(), w.foryou_page.video_container)
            self.assertEqual(w.audio_hifi_stage._corner_radius, 12)
            self.assertTrue(w.video_display.isHidden())

            # 4. Switching back to a video track hides Hi-Fi stage & mini cover and restores video_display
            w.current_media_item = video_item
            w._sync_audio_hifi_stage()
            pump(40)
            self.assertTrue(w.audio_hifi_stage.isHidden())
            self.assertTrue(w.playback_bar.mini_audio_cover.isHidden())
            self.assertFalse(w.playback_bar.mini_video_dock._audio_mode)
            self.assertFalse(w.video_display.isHidden())

    def test_audio_stream_natural_eof_advances_playlist_and_restarts_repeat_one(self):
        from PySide6.QtMultimedia import QMediaPlayer

        # Engine natural EOF flag semantics
        eng = AudioStreamEngine()
        self.addCleanup(eng.shutdown)
        eng._op_id = 5
        eng._natural_eof_op_id = 4  # stale op_id must not trigger
        self.assertFalse(eng.consume_natural_eof())
        eng._natural_eof_op_id = 5
        self.assertTrue(eng.consume_natural_eof())
        self.assertFalse(eng.consume_natural_eof())  # consumed once
        eng._natural_eof_op_id = 5
        eng.stop()
        self.assertFalse(eng.consume_natural_eof())

        # Controller EOF dispatch + deduplication + Repeat One restart
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            fx = w.audio_effects
            it1 = SimpleNamespace(
                id="flac_1",
                title="Best friends",
                artist="Maon Kurosaki",
                path="C:/nonexistent/Best friends.flac",
                duration=298.0,
                duration_str="04:58",
                thumbnail=None,
                media_type="audio",
            )
            it2 = SimpleNamespace(
                id="mp4_2",
                title="Morning Star",
                artist="Akane Rin",
                path="C:/nonexistent/Morning Star.mp4",
                duration=187.0,
                duration_str="03:07",
                thumbnail=None,
                media_type="video",
            )
            w.active_playlist = [it1, it2]
            w.current_media_item = it1
            fx._source_gen = 11
            fx._eof_dispatched_source_gen = -1
            fx.stream._op_id = 7

            with patch.object(fx, "_use_stream_engine", return_value=True), \
                 patch.object(fx.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
                 patch.object(w, "play_next") as mock_next:
                # Stale op_id ignored
                fx._on_stream_natural_eof(6)
                mock_next.assert_not_called()

                # Matching op_id dispatches EndOfMedia -> play_next once
                fx._on_stream_natural_eof(7)
                mock_next.assert_called_once()

                # Duplicate signal for same _source_gen ignored
                fx._on_stream_natural_eof(7)
                mock_next.assert_called_once()

            # Repeat One: replay after stopped WASAPI stream restarts with explicit start_ms_override=0
            w.set_repeat_mode("one", persist=False)
            fx._source_info = {"sample_rate": 44100, "channels": 2, "codec": "flac", "track": 0}
            fx._eof_dispatched_source_gen = fx._source_gen
            with patch.object(fx, "_use_stream_engine", return_value=True), \
                 patch.object(fx.stream, "is_active", return_value=False), \
                 patch.object(fx.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
                 patch.object(fx, "_start_or_reconfigure_stream") as mock_start:
                w._replay_current_media_item()
                mock_start.assert_called_once_with(start_ms_override=0)
                self.assertEqual(fx._eof_dispatched_source_gen, -1)

    def test_thumbnail_manager_flac_cover_ffmpeg_args_and_audio_skip(self):
        import thumbnail.thumbnail_manager as tm_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_flac = tmp_path / "song.flac"
            fake_flac.write_bytes(b"fLaC" + b"\x00" * 64)
            cache_dir = tmp_path / "thumbs"
            cache_dir.mkdir(parents=True, exist_ok=True)
            item = SimpleNamespace(id="flac_test_1", path=str(fake_flac))

            calls = []

            def fake_run_ok(cmd, **_kwargs):
                calls.append(list(cmd))
                out = Path(cmd[-1])
                out.write_bytes(b"\xff\xd8\xff" + b"\x00" * 2048)
                return SimpleNamespace(returncode=0)

            with patch.object(tm_mod, "CACHE_DIR", cache_dir), \
                 patch("core.audio_effects.find_tool", return_value="C:/bundled/ffmpeg.exe"), \
                 patch("subprocess.run", side_effect=fake_run_ok):
                res = tm_mod.ThumbnailManager.get_thumbnail(item)
                self.assertIsNotNone(res)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0], "C:/bundled/ffmpeg.exe")
                self.assertIn("-an", calls[0])
                self.assertIn("-update", calls[0])
                self.assertIn("-frames:v", calls[0])

            # When FLAC has no embedded cover, must NOT invoke video 00:00:15 / 00:00:01 frame capture
            item2 = SimpleNamespace(id="flac_no_cover", path=str(fake_flac))
            calls2 = []

            def fake_run_empty(cmd, **_kwargs):
                calls2.append(list(cmd))
                return SimpleNamespace(returncode=1)

            with patch.object(tm_mod, "CACHE_DIR", cache_dir), \
                 patch("core.audio_effects.find_tool", return_value="C:/bundled/ffmpeg.exe"), \
                 patch("subprocess.run", side_effect=fake_run_empty):
                res2 = tm_mod.ThumbnailManager.get_thumbnail(item2)
                self.assertIsNone(res2)
                self.assertEqual(len(calls2), 1)
                self.assertNotIn("-ss", calls2[0])

    def test_recycled_tooltips_qtooltip_style_and_library_home_playing_highlight(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication, QToolTip
        from ui.elided_label import ElidedLabel
        from ui.i18n import set_language
        from ui.library_grid_view import library_grid
        from ui.media_card import MediaCard

        # 1. ElidedLabel.setText updates tooltip and clears line cache
        lbl = ElidedLabel("The Everlasting Guilty Crown", max_lines=2)
        self.addCleanup(lbl.deleteLater)
        self.assertEqual(lbl.toolTip(), "The Everlasting Guilty Crown")
        lbl.resize(120, lbl.sizeHint().height())
        _ = lbl.visible_lines()
        self.assertIsNotNone(lbl._line_cache)
        lbl.setText("水月友希原创曲「雨中月」")
        self.assertIsNone(lbl._line_cache)
        self.assertEqual(lbl.toolTip(), "水月友希原创曲「雨中月」")

        def _make_items(count: int):
            return [
                SimpleNamespace(
                    id=f"trk_{i}",
                    title=f"Track Title {i:02d} — {'The Everlasting Guilty Crown' if i == 0 else '雨中月'}",
                    artist=f"Artist {i:02d}",
                    path=f"C:/nonexistent/track_{i:02d}.mp4",
                    duration=180.0 + i,
                    duration_str="03:00",
                    mtime=1700000000.0 + i,
                    thumbnail=None,
                    media_type="video",
                )
                for i in range(count)
            ]

        items = _make_items(60)
        with isolated_window() as pair:
            w = pair[0] if isinstance(pair, tuple) else pair
            w.show()
            w.resize(1200, 760)
            pump(40)

            # 2. For You PlaylistViewport recycles rows without stale tooltips AND styles QToolTip cleanly
            w.content_stack.setCurrentWidget(w.foryou_page)
            w.foryou_page.load_playlist(items)
            w.foryou_page.mark_playing_item(items[12].id)
            pump(60)
            bar = w.foryou_page.playlist_scroll.verticalScrollBar()
            bar.setValue(bar.maximum())
            pump(60)
            bar.setValue(0)
            pump(60)
            w.foryou_page.mark_playing_item(items[12].id)
            pump(60)
            for mid, card in w.foryou_page.cards_map.items():
                bound = card._playlist_item
                self.assertEqual(card._playlist_title.text(), bound.title)
                self.assertEqual(card._playlist_title.toolTip(), bound.title)
                self.assertEqual(card._playlist_artist.toolTip(), bound.artist)
                self.assertEqual(card.toolTip(), bound.title)

            # Live QTipLabel on active For You title must use Dark Studio slate (#202c3b), NOT pure black bold
            active_card = w.foryou_page.cards_map[items[12].id]
            active_title = active_card._playlist_title
            QToolTip.showText(active_title.mapToGlobal(QPoint(8, 8)), active_title.toolTip(), active_title)
            pump(40)
            tip_found = False
            for tl in QApplication.topLevelWidgets():
                if tl.metaObject().className() == "QTipLabel" and tl.isVisible():
                    tip_found = True
                    img = tl.grab().toImage()
                    self.assertNotEqual(img.pixelColor(3, 3).name(), "#000000")
                    self.assertEqual(img.pixelColor(3, 3).name(), "#202c3b")
                    self.assertFalse(tl.font().bold())
            QToolTip.hideText()
            self.assertTrue(tip_found)

            # 3. LibraryGridView playing highlight: tracks active item, moves cleanly, never leaks on recycle
            w.content_stack.setCurrentWidget(w.library_page)
            grid = library_grid(w, w.library_page)
            w._sync_playing_card_highlights(items[0].id)
            grid.load(items)
            pump(60)
            active_cards = [c for c in grid.cards if c._is_active]
            self.assertEqual([c.id for c in active_cards], [items[0].id])
            self.assertTrue(active_cards[0].playing_badge.isVisible())
            self.assertEqual(active_cards[0].playing_badge.text(), "▸ Đang phát")

            # Scroll to bottom: pooled cards reused for tail items must NOT inherit active highlight or stale tooltip
            lbar = w.library_page.scroll_area.verticalScrollBar()
            lbar.setValue(lbar.maximum())
            pump(60)
            self.assertEqual([c.id for c in grid.cards if c._is_active], [])
            for c in grid.cards:
                self.assertEqual(c.title_label.toolTip(), c.metadata.title)
                self.assertIn(c.metadata.title, c.toolTip())
                self.assertFalse(c.playing_badge.isVisible())

            # Highlight a bottom track, then clear & reload (simulating tab switch): highlight persists!
            tail_id = grid.cards[-1].id
            w._sync_playing_card_highlights(tail_id)
            pump(30)
            self.assertEqual([c.id for c in grid.cards if c._is_active], [tail_id])
            grid.clear()
            self.assertEqual(grid.playing_media_id, tail_id)
            self.assertTrue(all(not c._is_active for c in grid.cards))
            grid.load(items)
            pump(40)
            lbar.setValue(lbar.maximum())
            pump(60)
            self.assertEqual([c.id for c in grid.cards if c._is_active], [tail_id])

            # 4. Language switch VI -> EN retranslates badge to '▶ Playing' without mutating song title
            try:
                set_language("en", persist=False)
                w._retranslate_offline_chrome("en")
                pump(30)
                active_tail = [c for c in grid.cards if c._is_active][0]
                self.assertEqual(active_tail.playing_badge.text(), "▸ Playing")
                self.assertIn("Track Title", active_tail.title_label.text())
            finally:
                set_language("vi", persist=False)
                w._retranslate_offline_chrome("vi")
                pump(20)

            # 5. Home page MediaCards reflect active track on creation AND on track switch
            w.content_stack.setCurrentWidget(w.home_page)
            w.current_media_item = items[2]
            w._sync_playing_card_highlights(items[2].id)
            w.update_media_grid(items[:8])
            pump(120)
            home_cards = w.home_page.grid_container.findChildren(MediaCard)
            self.assertEqual([c.id for c in home_cards if c._is_active], [items[2].id])
            w._sync_playing_card_highlights(items[5].id)
            pump(20)
            self.assertEqual([c.id for c in home_cards if c._is_active], [items[5].id])


if __name__ == "__main__":
    unittest.main()
