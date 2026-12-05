"""Tests for atomic UTF-8 settings, clean app identity, single-instance IPC, and Audio Hi-Fi Stage."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from core.atomic_json import read_json_utf8, write_json_atomic
from core.media_library import MediaMetadata
from core.single_instance import SingleInstanceBridge, extract_cli_media_paths
from tools.ui_preview import isolated_window
from ui.audio_hifi_stage import AudioHiFiStage, resolve_audio_cover_path
from ui.i18n import set_language

ROOT = Path(__file__).resolve().parents[1]


class AtomicJsonAndIdentityTests(unittest.TestCase):
    def test_atomic_utf8_preserves_vietnamese_download_settings_and_recovers_corrupt(self):
        with tempfile.TemporaryDirectory(prefix="botube-atomic-") as td:
            p = Path(td) / "setting.json"
            payload = {
                "download": {
                    "path": r"D:\Nhạc Việt\Hi-Fi\Tuyển Tập Vàng",
                    "format": "Video MKV",
                    "quality": "Original (Best)",
                },
                "appearance": {"font_size": 24, "mode": "en_vi"},
            }
            write_json_atomic(p, payload)
            # No leftover temp files in directory
            self.assertEqual([f.name for f in Path(td).iterdir()], ["setting.json"])

            loaded = read_json_utf8(p)
            self.assertEqual(loaded["download"]["path"], r"D:\Nhạc Việt\Hi-Fi\Tuyển Tập Vàng")
            self.assertEqual(loaded["appearance"]["font_size"], 24)

            # Corrupt file falls back cleanly without crashing
            bad = Path(td) / "corrupt.json"
            bad.write_text("{broken json", encoding="utf-8")
            self.assertEqual(read_json_utf8(bad, default={"ok": True}), {"ok": True})

            # Missing file returns default
            self.assertEqual(read_json_utf8(Path(td) / "missing.json"), {})

    def test_run_app_keeps_botube_identity_and_wires_single_instance(self):
        src = (ROOT / "app" / "run_app.py").read_text(encoding="utf-8")
        self.assertIn('app.setApplicationName("BoTube")', src)
        self.assertIn('app.setOrganizationName("BoTube Studio")', src)
        self.assertNotIn("MyVideoPlayer", src)
        self.assertNotIn("MyMediaPlayerGroup", src)
        self.assertIn("SingleInstanceBridge", src)
        self.assertIn("extract_cli_media_paths", src)


class SingleInstanceAndHiFiStageTests(unittest.TestCase):
    def test_single_instance_local_ipc_handoff_and_cli_arg_extraction(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="botube-ipc-") as td:
            root = Path(td)
            f_flac = root / "hi_res.flac"
            f_flac.write_bytes(b"fLaC")
            f_txt = root / "readme.txt"
            f_txt.write_text("ignore", encoding="utf-8")
            sub_dir = root / "AlbumFolder"
            sub_dir.mkdir()

            extracted = extract_cli_media_paths(
                ["BoTube.exe", "--flag", str(f_flac), str(f_flac), str(f_txt), str(sub_dir), str(root / "nope.mp4")]
            )
            self.assertEqual(len(extracted), 2)
            self.assertTrue(extracted[0].lower().endswith("hi_res.flac"))
            self.assertTrue(extracted[1].lower().endswith("albumfolder"))

            server_name = f"BoTube.TestIPC.{uuid.uuid4().hex[:12]}"
            primary = SingleInstanceBridge(server_name=server_name)
            secondary = SingleInstanceBridge(server_name=server_name)
            received: list[list[str]] = []
            try:
                self.assertFalse(secondary.try_handoff([str(f_flac)], timeout_ms=120))
                self.assertTrue(primary.start_listening())
                self.assertTrue(primary.is_listening)

                received_done = False

                def _on_act(paths):
                    nonlocal received_done
                    received.append(list(paths))
                    received_done = True

                primary.activation_requested.connect(_on_act)
                child_code = (
                    "from PySide6.QtCore import QCoreApplication\n"
                    "from core.single_instance import SingleInstanceBridge\n"
                    "a = QCoreApplication([])\n"
                    f"b = SingleInstanceBridge(server_name={server_name!r})\n"
                    f"ok = b.try_handoff([{str(f_flac)!r}], timeout_ms=2500)\n"
                    "print('HANDOFF_OK' if ok else 'HANDOFF_FAIL')\n"
                )
                env = dict(
                    os.environ,
                    PYTHONPATH=f"{ROOT}{os.pathsep}{ROOT / 'app'}",
                    QT_QPA_PLATFORM="offscreen",
                )
                proc = subprocess.Popen(
                    [sys.executable, "-c", child_code],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                # Pump Qt events explicitly instead of QEventLoop.exec() so any stale QEvent.Quit
                # posted by an earlier MainWindow test cannot abort the server event loop early.
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and (not received_done or proc.poll() is None):
                    app.processEvents()
                    time.sleep(0.01)
                out, err = proc.communicate(timeout=4)
                app.processEvents()
                self.assertEqual(proc.returncode, 0, err)
                self.assertIn("HANDOFF_OK", out)
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0], [str(f_flac)])
            finally:
                secondary.close()
                primary.close()

    def test_mainwindow_setting_utf8_safety_external_open_and_audio_hifi_stage(self):
        app = QApplication.instance() or QApplication([])
        with isolated_window() as (w, root):
            # 1. MainWindow setting.json preserves Vietnamese Download keys on save_config()
            dl_cfg = {
                "download": {
                    "path": r"D:\Nhạc Việt\Lossless 24-bit",
                    "format": "Video MKV",
                    "quality": "Original (Best)",
                },
                "appearance": {"font_size": 22},
            }
            write_json_atomic(w.settings_file, dl_cfg)
            w.config["font_size"] = 26
            w.save_config()
            reloaded = read_json_utf8(w.settings_file)
            self.assertEqual(reloaded["download"]["path"], r"D:\Nhạc Việt\Lossless 24-bit")
            self.assertEqual(reloaded["appearance"]["font_size"], 26)

            # 2. Create sample album folder with cover.jpg + audio file + video file
            album_dir = root / "AlbumHiFi"
            album_dir.mkdir(exist_ok=True)
            cover_path = album_dir / "cover.jpg"
            img = QImage(160, 160, QImage.Format.Format_RGB32)
            img.fill(QColor("#2D9D7E"))
            self.assertTrue(img.save(str(cover_path), "JPG"))

            flac_path = album_dir / "Midnight Jazz.flac"
            flac_path.write_bytes(b"fLaC0000")
            mp4_path = album_dir / "Music Video.mp4"
            mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42")

            audio_item = MediaMetadata(
                id="aud_1",
                path=str(flac_path),
                title="Midnight Jazz",
                artist="Blue Quartet",
                thumbnail=None,
                duration=245.0,
                mtime=100.0,
            )
            video_item = MediaMetadata(
                id="vid_1",
                path=str(mp4_path),
                title="Music Video",
                artist="Cinema",
                thumbnail=None,
                duration=180.0,
                mtime=200.0,
            )

            # Cover resolver automatically finds sibling cover.jpg
            self.assertEqual(resolve_audio_cover_path(audio_item), str(cover_path))

            # 3. Open external file via IPC helper & expand to Large mode -> AudioHiFiStage renders
            w.show()
            app.processEvents()
            opened = w.open_external_paths([str(flac_path)], bring_to_front=True)
            self.assertTrue(opened)
            self.assertIsNotNone(w.current_media_item)
            self.assertTrue(w.current_media_item.path.lower().endswith("midnight jazz.flac"))

            w.update_video_location("large")
            app.processEvents()
            stage: AudioHiFiStage = w.audio_hifi_stage
            self.assertTrue(stage.isVisible())
            # Video ownership invariant preserved!
            self.assertIs(w.video_display.parent(), w.video_container)
            self.assertEqual(stage.lbl_title.text(), "Midnight Jazz")
            self.assertIsNotNone(stage._cover_pixmap)

            # Live signal-path telemetry hook updates pills cleanly
            w._on_audio_signal_path_updated(
                "FLAC 96 kHz",
                "64-bit · Hi-Fi",
                "Exclusive 96 kHz",
                "Nguồn: FLAC · Lossless · 96 kHz\nXử lý: 64-bit Float\nĐầu ra: WASAPI Exclusive",
            )
            self.assertEqual(stage.pill_source.text(), "FLAC 96 kHz")
            self.assertEqual(stage.pill_dsp.text(), "64-bit · Hi-Fi")
            self.assertEqual(stage.pill_output.text(), "Exclusive 96 kHz")
            for pill in (stage.pill_source, stage.pill_dsp, stage.pill_output):
                qss = pill.styleSheet()
                self.assertNotIn("}}", qss)
                self.assertEqual(qss.count("{"), qss.count("}"))

            # English translation leaves zero Vietnamese on Hi-Fi stage
            set_language("en", persist=False)
            app.processEvents()
            self.assertEqual(stage.lbl_eyebrow.text(), "HI-FI AUDIO STAGE")
            self.assertIn("Source:", stage.signal_container.toolTip())
            set_language("vi", persist=False)
            app.processEvents()
            self.assertEqual(stage.lbl_eyebrow.text(), "PHÒNG NGHE HI-FI")

            # Render sanity check (cover + fallback vinyl disc both paint cleanly without errors)
            snap = stage.grab()
            self.assertFalse(snap.isNull())
            stage.set_cover_art(None)
            snap_disc = stage.grab()
            self.assertFalse(snap_disc.isNull())

            # Clicking stage toggles controls visibility
            was_bar_vis = w.playback_bar.isVisible()
            stage.clicked.emit()
            app.processEvents()
            self.assertNotEqual(w.playback_bar.isVisible(), was_bar_vis)
            stage.clicked.emit()
            app.processEvents()

            # 4. Switching to a video file immediately hides AudioHiFiStage
            w.current_media_item = video_item
            w._sync_audio_hifi_stage()
            app.processEvents()
            self.assertFalse(stage.isVisible())

            # 5. Switching back to audio in mini mode keeps AudioHiFiStage hidden
            w.current_media_item = audio_item
            w.update_video_location("mini")
            app.processEvents()
            self.assertFalse(stage.isVisible())


if __name__ == "__main__":
    unittest.main()
