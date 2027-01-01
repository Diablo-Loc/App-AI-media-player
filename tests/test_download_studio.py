"""Tests for Studio Download Engine & Lightweight DownloadPage Polish (preserving 1100x750 geometry)."""
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import PySide6.QtMultimedia  # noqa: F401  Keep QtMultimedia resident across ui_preview sys.modules patch.
import yt_dlp
from PySide6.QtWidgets import QPushButton

from tools.ui_preview import isolated_window, pump
from download_core.download_options import ORIGINAL, QUALITIES
from download_core.studio_download_engine import (
    FILE_PRINT_PREFIX,
    StudioDownloadWorker,
    StudioTitleWorker,
    audio_advice_text,
    build_studio_download_command,
    mark_ytdlp_updated,
    normalize_cookies_browser,
    normalize_quality_choice,
    resolve_ffmpeg_dir,
    resolve_ytdlp_executable,
    should_check_ytdlp_update,
)


class StudioDownloadEngineTests(unittest.TestCase):
    def test_mojibake_and_cookie_normalization(self):
        self.assertEqual(normalize_quality_choice("Original (Gi\u00e1\u00bb\u00af ngu\u00e1\u00bb\u201cn)"), ORIGINAL)
        self.assertEqual(normalize_quality_choice("original"), ORIGINAL)
        self.assertEqual(normalize_quality_choice("High (Opus)"), "High (Opus)")
        self.assertEqual(normalize_quality_choice("Standard (M4A-ACC)"), "Standard (M4A-ACC)")
        self.assertEqual(normalize_quality_choice("Extreme (320k)"), "Extreme (320k)")
        self.assertEqual(normalize_quality_choice("Low (128k)"), "Low (128k)")
        self.assertEqual(normalize_cookies_browser("EDGE"), "edge")
        self.assertEqual(normalize_cookies_browser("opera"), "")

    def test_command_builder_parses_all_combinations_and_prefers_opus_for_hifi(self):
        ff_dir = resolve_ffmpeg_dir()
        for fmt in ("Video MKV", "Video MP4", "Audio MP3"):
            for quality in QUALITIES:
                for auto_title in (False, True):
                    with self.subTest(fmt=fmt, quality=quality, auto_title=auto_title):
                        cmd = build_studio_download_command(
                            "yt-dlp.exe",
                            "downloads",
                            "100% Song",
                            "https://example.invalid/watch?v=x",
                            {"download": {"format": fmt, "quality": quality, "resolution": "2K"}},
                            auto_title=auto_title,
                            cookies_browser="edge",
                            ffmpeg_dir=ff_dir,
                        )
                        parsed = yt_dlp.parse_options(cmd[1:]).ydl_opts
                        self.assertEqual(cmd.count("https://example.invalid/watch?v=x"), 1)
                        self.assertEqual(cmd[-2], "--")
                        self.assertEqual(cmd.count("-o"), 1)
                        self.assertNotIn("--ignore-config", cmd)
                        self.assertEqual(parsed.get("cookiesfrombrowser"), ("edge", None, None, None))
                        if ff_dir:
                            self.assertEqual(parsed.get("ffmpeg_location"), ff_dir)
                        if auto_title:
                            self.assertIn("--windows-filenames", cmd)
                            self.assertTrue(cmd[cmd.index("-o") + 1].endswith("%(title).150B.%(ext)s"))
                        else:
                            self.assertTrue(cmd[cmd.index("-o") + 1].endswith("100%% Song.%(ext)s"))

        mkv_cmd = build_studio_download_command(
            "yt-dlp.exe", "downloads", "Track: Live?", "https://example.invalid/watch?v=a",
            {"download": {"format": "Video MKV", "quality": ORIGINAL, "resolution": "2K"}},
        )
        self.assertEqual(mkv_cmd[mkv_cmd.index("-S") + 1], "res,quality,acodec,asr,abr")
        self.assertTrue(mkv_cmd[mkv_cmd.index("-o") + 1].endswith("Track- Live-.%(ext)s"))

        mp4_orig = build_studio_download_command(
            "yt-dlp.exe", "downloads", "Track", "https://example.invalid/watch?v=a",
            {"download": {"format": "Video MP4", "quality": ORIGINAL, "resolution": "2K"}},
        )
        self.assertEqual(mp4_orig[mp4_orig.index("-S") + 1], "res,quality,acodec,asr,abr")

        mp4_std = build_studio_download_command(
            "yt-dlp.exe", "downloads", "Track", "https://example.invalid/watch?v=a",
            {"download": {"format": "Video MP4", "quality": "Standard (M4A-ACC)", "resolution": "1080p"}},
        )
        self.assertNotIn("-S", mp4_std)
        self.assertTrue(audio_advice_text("Video MKV", ORIGINAL))

        # Verify actual yt-dlp selector prefers VBR Opus 48 kHz over 128k AAC, Premium 256k, and lossless FLAC
        v_1440 = {"format_id": "v1440", "ext": "webm", "acodec": "none", "vcodec": "vp9", "height": 1440, "tbr": 8000, "url": "https://x/v", "protocol": "https"}
        a_140 = {"format_id": "140_aac", "ext": "m4a", "acodec": "mp4a.40.2", "vcodec": "none", "abr": 128.0, "asr": 44100, "quality": 3, "url": "https://x/140", "protocol": "https"}
        a_251 = {"format_id": "251_opus", "ext": "webm", "acodec": "opus", "vcodec": "none", "abr": 112.1, "asr": 48000, "quality": 3, "url": "https://x/251", "protocol": "https"}
        a_141 = {"format_id": "141_premaac", "ext": "m4a", "acodec": "mp4a.40.2", "vcodec": "none", "abr": 256.0, "asr": 44100, "quality": 4, "url": "https://x/141", "protocol": "https"}
        a_774 = {"format_id": "774_premopus", "ext": "webm", "acodec": "opus", "vcodec": "none", "abr": 256.0, "asr": 48000, "quality": 4, "url": "https://x/774", "protocol": "https"}
        a_flac = {"format_id": "flac", "ext": "flac", "acodec": "flac", "vcodec": "none", "abr": 950.0, "asr": 48000, "url": "https://x/flac", "protocol": "https"}

        def _pick(fmt, fmts):
            c = build_studio_download_command("yt-dlp.exe", "out", "S", "https://x/v", {"download": {"format": fmt, "quality": ORIGINAL, "resolution": "2K"}})
            opts = yt_dlp.parse_options(c[1:]).ydl_opts
            opts.update(quiet=True, no_warnings=True)
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.process_ie_result({"id": "v", "title": "T", "formats": [dict(f) for f in fmts]}, download=False)
                return [s["format_id"] for s in (info.get("requested_formats") or [info])]

        a_opus_noq = {"format_id": "opus_128", "ext": "webm", "acodec": "opus", "vcodec": "none", "abr": 128.0, "asr": 48000, "url": "https://x/op", "protocol": "https"}
        for fmt in ("Video MKV", "Video MP4"):
            self.assertEqual(_pick(fmt, [v_1440, a_140, a_251]), ["v1440", "251_opus"])
            self.assertEqual(_pick(fmt, [v_1440, a_140, a_251, a_141]), ["v1440", "141_premaac"])
            self.assertEqual(_pick(fmt, [v_1440, a_141, a_774]), ["v1440", "774_premopus"])
        self.assertEqual(_pick("Audio MP3", [a_opus_noq, a_flac]), ["flac"])

    def test_update_cooldown_and_frozen_ytdlp_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_exe = root / "yt-dlp.exe"
            fake_exe.write_bytes(b"X" * (1024 * 1024 + 10))
            stamp = root / "state.json"

            self.assertTrue(should_check_ytdlp_update(stamp, exe_path=fake_exe, now_ts=1000.0))
            mark_ytdlp_updated(stamp, now_ts=1000.0)
            self.assertFalse(should_check_ytdlp_update(stamp, exe_path=fake_exe, cooldown_sec=43200, now_ts=5000.0))
            self.assertTrue(should_check_ytdlp_update(stamp, exe_path=fake_exe, cooldown_sec=43200, now_ts=50000.0))

            bundle = root / "_internal"
            bundle.mkdir()
            (bundle / "yt-dlp.exe").write_bytes(b"Y" * (1024 * 1024 + 20))
            app_exe = root / "dist" / "BoTube.exe"
            app_exe.parent.mkdir()
            app_exe.write_bytes(b"exe")
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "_MEIPASS", str(bundle), create=True), \
                 patch.object(sys, "executable", str(app_exe)):
                resolved = resolve_ytdlp_executable()
                self.assertEqual(resolved, app_exe.parent / "yt-dlp.exe")
                self.assertTrue(resolved.is_file())

                # Program Files read-only install falls back to app_resources/bin/yt-dlp.exe
                from download_core.studio_download_engine import resolve_writable_ytdlp_executable
                with patch("download_core.studio_download_engine._dir_is_writable", return_value=False):
                    writable = resolve_writable_ytdlp_executable()
                    self.assertEqual(writable, app_exe.parent / "app_resources" / "bin" / "yt-dlp.exe")

                # Once a newer user-updated binary exists in app_resources/bin, resolve_ytdlp_executable prefers it
                user_bin = app_exe.parent / "app_resources" / "bin" / "yt-dlp.exe"
                user_bin.parent.mkdir(parents=True, exist_ok=True)
                user_bin.write_bytes(b"N" * (1024 * 1024 + 40))
                os.utime(user_bin, (time.time() + 10.0, time.time() + 10.0))
                self.assertEqual(resolve_ytdlp_executable(), user_bin)
                self.assertEqual(resolve_writable_ytdlp_executable(), user_bin)

    def test_studio_title_and_download_workers_handle_auto_title_and_errors(self):
        class FakeTitleProc:
            def __init__(self, rc, out, err=""):
                self.returncode = rc
                self._out = out
                self._err = err
            def communicate(self):
                return self._out, self._err
            def poll(self):
                return self.returncode
            def terminate(self):
                pass
            def wait(self, **kw):
                return self.returncode

        cmds = []
        def spawn_titles(cmd, **kw):
            cmds.append(cmd)
            if any("bad-link" in str(c) for c in cmd):
                return FakeTitleProc(1, "", "HTTP Error 403")
            return FakeTitleProc(0, "Artist: Song / Test\n")

        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "yt-dlp.exe"
            fake_exe.write_bytes(b"Z" * (1024 * 1024 + 5))
            worker = StudioTitleWorker(["https://example.invalid/ok", "https://example.invalid/bad-link"], cookies_browser="chrome")
            worker.ytdlp_exe = fake_exe
            titles, done = [], []
            worker.title_ready_signal.connect(titles.append)
            worker.finished_signal.connect(lambda ok, tot: done.append((ok, tot)))
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_titles):
                worker.run()
            self.assertEqual(titles, ["Artist- Song - Test"])
            self.assertEqual(done, [(1, 2)])
            self.assertIn("--cookies-from-browser", cmds[0])

            class FakeDlProc:
                def __init__(self, rc, out):
                    self.stdout = io.StringIO(out)
                    self.returncode = rc
                def wait(self):
                    return self.returncode
                def poll(self):
                    return self.returncode

            dl_cmds = []
            def spawn_dl(cmd, **kw):
                dl_cmds.append(cmd)
                if any("fail-item" in str(c) for c in cmd):
                    return FakeDlProc(1, "ERROR: blocked\n")
                return FakeDlProc(0, f"[download] 100% of 5.0MiB\n{FILE_PRINT_PREFIX}{td}/Resolved Song.mkv\n")

            dl = StudioDownloadWorker(
                ["https://example.invalid/fail-item", "https://example.invalid/good-item"],
                [],
                td,
                {"download": {"format": "Video MKV", "quality": ORIGINAL, "resolution": "2K"}},
                auto_title=True,
            )
            dl.ytdlp_exe = fake_exe
            rows, resolved_titles, finished = [], [], []
            dl.row_result_signal.connect(lambda idx, ok: rows.append((idx, ok)))
            dl.resolved_title_signal.connect(lambda idx, name: resolved_titles.append((idx, name)))
            dl.finished_signal.connect(finished.append)
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_dl):
                dl.run()
            self.assertEqual(rows, [(0, False), (1, True)])
            self.assertEqual(resolved_titles, [(1, "Resolved Song")])
            self.assertEqual(finished, [1])
            self.assertTrue(any("%(title).150B.%(ext)s" in c[c.index("-o") + 1] for c in dl_cmds))

            # Duplicate custom names disambiguation + mixed per-row auto_title
            dl_cmds.clear()
            dl2 = StudioDownloadWorker(
                ["https://example.invalid/1", "https://example.invalid/2", "https://example.invalid/3"],
                ["Track", "", "Track"],
                td,
                {"download": {"format": "Video MKV", "quality": ORIGINAL, "resolution": "2K"}},
                auto_title=False,
            )
            dl2.ytdlp_exe = fake_exe
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_dl):
                dl2.run()
            self.assertTrue(dl_cmds[0][dl_cmds[0].index("-o") + 1].endswith("Track.%(ext)s"))
            self.assertTrue(dl_cmds[1][dl_cmds[1].index("-o") + 1].endswith("%(title).150B.%(ext)s"))
            self.assertTrue(dl_cmds[2][dl_cmds[2].index("-o") + 1].endswith("Track (2).%(ext)s"))

    def test_real_ytdlp_exe_auto_title_progress_and_mkv_output(self):
        import http.server
        import socketserver
        import subprocess
        import threading
        exe = resolve_ytdlp_executable()
        ff_dir = resolve_ffmpeg_dir()
        if not exe.is_file() or not ff_dir:
            self.skipTest("Portable yt-dlp.exe + ffmpeg.exe required")
        ffmpeg = str(Path(ff_dir) / "ffmpeg.exe")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "source.mp4"
            out_dir = Path(td) / "out"
            out_dir.mkdir()
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=15:d=1",
                 "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1", "-c:v", "libx264", "-c:a", "aac", str(src)],
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            class QuietHandler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *a, **k):
                    super().__init__(*a, directory=td, **k)
                def log_message(self, *a):
                    pass

            with socketserver.TCPServer(("127.0.0.1", 0), QuietHandler) as httpd:
                port = httpd.server_address[1]
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                try:
                    url = f"http://127.0.0.1:{port}/source.mp4"
                    info_path = Path(td) / "info.json"
                    info_path.write_text(json.dumps({
                        "id": "e2e", "title": "Tiếng Việt: Song / 100%?", "webpage_url": url,
                        "extractor": "generic", "extractor_key": "Generic",
                        "formats": [{"format_id": "1", "ext": "mp4", "height": 720, "vcodec": "h264", "acodec": "aac", "url": url, "protocol": "http"}],
                    }), encoding="utf-8")
                    base = build_studio_download_command(
                        str(exe), str(out_dir), "", url,
                        {"download": {"format": "Video MKV", "quality": ORIGINAL, "resolution": "1080p"}},
                        auto_title=True, ffmpeg_dir=ff_dir,
                    )
                    res = subprocess.run(
                        [base[0], "--load-info-json", str(info_path)] + base[1:-2],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn("[download]", res.stdout)
                    self.assertIn(FILE_PRINT_PREFIX, res.stdout)
                    mkv_files = list(out_dir.glob("*.mkv"))
                    self.assertEqual(len(mkv_files), 1)
                finally:
                    httpd.shutdown()


class DownloadStudioUiTests(unittest.TestCase):
    def test_window_keeps_1100x750_geometry_and_original_download_layout_works(self):
        with isolated_window() as (window, root):
            page = window.download_page
            view = getattr(page, "studio_view", None)
            self.assertIsNotNone(view)

            # Original default window size 1100x750 MUST remain uninflated on every page
            window.resize(1100, 750)
            pump(40)
            self.assertEqual(window.size().width(), 1100)
            self.assertEqual(window.size().height(), 750)
            self.assertLessEqual(window.minimumSizeHint().height(), 680)
            self.assertLessEqual(page.minimumSizeHint().height(), 480)

            # Non-destructive on init
            before_cfg = copy.deepcopy(page.full_config)
            self.assertEqual(page.setting_menu.settings, before_cfg)

            window.content_stack.setCurrentWidget(page)
            pump(40)

            # One-click Hi-Fi pill in header selects Video MKV + Original
            view.btn_hifi_preset.click()
            pump(30)
            self.assertEqual(page.setting_menu.format_combo.currentText(), "Video MKV")
            self.assertEqual(page.setting_menu.quality_combo.currentText(), ORIGINAL)
            self.assertIn("MKV", view.btn_hifi_preset.text())

            # SettingMenu popup holds cookies selector & auto-refresh checkbox cleanly
            menu = page.setting_menu
            menu.show()
            pump(20)
            self.assertGreaterEqual(menu.height(), menu.minimumSizeHint().height())
            view.combo_cookies.setCurrentIndex(view.combo_cookies.findData("edge"))
            btn_save = menu.findChild(QPushButton, "btn_save")
            self.assertIsNotNone(btn_save)
            btn_save.click()
            pump(30)
            saved = json.loads(Path(page.settings_file).read_text(encoding="utf-8"))
            self.assertEqual(saved["download"]["cookies_browser"], "edge")
            self.assertTrue(saved["download"]["auto_refresh"])

            # 1-to-1 title alignment with middle failure + highlight persistence across multiple rows
            page.txt_links.setPlainText("https://example.invalid/1\nhttps://example.invalid/2\nhttps://example.invalid/3")
            page.txt_names.clear()
            save_dir = root / "dl-out"
            save_dir.mkdir()
            page.btn_toggle_path.setChecked(True)
            page.combo_path.setCurrentText(str(save_dir))
            pump(20)

            def fake_title_start(self_t):
                self_t.row_title_signal.emit(0, "Artist- Song 1", True)
                self_t.row_title_signal.emit(1, "", False)
                self_t.row_title_signal.emit(2, "Artist- Song 3", True)
                self_t.finished_signal.emit(2, 3)

            with patch.object(StudioTitleWorker, "start", fake_title_start):
                page.btn_get_name.click()
                pump(30)
            self.assertEqual(page.txt_names.toPlainText().splitlines(), ["Artist- Song 1", "", "Artist- Song 3"])

            started = []
            def fake_start(self_w):
                started.append((self_w.links, list(self_w.names), self_w.auto_title, self_w.cookies_browser))
                self_w.row_result_signal.emit(0, True)
                self_w.progress_signal.emit(1, 3)
                self_w.resolved_title_signal.emit(1, "Recovered Track 2")
                self_w.row_result_signal.emit(1, True)
                self_w.progress_signal.emit(2, 3)
                self_w.row_result_signal.emit(2, False)
                self_w.fail_signal.emit(1, 3)
                self_w.finished_signal.emit(2)

            spy_refresh = []
            page.manual_refresh_signal.connect(lambda: spy_refresh.append(True))
            with patch.object(StudioDownloadWorker, "start", fake_start):
                page.btn_start.click()
                pump(40)

            self.assertEqual(
                started,
                [(
                    ["https://example.invalid/1", "https://example.invalid/2", "https://example.invalid/3"],
                    ["Artist- Song 1", "", "Artist- Song 3"],
                    False,
                    "edge",
                )],
            )
            self.assertEqual(page.txt_names.toPlainText().splitlines(), ["Artist- Song 1", "Recovered Track 2", "Artist- Song 3"])
            self.assertEqual(spy_refresh, [True])
            self.assertFalse(getattr(window, "refresh_paused", False))

            # Row 0 highlight MUST survive subsequent setPlainText call from Row 1!
            from PySide6.QtGui import QTextCursor
            cur = QTextCursor(page.txt_names.document())
            cur.movePosition(QTextCursor.MoveOperation.Start)
            cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            self.assertEqual(cur.charFormat().foreground().color().name().lower(), "#77e0be")
            cur.movePosition(QTextCursor.MoveOperation.NextBlock)
            cur.movePosition(QTextCursor.MoveOperation.NextBlock)
            cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            self.assertEqual(cur.charFormat().foreground().color().name().lower(), "#f28b94")

    def test_sanitize_max_path_smart_retries_youtube_handoff_and_deleted_worker_crash_guard(self):
        from download_core.studio_download_engine import format_download_error
        from download_core.utils import clamp_filename_for_dir, sanitize_folder_name

        # 1. Sanitize edge cases: leading forbidden/dash, tabs/newlines, invisible chars, reserved names, deep MAX_PATH
        self.assertEqual(sanitize_folder_name(": Official MV / Test?"), "Official MV - Test-")
        self.assertEqual(sanitize_folder_name("Song\twith\nnewline\u200b\ufe0f"), "Song with newline")
        self.assertEqual(sanitize_folder_name("CON.mp4"), "video_CON.mp4")
        self.assertEqual(sanitize_folder_name("   ...---   "), "Video_Untitled")
        deep_dir = os.path.join("C:\\", "A" * 80, "B" * 80)
        clamped = clamp_filename_for_dir(deep_dir, "水" * 90 + " Very Long Anime Song Title")
        self.assertLessEqual(len(os.path.join(deep_dir, clamped)) + 52, 250)
        self.assertLessEqual(len(clamped.encode("utf-8")), 200)

        # 2. Smart retries in StudioDownloadWorker:
        #    (a) Browser cookie DPAPI lock -> retry without browser cookies
        #    (b) EmbedThumbnail postprocess failure -> retry without --embed-thumbnail
        #    (c) YouTube transient HTTP 403 -> retry with fallback player_client
        #    (d) Private video -> fail fast without retry, emitting actionable error
        class FakeDlProc:
            def __init__(self, rc, out):
                self.stdout = io.StringIO(out)
                self.returncode = rc
            def wait(self, **kw):
                return self.returncode
            def poll(self):
                return self.returncode
            def terminate(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "yt-dlp.exe"
            fake_exe.write_bytes(b"Z" * (1024 * 1024 + 5))

            # (a) Cookie DPAPI lock retry
            calls_a = []
            def spawn_cookie_fail(cmd, **kw):
                calls_a.append(list(cmd))
                if "--cookies-from-browser" in cmd:
                    return FakeDlProc(1, "ERROR: Failed to decrypt with DPAPI\n")
                return FakeDlProc(0, "[download] 100% of 2.0MiB\n")

            w_a = StudioDownloadWorker(
                ["https://www.youtube.com/watch?v=abc12345678"],
                ["Safe Song"],
                td,
                {"download": {"format": "Video MP4", "quality": ORIGINAL, "resolution": "1080p"}},
                cookies_browser="edge",
            )
            w_a.ytdlp_exe = fake_exe
            res_a = []
            w_a.finished_signal.connect(res_a.append)
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine._has_botube_cookie_vault", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_cookie_fail):
                w_a.run()
            self.assertEqual(res_a, [1])
            self.assertEqual(len(calls_a), 2)
            self.assertIn("--cookies-from-browser", calls_a[0])
            self.assertNotIn("--cookies-from-browser", calls_a[1])

            # (b) Thumbnail embed failure retry
            calls_b = []
            def spawn_thumb_fail(cmd, **kw):
                calls_b.append(list(cmd))
                if "--embed-thumbnail" in cmd:
                    return FakeDlProc(1, "ERROR: Postprocessing: EmbedThumbnail failed\n")
                return FakeDlProc(0, "[download] 100% of 2.0MiB\n")

            w_b = StudioDownloadWorker(
                ["https://www.youtube.com/watch?v=abc12345678"],
                ["Thumb Song"],
                td,
                {"download": {"format": "Video MP4", "quality": ORIGINAL, "resolution": "1080p"}},
            )
            w_b.ytdlp_exe = fake_exe
            res_b = []
            w_b.finished_signal.connect(res_b.append)
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_thumb_fail):
                w_b.run()
            self.assertEqual(res_b, [1])
            self.assertEqual(len(calls_b), 2)
            self.assertIn("--embed-thumbnail", calls_b[0])
            self.assertNotIn("--embed-thumbnail", calls_b[1])

            # (c) YouTube transient HTTP 403 -> client fallback retry
            calls_c = []
            def spawn_403_fail(cmd, **kw):
                calls_c.append(list(cmd))
                if "--extractor-args" not in cmd:
                    return FakeDlProc(1, "ERROR: unable to download video data: HTTP Error 403: Forbidden\n")
                return FakeDlProc(0, "[download] 100% of 2.0MiB\n")

            w_c = StudioDownloadWorker(
                ["https://www.youtube.com/watch?v=abc12345678"],
                ["403 Song"],
                td,
                {"download": {"format": "Video MP4", "quality": ORIGINAL, "resolution": "1080p"}},
            )
            w_c.ytdlp_exe = fake_exe
            res_c = []
            w_c.finished_signal.connect(res_c.append)
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_403_fail):
                w_c.run()
            self.assertEqual(res_c, [1])
            self.assertEqual(len(calls_c), 2)
            self.assertIn("--extractor-args", calls_c[1])

            # (d) Private video -> fails fast (1 attempt only) and emits raw error
            calls_d, errs_d = [], []
            def spawn_private_fail(cmd, **kw):
                calls_d.append(list(cmd))
                return FakeDlProc(1, "ERROR: [youtube] xyz: Private video. Sign in if you've been granted access\n")

            w_d = StudioDownloadWorker(
                ["https://www.youtube.com/watch?v=xyz12345678"],
                ["Private Song"],
                td,
                {"download": {"format": "Video MP4", "quality": ORIGINAL, "resolution": "1080p"}},
            )
            w_d.ytdlp_exe = fake_exe
            w_d.row_error_signal.connect(lambda idx, msg: errs_d.append((idx, msg)))
            with patch("download_core.studio_download_engine.should_check_ytdlp_update", return_value=False), \
                 patch("download_core.studio_download_engine.subprocess.Popen", side_effect=spawn_private_fail):
                w_d.run()
            self.assertEqual(len(calls_d), 1)
            self.assertEqual(len(errs_d), 1)
            self.assertIn("riêng tư", format_download_error(errs_d[0][1], "vi").lower())

        # 3. UI handoff sanitization + alignment + trailing blank lines + NO crash after QThread deleteLater!
        with isolated_window() as (window, root):
            page = window.download_page
            view = page.studio_view
            save_dir = root / "dl-safe"
            save_dir.mkdir()
            page.btn_toggle_path.setChecked(True)
            page.combo_path.setCurrentText(str(save_dir))
            pump(20)

            # Seed an existing auto-title link (empty txt_names), then hand off a dirty YouTube title
            page.txt_links.setPlainText("https://www.youtube.com/watch?v=11111111111")
            page.txt_names.clear()
            window._queue_download_from_youtube_online(
                "https://www.youtube.com/watch?v=22222222222",
                '【MV】Artist: "Song / Live?" | 100%* <HD>',
            )
            pump(30)
            links_now = page.txt_links.toPlainText().splitlines()
            names_now = page.txt_names.toPlainText().splitlines()
            self.assertEqual(len(links_now), 2)
            self.assertEqual(len(names_now), 2)
            self.assertEqual(names_now[0], "")
            # Must be sanitized immediately — zero Windows-illegal chars (: / ? * " < > |)
            for illegal in '\\/:*?"<>|':
                self.assertNotIn(illegal, names_now[1])

            # Duplicate handoff of same URL does not append duplicate row
            window._queue_download_from_youtube_online(
                "https://www.youtube.com/watch?v=22222222222",
                '【MV】Artist: "Song / Live?" | 100%* <HD>',
            )
            self.assertEqual(len(page.txt_links.toPlainText().splitlines()), 2)

            # Trailing blank lines in txt_names MUST NOT trigger false link/title mismatch error!
            page.txt_names.setPlainText(names_now[0] + "\n" + names_now[1] + "\n\n")
            captured_names = []
            def fake_start_real_finish(self_w):
                captured_names.append(list(self_w.names))
                self_w.row_error_signal.emit(0, "ERROR: Failed to decrypt with DPAPI")
                self_w.finished_signal.emit(0)
                self_w.finished.emit()

            with patch.object(StudioDownloadWorker, "start", fake_start_real_finish):
                page.btn_start.click()
                pump(80)  # Let WorkerOwner deleteLater() destroy the C++ QThread object!

            self.assertEqual(captured_names, [["", names_now[1]]])
            self.assertIn("DPAPI", page.lbl_status.toolTip())
            self.assertIn("Két Cookie", page.lbl_status.text())

            # CRITICAL CRASH REGRESSION: toggling path, changing folder, retranslating, stopping AFTER worker deleteLater
            # previously raised RuntimeError('Internal C++ object already deleted') -> sys.exit(1)!
            page.btn_toggle_path.click()
            pump(20)
            page.btn_toggle_path.click()
            pump(20)
            page.combo_path.setCurrentText(str(save_dir))
            pump(20)
            view.retranslate_ui("en")
            view.retranslate_ui("vi")
            view.stop_download()
            page.stop_download()
            pump(20)

            # Active download buffering: YouTube handoff while busy queues cleanly instead of clobbering editors
            with patch("ui.download_studio_view._is_worker_running", return_value=True):
                window._queue_download_from_youtube_online(
                    "https://www.youtube.com/watch?v=33333333333",
                    "Deferred: Track | 4K",
                )
            self.assertEqual(len(page.txt_links.toPlainText().splitlines()), 2)
            self.assertEqual(len(view._pending_external_queue), 1)
            view._flush_pending_external_queue()
            self.assertEqual(page.txt_links.toPlainText().splitlines(), ["https://www.youtube.com/watch?v=33333333333"])
            self.assertEqual(page.txt_names.toPlainText().splitlines(), ["Deferred- Track - 4K"])

            # Verify left-side app tooltips are removed across main sidebar, menu pin button, and YouTube left rail
            self.assertEqual(window.btn_menu.toolTip(), "")
            window._nav_pinned = True
            window._update_nav_pin_visual("en")
            self.assertEqual(window.btn_menu.toolTip(), "")
            for i in range(window.sidebar.count()):
                self.assertEqual(window.sidebar.item(i).toolTip(), "")
            window.sidebar.retranslate("en")
            for i in range(window.sidebar.count()):
                self.assertEqual(window.sidebar.item(i).toolTip(), "")
            yt = window.youtube_online_page
            yt.retranslate("en")
            yt.retranslate("vi")
            self.assertEqual(yt.btn_back_botube.toolTip(), "")
            self.assertEqual(yt.btn_account.toolTip(), "")
            self.assertEqual(yt._lbl_hifi_pill.toolTip(), "")
            for btn in yt.nav_buttons.values():
                self.assertEqual(btn.toolTip(), "")

    def test_download_updater_timeout_and_cookie_privacy_fixes(self):
        """Regression tests for audit findings:
        1. _run_ytdlp_update_step imports and calls update_ytdlp_one_click cleanly.
        2. Single-link timeout in StudioTitleWorker does not poison subsequent links.
        3. cookies_browser="" (Off) does NOT decrypt the DPAPI cookie vault.
        """
        from core.ytdlp_updater import YtdlpUpdateResult
        from download_core.studio_download_engine import (
            StudioDownloadWorker,
            StudioTitleWorker,
            _run_ytdlp_update_step,
        )
        from control.worker_lifecycle import OwnedProcesses

        # 1. _run_ytdlp_update_step calls update_ytdlp_one_click cleanly
        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "yt-dlp.exe"
            fake_exe.write_bytes(b"MZ" + b"\x00" * 64)
            logs: list[str] = []
            statuses: list[str] = []

            class _Sig:
                def __init__(self, out):
                    self.out = out
                def emit(self, msg):
                    self.out.append(msg)

            called_kwargs = {}
            def fake_one_click(target_exe=None, *, progress_cb=None, cancel_cb=None):
                called_kwargs["target_exe"] = target_exe
                called_kwargs["has_cancel"] = callable(cancel_cb)
                if progress_cb:
                    progress_cb("ok vi", "ok en")
                return YtdlpUpdateResult(status="up_to_date", old_version="2026.03.17", new_version="2026.03.17", vi_message="Up to date")

            with (
                patch("core.ytdlp_updater.update_ytdlp_one_click", side_effect=fake_one_click),
                patch("download_core.studio_download_engine.mark_ytdlp_updated") as m_mark,
            ):
                ok = _run_ytdlp_update_step(
                    fake_exe,
                    OwnedProcesses(),
                    _Sig(statuses),
                    _Sig(logs),
                    force=True,
                )
            self.assertTrue(ok)
            self.assertEqual(called_kwargs.get("target_exe"), fake_exe)
            self.assertTrue(called_kwargs.get("has_cancel"))
            self.assertTrue(m_mark.called)

        # 2. Single-link timeout in StudioTitleWorker must not set _processes.stopped for link #2
        class _FakeTimeoutProc:
            def __init__(self, should_timeout: bool):
                self.should_timeout = should_timeout
                self.returncode = 0
                self.killed = False
            def poll(self):
                return None if self.should_timeout else 0
            def terminate(self):
                self.killed = True
            def kill(self):
                self.killed = True
            def communicate(self, timeout=None):
                if self.should_timeout:
                    self.should_timeout = False
                    raise subprocess.TimeoutExpired(cmd=["yt-dlp"], timeout=timeout or 25)
                return ("Clean Second Video\n", "")
            def wait(self, timeout=None):
                return 0

        title_worker = StudioTitleWorker(
            [
                "https://www.youtube.com/watch?v=aaaaaaaaaaa",
                "https://www.youtube.com/watch?v=bbbbbbbbbbb",
            ],
            cookies_browser="",
        )
        rows = []
        title_worker.row_title_signal.connect(lambda idx, t, ok: rows.append((idx, t, ok)))
        procs_iter = iter([_FakeTimeoutProc(True), _FakeTimeoutProc(False)])
        with (
            patch("download_core.studio_download_engine.ensure_ytdlp_exists", return_value=True),
            patch("download_core.studio_download_engine._run_ytdlp_update_step", return_value=True),
            patch("download_core.studio_download_engine._popen_with_lock_retry", side_effect=lambda *a, **kw: next(procs_iter)),
            patch("core.youtube_online_client.read_cookie_vault_bytes") as m_read_vault,
        ):
            title_worker._run_titles()
        self.assertFalse(title_worker._processes.stopped)
        self.assertEqual(rows, [(0, "", False), (1, "Clean Second Video", True)])
        # 3. cookies_browser="" must NEVER decrypt DPAPI vault
        self.assertFalse(m_read_vault.called)


if __name__ == "__main__":
    unittest.main()
