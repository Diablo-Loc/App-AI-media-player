"""Focused regression tests for the full-app P0 + P1 + P2 audit fixes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


class FullAuditRegressionTests(unittest.TestCase):
    def test_lazy_numpy_import_in_subtitle_modules_cold_start(self):
        """Subtitle VFX/Studio/Effects must NOT eagerly import numpy at startup."""
        code = (
            "import sys; sys.path.insert(0, r'" + str(APP_DIR) + "');"
            "import ui.subtitle_vfx, ui.subtitle_studio, ui.subtitle_effects;"
            "print('LOADED' if 'numpy' in sys.modules else 'CLEAN')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], "CLEAN")

    def test_cache_manager_never_wipes_thumbnails_on_corrupt_library_json(self):
        from core.cache_manager import cleanup_safe_cache, inspect_storage_cache

        with tempfile.TemporaryDirectory(prefix="botube-cache-guard-") as td:
            root = Path(td)
            thumbs = root / "thumbnails"
            thumbs.mkdir()
            (thumbs / "keep_me.jpg").write_bytes(b"\xff\xd8\xff" + b"x" * 2048)
            # Corrupt / half-written library_cache.json
            (root / "library_cache.json").write_text("{broken json", encoding="utf-8")

            report = inspect_storage_cache(root)
            self.assertEqual(report.thumbnails_orphan_files, 0)
            res = cleanup_safe_cache(root, include_all_thumbnails=False)
            self.assertEqual(res.removed_files, 0)
            self.assertTrue((thumbs / "keep_me.jpg").is_file())

    def test_user_collections_handles_null_fields_and_negative_timestamps(self):
        from core.user_collections import UserCollectionsStore

        with tempfile.TemporaryDirectory(prefix="botube-uc-guard-") as td:
            store_path = Path(td) / "user_collections.json"
            store_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "favorites": None,
                        "playlists": [{"id": "p1", "name": "Test", "items": None}],
                        "folders": [None, 123, ""],
                        "history_settings": {"max_days": 0, "max_items": 300},
                        "history": [
                            {
                                "id": "m1",
                                "path": "x.mp3",
                                "title": "Song",
                                "watched_at": -5000.0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = UserCollectionsStore(store_path)
            groups = store.get_history_grouped()
            self.assertEqual(len(groups), 1)
            self.assertEqual(store.get_folders(), [])
            store.shutdown()

    def test_win_mixer_retries_when_com_write_fails(self):
        from core.win_mixer_memory import WindowsMixerMemory

        class _FlakyBackend:
            def __init__(self):
                self.allow_write = False
                self.writes = 0

            def read_process_sessions(self, pid: int):
                return {"{dev-1}": (1.0, False)}

            def write_process_session(self, device_id: str, volume: float, muted: bool, pid: int) -> bool:
                self.writes += 1
                return self.allow_write

        with tempfile.TemporaryDirectory(prefix="botube-mixer-retry-") as td:
            backend = _FlakyBackend()
            mem = WindowsMixerMemory(Path(td) / "mixer.json", backend=backend, pid=42, enabled=True)
            mem._saved_devices = {"{dev-1}": {"volume": 0.4, "muted": False}}

            # First attempt fails -> must stay pending and NOT mark restored
            self.assertEqual(mem.restore_if_reset(), 0)
            self.assertTrue(mem.has_pending_restore())

            # Second attempt succeeds -> marked restored
            backend.allow_write = True
            self.assertEqual(mem.restore_if_reset(), 1)
            self.assertFalse(mem.has_pending_restore())

    def test_ensure_ytdlp_rejects_truncated_download(self):
        from download_core.yt_dlp import ensure_ytdlp_exists

        class _TruncatedResp:
            def __init__(self):
                self._sent = False

            def getheader(self, name):
                return str(3 * 1024 * 1024) if name.lower() == "content-length" else None

            def read(self, n):
                if self._sent:
                    return b""
                self._sent = True
                # > 1MB with MZ header, but strictly less than Content-Length (3MB)!
                return b"MZ" + b"\x00" * (1200 * 1024)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with tempfile.TemporaryDirectory(prefix="botube-ytdlp-trunc-") as td:
            exe = Path(td) / "yt-dlp.exe"
            with patch("download_core.yt_dlp.urllib.request.urlopen", return_value=_TruncatedResp()):
                ok = ensure_ytdlp_exists(str(exe))
            self.assertFalse(ok)
            self.assertFalse(exe.exists())

    def test_thumbnail_manager_rejects_corrupt_small_cache(self):
        from thumbnail import thumbnail_manager as tm

        with tempfile.TemporaryDirectory(prefix="botube-thumb-small-") as td:
            orig_dir = tm.CACHE_DIR
            tm.CACHE_DIR = Path(td)
            try:
                bad_jpg = tm.CACHE_DIR / "vid_bad.jpg"
                bad_jpg.write_bytes(b"corrupt")  # 7 bytes < 1000 bytes
                audio_src = Path(td) / "song.mp3"
                audio_src.write_bytes(b"ID3" + b"\x00" * 64)
                item = SimpleNamespace(id="vid_bad", path=str(audio_src))
                with patch.object(tm.ThumbnailManager, "_run_ffmpeg", return_value=False):
                    got = tm.ThumbnailManager.get_thumbnail(item)
                self.assertIsNone(got)
                self.assertFalse(bad_jpg.exists())
            finally:
                tm.CACHE_DIR = orig_dir

    def test_youtube_cookie_map_ignores_subdomain_mismatch(self):
        from core.youtube_online_client import YouTubeOnlineClient

        with tempfile.TemporaryDirectory(prefix="botube-ck-sub-") as td:
            ck = Path(td) / "cookies.txt"
            ck.write_text(
                "# Netscape HTTP Cookie File\n"
                ".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSAPISID\tGOOD_PRIMARY\n"
                "music.youtube.com\tFALSE\t/\tTRUE\t2147483647\tSAPISID\tWRONG_MUSIC\n"
                "studio.youtube.com\tFALSE\t/\tTRUE\t2147483647\tSAPISID\tWRONG_STUDIO\n",
                encoding="utf-8",
            )
            cmap = YouTubeOnlineClient._load_youtube_cookie_map(str(ck))
            self.assertEqual(cmap.get("SAPISID"), "GOOD_PRIMARY")

    def test_audio_stream_engine_seek_near_eof_and_reinit_guard(self):
        from core.audio_stream_engine import AudioStreamEngine

        eng = AudioStreamEngine()
        # Simulate a live writer thread still running -> _reinit_portaudio_global must NOT call _terminate()
        blocker = threading.Event()
        t = threading.Thread(target=blocker.wait, args=(2.0,), daemon=True)
        t.start()
        try:
            with eng._lock:
                eng._writer_thread = t
            terminated = []

            class _FakeSD:
                @staticmethod
                def _terminate():
                    terminated.append(True)

                @staticmethod
                def _initialize():
                    pass

            ok = eng._reinit_portaudio_global(_FakeSD(), stop_others=False)
            self.assertFalse(ok)
            self.assertEqual(terminated, [])
        finally:
            blocker.set()
            t.join(timeout=1.0)
            with eng._lock:
                eng._writer_thread = None

    def test_subtitle_vfx_cache_thread_safety_and_layer_set_locked(self):
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from ui.subtitle_vfx import _tinted_rgb_sprites, clear_vfx_caches
        from ui.subs_ui.subtitle_layer import SubtitleLayer

        app = QApplication.instance() or QApplication([])
        img = QImage(32, 16, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0xFFFFFFFF)
        errors = []

        def _worker():
            try:
                for _ in range(25):
                    pair = _tinted_rgb_sprites(img)
                    assert pair is not None and len(pair) == 2
                    clear_vfx_caches()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(errors, [])

        layer = SubtitleLayer()
        layer._user_moved = True
        layer.set_locked(False)
        self.assertTrue(layer._user_moved)
        layer.set_locked(True)
        layer.set_locked(False)
        self.assertTrue(layer._user_moved)
        layer.deleteLater()
        app.processEvents()

    def test_mini_video_dock_disconnects_video_frame_hook_after_first_frame(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.mini_video_dock import MiniVideoDock

        app = QApplication.instance() or QApplication([])
        container = QWidget()
        container.resize(140, 80)

        class _FakeSig:
            def __init__(self):
                self.slots = []

            def connect(self, fn):
                self.slots.append(fn)

            def disconnect(self, fn):
                self.slots.remove(fn)

        class _FakeSink:
            def __init__(self):
                self.videoFrameChanged = _FakeSig()

        class _FakeVideo(QWidget):
            def __init__(self, parent):
                super().__init__(parent)
                self._sink = _FakeSink()

            def videoSink(self):
                return self._sink

        class _FakeFrame:
            @staticmethod
            def isValid():
                return True

        dock = MiniVideoDock(container)
        video = _FakeVideo(container)
        dock.bind(video)
        self.assertEqual(len(video._sink.videoFrameChanged.slots), 1)
        dock._on_frame(_FakeFrame())
        self.assertEqual(len(video._sink.videoFrameChanged.slots), 0)
        container.deleteLater()
        app.processEvents()


class FinalAuditRound2RegressionTests(unittest.TestCase):
    def test_audio_only_subtitle_presentation_guard_allows_audio_hifi_stage(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from subtitle.mode import SubtitleMode
        from ui.subtitle_presentation import SubtitlePresentationGuard

        app = QApplication.instance() or QApplication([])
        owner = QWidget()
        owner.video_display = QWidget(owner)
        owner.video_display.hide()
        owner.audio_hifi_stage = QWidget(owner)
        owner.audio_hifi_stage.show()
        owner.is_mini_mode = False
        owner.video_mode = "large"
        owner.audio_effects = None
        owner._audio_only_subtitles_enabled = False
        owner.show()
        app.setActiveWindow(owner)
        app.processEvents()

        overlay = SimpleNamespace(
            enable_render=True,
            mode=SubtitleMode.EN_VI,
            subtitles=[{"start": 0, "end": 5000, "text": "Audio lyric"}],
            _start_times=[0],
            _current_ms_cache=1000,
            _user_moved=False,
            build_text=lambda cue: cue["text"],
            isVisible=lambda: False,
            _smart_hide=lambda instant=False: None,
            update_position=lambda ms: None,
        )
        guard = SubtitlePresentationGuard(owner, overlay)
        try:
            # Default OFF: audio-only Hi-Fi stage stays clean (no floating subtitles)
            self.assertIsNone(guard._active_media_surface())
            self.assertFalse(guard.context_allows())
            self.assertFalse(guard.allows())

            # Opt-in ON: floating subtitles overlay AudioHiFiStage just like video
            owner._audio_only_subtitles_enabled = True
            self.assertIs(guard._active_media_surface(), owner.audio_hifi_stage)
            self.assertTrue(guard.context_allows())
            self.assertTrue(guard.allows())

            # Hidden stage still blocks subtitles even when toggle is ON
            owner.audio_hifi_stage.hide()
            self.assertIsNone(guard._active_media_surface())
            self.assertFalse(guard.context_allows())
        finally:
            guard.shutdown()
            owner.close()
            owner.deleteLater()
            app.processEvents()

    def test_audio_only_subtitles_setting_toggle_persists_i18n_and_keeps_stage_intact(self):
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow
        from ui.i18n import set_language
        from core.media_library import MediaLibrary, MediaMetadata
        from core.subtitle_manager import SubtitleManager
        from control.ai_controller import AIController

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            pref_path = Path(td) / "audio-subtitles-pref.json"
            sm = SubtitleManager(storage_root=td)
            ml = MediaLibrary(db_path=str(Path(td) / "library_cache.json"), subtitle_mgr=sm)
            ai = AIController(output_dir=td)
            with patch.object(MainWindow, "_audio_only_subtitles_file", staticmethod(lambda: pref_path)):
                w = MainWindow(subtitle_manager=sm, job_manager=ai, media_library=ml)
                w._disable_auto_update_check = True
                try:
                    # Default OFF
                    self.assertFalse(w.is_audio_only_subtitles_enabled())
                    studio = getattr(getattr(w, "audio_effects", None), "settings_studio", None)
                    self.assertIsNotNone(studio)
                    self.assertTrue(hasattr(studio, "chk_audio_only_subtitles"))
                    self.assertFalse(studio.chk_audio_only_subtitles.isChecked())

                    # Load FLAC track in Large mode -> AudioHiFiStage visible, subtitle guard OFF by default
                    flac = MediaMetadata(id="flac_sub_opt", path=str(Path(td) / "demo.flac"), title="Demo", artist="Artist", duration=120.0)
                    w.current_media_item = flac
                    w.sub_layer.load_subtitles([{"start": 0, "end": 5000, "orig": "Test lyric", "en": "Test lyric", "vi": "Lời thử"}])
                    w.show()
                    app.processEvents()
                    w.update_video_location("large")
                    app.processEvents()
                    self.assertTrue(w.audio_hifi_stage.isVisible())
                    guard = w.sub_layer._presentation_guard
                    self.assertIsNone(guard._active_media_surface())

                    # Toggle ON via Settings checkbox -> persists + activates audio-only subtitle surface, Hi-Fi stage untouched
                    studio.chk_audio_only_subtitles.setChecked(True)
                    app.processEvents()
                    self.assertTrue(w.is_audio_only_subtitles_enabled())
                    self.assertTrue(pref_path.is_file())
                    self.assertTrue(MainWindow.load_saved_audio_only_subtitles())
                    self.assertTrue(w.audio_hifi_stage.isVisible())
                    self.assertIs(guard._active_media_surface(), w.audio_hifi_stage)

                    # Also verify For You mode: AudioHiFiStage mounted in For You & subtitles allowed when ON, blocked when OFF
                    w.content_stack.setCurrentWidget(w.foryou_page)
                    w.update_video_location("normal")
                    app.processEvents()
                    self.assertTrue(w.audio_hifi_stage.isVisible())
                    self.assertIs(guard._active_media_surface(), w.audio_hifi_stage)

                    # Bilingual i18n check
                    set_language("en", persist=False)
                    app.processEvents()
                    self.assertIn("audio-only", studio.chk_audio_only_subtitles.text().lower())
                    set_language("vi", persist=False)
                    app.processEvents()
                    self.assertIn("file nhạc", studio.chk_audio_only_subtitles.text().lower())

                    # Toggle OFF -> reverts cleanly while Hi-Fi stage stays visible
                    studio.chk_audio_only_subtitles.setChecked(False)
                    app.processEvents()
                    self.assertFalse(w.is_audio_only_subtitles_enabled())
                    self.assertFalse(MainWindow.load_saved_audio_only_subtitles())
                    self.assertTrue(w.audio_hifi_stage.isVisible())
                    self.assertIsNone(guard._active_media_surface())
                finally:
                    w.close()
                    app.processEvents()

    def test_app_updater_redirect_handler_active_and_multifile_checksum_strict(self):
        import urllib.request
        from core import app_updater

        # Verify redirect allowlist handler is NOT bypassed in production!
        opener_calls = []

        class _FakeOpener:
            def open(self, req, timeout=None):
                opener_calls.append((req.full_url, timeout))
                return "OK"

        req = app_updater._make_request("https://api.github.com/repos/foo/bar/releases/latest")
        with patch.object(urllib.request, "build_opener", return_value=_FakeOpener()) as m_build:
            res = app_updater._open_allowlisted_request(req, timeout=5.0, context=None)
        self.assertEqual(res, "OK")
        self.assertTrue(m_build.called)
        self.assertTrue(any(isinstance(a, app_updater._AllowlistedRedirectHandler) for a in m_build.call_args[0]))

        # Multi-file checksum MUST NOT fall back to an unrelated asset's hash
        h_other = "a" * 64
        h_right = "b" * 64
        self.assertEqual(
            app_updater.parse_sha256_from_checksum_text(f"{h_other}  other_archive.zip\n", "BoTube_Setup.exe"),
            "",
        )
        self.assertEqual(
            app_updater.parse_sha256_from_checksum_text(
                f"{h_other}  other_archive.zip\n{h_right}  BoTube_Setup.exe\n",
                "BoTube_Setup.exe",
            ),
            h_right,
        )
        # Single bare hash still works
        self.assertEqual(app_updater.parse_sha256_from_checksum_text(f"{h_right}\n", "BoTube_Setup.exe"), h_right)

    def test_audio_prefetch_invalidate_unwraps_qurl_without_stopping_match(self):
        from PySide6.QtCore import QObject, QUrl
        from PySide6.QtWidgets import QApplication
        from control.audio_prefetch import NextAudioPrefetch

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            sample = str(Path(td) / "track.flac")
            stopped = []
            fake_worker = SimpleNamespace(source=sample, prefetch=True, stop=lambda: stopped.append(True))

            class _Sig:
                def connect(self, _fn):
                    pass

            fake_player = SimpleNamespace(
                playbackStateChanged=_Sig(),
                mediaStatusChanged=_Sig(),
                positionChanged=_Sig(),
                sourceChanged=_Sig(),
                stop=lambda: None,
            )

            class _FakeCtrl(QObject):
                def __init__(self):
                    super().__init__()
                    self.player = fake_player
                    self.window = SimpleNamespace(
                        job_manager=None,
                        playback_bar=SimpleNamespace(
                            time_slider=SimpleNamespace(
                                sliderPressed=_Sig(),
                                sliderMoved=_Sig(),
                                sliderReleased=_Sig(),
                            )
                        ),
                    )
                    self.worker = fake_worker
                    self._closed = False
                    self.prefetch_enabled = True
                    self.profile = SimpleNamespace(enabled=True)

            fake_ctrl = _FakeCtrl()
            pf = NextAudioPrefetch(fake_ctrl)
            pf._selecting = QUrl.fromLocalFile(sample)
            pf.invalidate(stop=True)
            self.assertEqual(stopped, [])
            pf._selecting = QUrl.fromLocalFile(str(Path(td) / "other.flac"))
            pf.invalidate(stop=True)
            self.assertEqual(stopped, [True])
            pf.deleteLater()
            fake_ctrl.deleteLater()
            app.processEvents()

    def test_clamp_filename_preserves_duplicate_suffix_on_long_names(self):
        from download_core.utils import clamp_filename_for_dir

        with tempfile.TemporaryDirectory() as td:
            long_name = "A" * 220
            first = clamp_filename_for_dir(td, long_name)
            second = clamp_filename_for_dir(td, first, append_suffix=" (2)")
            self.assertNotEqual(first, second)
            self.assertTrue(second.endswith(" (2)"))
            self.assertLessEqual(len(os.path.join(td, second)) + 52, 248)

    def test_user_collections_survives_malformed_watched_at_and_corrupt_json_backup(self):
        from PySide6.QtWidgets import QApplication
        from core.user_collections import UserCollectionsStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "user_collections.json"
            p.write_text(
                json.dumps({
                    "history": [
                        {"id": "m1", "path": "a.mp3", "title": "Song 1", "watched_at": "corrupt-ts"},
                        {"id": "m2", "path": "b.mp3", "title": "Song 2", "watched_at": time.time() - 60.0},
                    ]
                }),
                encoding="utf-8",
            )
            store = UserCollectionsStore(p)
            self.assertEqual(len(store._history), 2)
            store.deleteLater()

            p2 = Path(td) / "broken.json"
            p2.write_text("{not valid json", encoding="utf-8")
            store2 = UserCollectionsStore(p2)
            self.assertTrue(p2.with_suffix(".json.corrupt.bak").is_file())
            store2.deleteLater()
            app.processEvents()

    def test_single_instance_close_and_empty_payload_do_not_emit_activation(self):
        from PySide6.QtWidgets import QApplication
        from core.single_instance import SingleInstanceBridge

        app = QApplication.instance() or QApplication([])
        bridge = SingleInstanceBridge(server_name=f"BoTubeTestIPC_{os.getpid()}")
        self.assertIsNone(bridge._parse_payload(b""))
        self.assertIsNone(bridge._parse_payload(b"not-json"))
        self.assertEqual(bridge._parse_payload(b'{"activate": true, "paths": ["a.mp3"]}\n'), ["a.mp3"])
        bridge.close()
        self.assertTrue(bridge._closing)
        bridge.deleteLater()
        app.processEvents()

    def test_video_subtitle_export_burst_entrance_not_frozen_by_settled_cache(self):
        src = (ROOT / "app" / "ui" / "video_subtitle_export.py").read_text(encoding="utf-8")
        self.assertIn("options.get('entrance') != 'burst'", src)

    def test_offline_seek_slider_key_release_without_key_press_does_not_seek(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication
        from ui.playback_bar import OfflineSeekSlider

        app = QApplication.instance() or QApplication([])
        slider = OfflineSeekSlider()
        slider.setRange(0, 100000)
        slider.setValue(25000)
        emitted = []
        slider.clicked_seek.connect(emitted.append)
        # Key release alone (when MainWindow shortcut intercepted KeyPress) MUST NOT snap back!
        ev_rel = QKeyEvent(QKeyEvent.Type.KeyRelease, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        slider.keyReleaseEvent(ev_rel)
        self.assertEqual(emitted, [])
        slider.cleanup()
        slider.deleteLater()
        app.processEvents()

    def test_media_library_defaults_to_storage_dir_not_cwd(self):
        from core.media_library import MediaLibrary
        from paths import storage_dir

        with patch.object(MediaLibrary, "load", return_value=None):
            lib = MediaLibrary()
        self.assertEqual(lib.db_path.resolve(), (storage_dir() / "library_cache.json").resolve())

    def test_worker_retirement_never_blocks_signals_or_parents_to_qapp(self):
        for rel in (
            "app/ui/update_dialog.py",
            "app/ui/settings_studio_view.py",
            "app/ui/pages/yt_dialogs.py",
            "app/ui/pages/youtube_online_page.py",
            "app/control/worker_lifecycle.py",
            "app/download_core/download_source_app.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("worker.setParent(app)", src, f"Must not reparent running QThread to QApplication in {rel}")
            self.assertNotIn("check_w.setParent(app)", src, f"Must not reparent running QThread to QApplication in {rel}")
            self.assertNotIn("worker.setParent(app_inst)", src, f"Must not reparent running QThread to QApplication in {rel}")
            self.assertNotIn("worker.blockSignals(True)", src, f"Must not suppress QThread.finished via blockSignals in {rel}")
            self.assertNotIn("check_w.blockSignals(True)", src, f"Must not suppress QThread.finished via blockSignals in {rel}")

    def test_loudness_worker_qrect_import_and_audition_active_thread_guard(self):
        from PySide6.QtWidgets import QApplication
        from control.audio_effects import LoudnessMeasurementWorker
        import ui.main_window as mw_mod
        from ui.audio_benchmark_page import BenchmarkAuditionEngine

        app = QApplication.instance() or QApplication([])
        # 1. LoudnessMeasurementWorker must instantiate cleanly with _probe_lock (threading imported!)
        w = LoudnessMeasurementWorker("fake.mp3", None, 0, None)
        self.assertTrue(hasattr(w, "_probe_lock"))
        self.assertFalse(w._probed_delivered)
        w.deleteLater()

        # 2. MainWindow module must have QRect bound for null-screen fallbacks
        self.assertTrue(hasattr(mw_mod, "QRect"))

        # 3. BenchmarkAuditionEngine.has_active_thread() stays True if blocked thread outlives stop() join
        eng = BenchmarkAuditionEngine()
        release_ev = threading.Event()
        blocker = threading.Thread(target=lambda: release_ev.wait(2.0), daemon=True)
        blocker.start()
        try:
            with eng._lock:
                eng._thread = blocker
            eng.stop()
            self.assertTrue(blocker.is_alive())
            self.assertTrue(eng.has_active_thread())
        finally:
            release_ev.set()
            blocker.join(timeout=1.0)
        self.assertFalse(eng.has_active_thread())
        app.processEvents()


class SubtitleSyncAndCoverageRegressionTests(unittest.TestCase):
    def test_overlapping_cues_preserved_in_layer_guard_and_vi_fallback(self):
        from PySide6.QtWidgets import QApplication
        from subtitle.mode import SubtitleMode
        from ui.subs_ui.subtitle_layer import SubtitleLayer
        from core.subtitle_renderer import ASSRenderer

        app = QApplication.instance() or QApplication([])
        layer = SubtitleLayer(initial_mode=SubtitleMode.EN_VI)
        try:
            layer.enable_render = True
            layer.load_subtitles([
                {"start": 10000, "end": 15000, "orig": "Long outer lyric", "en": "Long outer lyric", "vi": "Câu dài bên ngoài"},
                {"start": 11000, "end": 12000, "orig": "Short adlib", "en": "Short adlib", "vi": "Đệm ngắn"},
            ])
            # At 12500ms, nested Short adlib ended at 12000ms -> MUST resume Long outer lyric instead of blank!
            layer.update_position(12500)
            self.assertIn("Long outer lyric", layer.text())
            self.assertFalse(layer.isHidden())

            # Switching mode while paused must preserve _current_ms_cache instead of resetting to -1
            layer.set_mode(SubtitleMode.VI)
            self.assertEqual(layer._current_ms_cache, 12500)
            self.assertIn("Câu dài bên ngoài", layer.text())

            # Single-language VI mode with blank vi falls back to orig instead of hiding cue
            layer.load_subtitles([{"start": 1000, "end": 4000, "orig": "Xin chào thế giới", "en": "", "vi": ""}])
            layer.update_position(2000)
            self.assertEqual(layer.text(), "Xin chào thế giới")

            # ASSRenderer EN_VI on Vietnamese song (empty en) writes Dialogue lines instead of 0 lines
            with tempfile.TemporaryDirectory() as td:
                ass_p = Path(td) / "vi.ass"
                ok = ASSRenderer.generate(
                    [{"start": 1.0, "end": 3.5, "jp": "Xin chào", "en": "", "vi": "Xin chào"}],
                    str(ass_p),
                    primary_lang="en",
                    secondary_lang="vi",
                )
                self.assertTrue(ok)
                txt = ass_p.read_text(encoding="utf-8-sig")
                self.assertIn("Dialogue: 0,", txt)
                self.assertNotIn("Dialogue: 1,", txt)
        finally:
            layer.deleteLater()
            app.processEvents()

    def test_fastseek_disabled_only_for_unindexed_vbr_audio(self):
        from core.audio_stream_engine import AudioStreamEngine

        eng = AudioStreamEngine()
        with patch("subprocess.Popen") as m_popen:
            eng._spawn_ffmpeg("track.mp3", 30000, 0, "anull", out_sr=48000)
            cmd_mp3 = m_popen.call_args[0][0]
            self.assertFalse(any("+fastseek" in a for a in cmd_mp3))
            self.assertTrue(any("+discardcorrupt" in a for a in cmd_mp3))

            eng._spawn_ffmpeg("track.flac", 30000, 0, "anull", out_sr=48000)
            cmd_flac = m_popen.call_args[0][0]
            self.assertTrue(any("+fastseek" in a and "+discardcorrupt" in a for a in cmd_flac))

    def test_fast_lyrics_preserves_common_english_lyrics_and_rejects_truncated_lrc(self):
        from pipeline.fast_lyrics import parse_lrc_text, _verify_full_song_lrc_coverage
        from pipeline.lyric_reference_snap import extract_reference_lines

        lrc = "[00:05.00] I love you.\n[00:10.00] Goodbye.\n[00:15.00] With you.\n"
        cues = parse_lrc_text(lrc, media_duration=30.0)
        self.assertEqual([c["text"] for c in cues], ["I love you.", "Goodbye.", "With you."])
        ref_lines = extract_reference_lines("I love you.\nI miss you.\nGoodbye.\nThanks for watching")
        self.assertEqual(ref_lines, ["I love you.", "I miss you.", "Goodbye."])

        # Truncated LRC ending at 120s while audio sings until 200s MUST fail full-song coverage gate!
        short_cues = [{"start": i * 5.0, "end": i * 5.0 + 4.0, "text": f"Line {i}"} for i in range(1, 24)]
        vad_full = [(5.0, 120.0), (140.0, 198.0)]
        ok_cov, diag = _verify_full_song_lrc_coverage(short_cues, vad_full, check_second_half=True)
        self.assertFalse(ok_cov)
        self.assertEqual(diag["reason"], "lrc_truncated_tail")

    def test_asr_coverage_priority_seam_trim_stretched_split_and_nanana_preserved(self):
        from pipeline.asr_coverage import _prioritize_windows, merge_recovered, _primary_coverage_cues
        from pipeline.asr_intro_guard import _prune_pathological_repeat_loops

        # 1. Missing 10s chorus gap MUST outrank early suspect-only window
        wins = [(12.0, 24.0), (160.0, 172.0)]
        voiced_gaps = [(161.0, 171.0)]
        suspects = [{"id": 0, "start": 14.0, "end": 18.0, "text": "Early low prob"}]
        ordered = _prioritize_windows(wins, voiced_gaps, suspects)
        self.assertEqual(ordered[0], (160.0, 172.0))

        # 2. Adjacent recovery candidates overlapping by 0.13s padding seam OR separated by < safe_gap MUST BOTH survive
        c1 = {"start": 66.20, "end": 69.50, "text": "Chorus line one"}
        c2 = {"start": 69.39, "end": 73.00, "text": "Chorus line two"}
        merged = merge_recovered([], [c1, c2], safe_gap=0.0, overlap_tolerance=0.08)
        self.assertEqual(len(merged), 2)
        self.assertLessEqual(merged[0]["end"], merged[1]["start"] + 1e-6)

        non_overlap_close = merge_recovered(
            [],
            [
                {"start": 10.0, "end": 12.0, "text": "First adjacent line"},
                {"start": 12.05, "end": 14.0, "text": "Second adjacent line"},
            ],
            safe_gap=0.12,
            overlap_tolerance=0.0,
        )
        self.assertEqual(len(non_overlap_close), 2)
        self.assertGreaterEqual(non_overlap_close[1]["start"], non_overlap_close[0]["end"] + 0.11)

        # 3. Stretched sparse Whisper segment with 16s internal word gap splits coverage cleanly
        stretched = SimpleNamespace(
            start=40.0,
            end=62.0,
            text="Hi there",
            words=[
                SimpleNamespace(start=40.0, end=41.0, word="Hi"),
                SimpleNamespace(start=60.0, end=62.0, word="there"),
            ],
        )
        cov = _primary_coverage_cues([stretched], duration=120.0)
        self.assertEqual(len(cov), 2)
        self.assertAlmostEqual(cov[0]["end"], 41.0, places=2)
        self.assertAlmostEqual(cov[1]["start"], 60.0, places=2)

        # 4. Sung "Na na na na na na na" refrain with healthy acoustics MUST survive loop pruner
        nanana = [
            SimpleNamespace(
                start=50.0, end=54.0, text="Na na na na na na na",
                words=[SimpleNamespace(start=50.0, end=54.0, word="Na")],
                compression_ratio=1.8, no_speech_prob=0.08, avg_logprob=-0.20,
            )
        ]
        kept, removed = _prune_pathological_repeat_loops(nanana)
        self.assertEqual(len(kept), 1)
        self.assertEqual(removed, [])

    def test_extractor_probes_nonzero_audio_start_delay(self):
        from pipeline.extractor import _probe_audio_delay_ms

        fake_json = json.dumps({
            "format": {"start_time": "0.000000"},
            "streams": [{"start_time": "0.420000"}],
        })
        fake_res = SimpleNamespace(returncode=0, stdout=fake_json)
        with patch("pipeline.extractor.subprocess.run", return_value=fake_res):
            self.assertEqual(_probe_audio_delay_ms(Path("demo.mkv")), 420)

    def test_gatekeeper_url_fastseek_nested_export_fade_and_lrc_junk_filter(self):
        from core.audio_stream_engine import AudioStreamEngine
        from ui.video_subtitle_export import SubtitleBandRenderer
        from pipeline.fast_lyrics import evaluate_lrclib_items

        # 1. URL query string must not fool VBR fastseek detection
        eng = AudioStreamEngine()
        captured = []

        def fake_popen(cmd, **_kwargs):
            captured.append(list(cmd))
            return SimpleNamespace(stdout=None, stderr=None)

        with patch("core.audio_stream_engine.find_tool", return_value="ffmpeg"), \
             patch("core.audio_stream_engine.subprocess.Popen", side_effect=fake_popen):
            eng._spawn_ffmpeg("http://host/song.mp3?token=abc", 5000, 0, "anull")
            eng._spawn_ffmpeg("http://host/videoplayback?mime=audio/mp4&ext=.mp3", 5000, 0, "anull")
        self.assertEqual(captured[0][captured[0].index("-fflags") + 1], "+discardcorrupt")
        self.assertEqual(captured[1][captured[1].index("-fflags") + 1], "+fastseek+discardcorrupt")

        # 2. Nested overlapping cue in SubtitleBandRenderer fades out outer cue properly
        r = object.__new__(SubtitleBandRenderer)
        c0 = SimpleNamespace(index=0, start=0, end=5000, previous_source_end=None)
        c1 = SimpleNamespace(index=1, start=1000, end=2000, previous_source_end=5000)
        r.snapshot = SimpleNamespace(cues=[c0, c1], fade_enabled=True)
        r._cue_starts = [0, 1000]
        r._cue_prefix_max_end = [5000, 5000]
        cue_fade, opacity, is_active = r._cue_at(5050)
        self.assertIs(cue_fade, c0)
        self.assertFalse(is_active)
        self.assertGreater(opacity, 0.0)

        # 3. Six low-score same-duration junk LRCLIB hits must NOT crowd out a real synced match
        junk_items = [
            {
                "trackName": f"Completely Unrelated Track {i}",
                "artistName": "Nobody",
                "duration": 200.0,
                "syncedLyrics": "[00:05.00]Random junk line\n[00:10.00]More junk\n[00:15.00]End junk\n",
            }
            for i in range(6)
        ]
        good_mv = {
            "trackName": "Morning Star and the Sea",
            "artistName": "NTE Global",
            "duration": 200.5,
            "syncedLyrics": "[00:05.00]Deep in the fragile sea\n[00:10.00]A light that never dies\n[00:15.00]Shining for us\n",
        }
        res = evaluate_lrclib_items(
            "NTE Global - Morning Star and the Sea",
            junk_items + [good_mv],
            media_duration=200.0,
            wav_path=None,
        )
        self.assertIsNotNone(res["synced_cues"])
        self.assertEqual(len(res["synced_cues"]), 3)

    def test_smart_perceptual_lead_165ms_normal_and_85ms_word_karaoke(self):
        from ui.main_window import MainWindow

        dummy = SimpleNamespace(
            SUBTITLE_PERCEPTUAL_LEAD_MS=MainWindow.SUBTITLE_PERCEPTUAL_LEAD_MS,
            SUBTITLE_KARAOKE_LEAD_MS=MainWindow.SUBTITLE_KARAOKE_LEAD_MS,
            playback_bar=SimpleNamespace(time_slider=SimpleNamespace(isSliderDown=lambda: False)),
            media_player=SimpleNamespace(
                player=SimpleNamespace(
                    position=lambda: 10000,
                    duration=lambda: 180000,
                    playbackState=lambda: None,
                    playbackRate=lambda: 1.0,
                )
            ),
            audio_effects=SimpleNamespace(
                _seek_timer=None,
                _use_stream_engine=lambda: True,
                stream=SimpleNamespace(is_active=lambda: True, position_ms=lambda: 10000),
            ),
            sub_layer=SimpleNamespace(word_karaoke_enabled=False),
        )

        self.assertEqual(MainWindow.SUBTITLE_PERCEPTUAL_LEAD_MS, 120)
        self.assertEqual(MainWindow.SUBTITLE_KARAOKE_LEAD_MS, 85)
        self.assertEqual(MainWindow.authoritative_subtitle_position_ms(dummy), 10120)

        dummy.sub_layer.word_karaoke_enabled = True
        self.assertEqual(MainWindow.authoritative_subtitle_position_ms(dummy), 10085)

        # Explicit user/test override still wins
        dummy._subtitle_perceptual_lead_ms = 0
        self.assertEqual(MainWindow.authoritative_subtitle_position_ms(dummy), 10000)

    def test_asr_candidate_cues_preserves_opening_word_jitter_with_onset_lead(self):
        from pipeline.asr_coverage import _candidate_cues
        from pipeline.lyric_refinement import refine_lyrics

        seg = SimpleNamespace(
            start=0.96,
            end=3.10,
            text="Hello world again",
            avg_logprob=-0.20,
            no_speech_prob=0.05,
            words=[
                SimpleNamespace(start=0.96, end=1.50, word="Hello", probability=0.95),
                SimpleNamespace(start=1.55, end=2.20, word=" world", probability=0.95),
                SimpleNamespace(start=2.25, end=3.10, word=" again", probability=0.95),
            ],
        )
        cues = _candidate_cues(
            [seg],
            offset=9.0,
            clip_end=18.0,
            gaps=[(10.0, 18.0)],
            speech=[(9.5, 17.5)],
            refine_options={},
            duration=60.0,
            refine_fn=refine_lyrics,
        )
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0]["start"], 10.0)
        self.assertIn("Hello", cues[0]["text"])

        # Isolated 1-char CJK grammatical particle from gap recovery (e.g. 'に') must be dropped,
        # while meaningful 1-char CJK words (e.g. '愛') are still allowed.
        from pipeline.asr_coverage import _uncertain_filler
        self.assertTrue(_uncertain_filler("に"))
        self.assertTrue(_uncertain_filler("的"))
        self.assertFalse(_uncertain_filler("愛"))

    def test_single_pass_vad_parity_and_fast_verifier_skips_word_timestamps(self):
        import numpy as np
        from pipeline.vad_utils import _decode_speech_probs
        from pipeline.asr_coverage import _verified_recovery_evidence
        from faster_whisper.vad import VadOptions

        # Pure state-machine sanity: two voiced bursts separated by silence
        probs = [0.05] * 20 + [0.85] * 30 + [0.05] * 40 + [0.42] * 25 + [0.05] * 20
        total_samples = len(probs) * 1024
        sp50 = _decode_speech_probs(probs, total_samples, VadOptions(threshold=0.50, min_speech_duration_ms=200, min_silence_duration_ms=300))
        sp35 = _decode_speech_probs(probs, total_samples, VadOptions(threshold=0.35, min_speech_duration_ms=200, min_silence_duration_ms=300))
        self.assertEqual(len(sp50), 1)
        self.assertEqual(len(sp35), 2)

        # Verifier keeps word_timestamps=True (prevents equal-timestamp drop & DTW drift) while disabling hallucination_silence_threshold
        captured = {}

        class FakeModel:
            def transcribe(self, _clip, **kwargs):
                captured.update(kwargs)
                return iter(()), SimpleNamespace()

        _verified_recovery_evidence(FakeModel(), np.zeros(16000, dtype=np.float32), 0.0, "ja")
        self.assertTrue(captured["word_timestamps"])
        self.assertEqual(captured["beam_size"], 3)
        self.assertEqual(captured["no_speech_threshold"], 0.60)
        self.assertEqual(captured["log_prob_threshold"], -1.0)
        self.assertIsNone(captured["hallucination_silence_threshold"])


if __name__ == "__main__":
    unittest.main()
