"""Comprehensive tests for BoTube isolated YouTube Online Studio (v6.1.0)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from tools.ui_preview import isolated_window, pump  # Must precede MainWindow for clean Shiboken isolation

from core.youtube_online_client import (
    COOKIE_VAULT_SENTINEL,
    OnlineSubtitleCue,
    OnlineSubtitleTrack,
    OnlineVideoItem,
    OnlineWatchInfo,
    ResolvedStream,
    YouTubeOnlineClient,
    YouTubeOnlineProfileStore,
    _extract_items_from_payload,
    delete_cookie_vault,
    has_active_cookie_source,
    has_cached_ai_subtitles,
    has_cookie_vault,
    import_cookies_into_vault,
    is_bo_ai_subtitle_available,
    load_cached_ai_subtitles,
    parse_chapters_from_description,
    parse_duration_text,
    parse_json3_subtitles,
    parse_vtt_subtitles,
    parse_youtube_input,
    read_cookie_vault_bytes,
    save_cached_ai_subtitles,
    serialize_ai_segments_to_cues,
    validate_netscape_cookie_text,
)
from core.youtube_online_player import (
    OnlineAudioStreamEngine,
    OnlineVideoSurface,
    YouTubeOnlinePlaybackController,
    pick_best_video_stream,
)
from tests.test_ui_settings_and_i18n import _collect_leftover_vietnamese
from ui.i18n import set_language
from ui.pages.youtube_online_page import _YouTubeAccountDialog


class YouTubeOnlineCoreTests(unittest.TestCase):
    def test_parse_youtube_input_urls_and_ids(self):
        self.assertEqual(
            parse_youtube_input("dQw4w9WgXcQ"),
            {"kind": "video", "video_id": "dQw4w9WgXcQ"},
        )
        self.assertEqual(
            parse_youtube_input("https://youtu.be/dQw4w9WgXcQ?t=42"),
            {"kind": "video", "video_id": "dQw4w9WgXcQ", "playlist_id": ""},
        )
        self.assertEqual(
            parse_youtube_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"),
            {"kind": "video", "video_id": "dQw4w9WgXcQ", "playlist_id": "RDdQw4w9WgXcQ"},
        )
        self.assertEqual(
            parse_youtube_input("https://music.youtube.com/playlist?list=PL123456"),
            {"kind": "playlist", "playlist_id": "PL123456", "url": "https://music.youtube.com/playlist?list=PL123456"},
        )
        self.assertEqual(
            parse_youtube_input("https://www.youtube.com/channel/UC-9-kyTW8ZkZNDHQJ6FgpwQ"),
            {"kind": "channel", "channel_id": "UC-9-kyTW8ZkZNDHQJ6FgpwQ", "url": "https://www.youtube.com/channel/UC-9-kyTW8ZkZNDHQJ6FgpwQ"},
        )
        self.assertIsNone(parse_youtube_input("lofi hip hop radio"))
        self.assertIsNone(parse_youtube_input("https://example.com/watch?v=dQw4w9WgXcQ"))

    def test_subtitle_parsers_json3_and_vtt(self):
        json3_payload = json.dumps({
            "events": [
                {"tStartMs": 1000, "dDurationMs": 3000, "segs": [{"utf8": "Hello &amp; world"}]},
                {"tStartMs": 2500, "dDurationMs": 2000, "segs": [{"utf8": "Second line"}]},
            ]
        })
        cues = parse_json3_subtitles(json3_payload)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].text, "Hello & world")
        self.assertEqual(cues[0].end_ms, 2500)  # Trimmed cleanly against overlapping next cue
        self.assertEqual(cues[1].text, "Second line")

        vtt_text = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:03.500\n"
            "<i>Xin chào</i> BoTube\n\n"
            "00:00:04.000 --> 00:00:06.200\n"
            "Hi-Fi Online\n"
        )
        vtt_cues = parse_vtt_subtitles(vtt_text)
        self.assertEqual(len(vtt_cues), 2)
        self.assertEqual(vtt_cues[0].start_ms, 1000)
        self.assertEqual(vtt_cues[0].text, "Xin chào BoTube")
        self.assertEqual(vtt_cues[1].end_ms, 6200)

    def test_chapters_extraction_and_duration_parsing(self):
        self.assertEqual(parse_duration_text("3:45"), 225)
        self.assertEqual(parse_duration_text("1:02:05"), 3725)
        desc = "Tracklist:\n0:00 Intro\n01:30 Chorus Drop\n03:15 Acoustic Outro\n"
        chapters = parse_chapters_from_description(desc, duration_sec=240.0)
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0].title, "Intro")
        self.assertEqual(chapters[0].end_sec, 90.0)
        self.assertEqual(chapters[2].start_sec, 195.0)
        self.assertEqual(chapters[2].end_sec, 240.0)

    def test_innertube_2026_lockup_and_video_renderer_parser(self):
        payload = {
            "contents": [
                {
                    "videoRenderer": {
                        "videoId": "488ceQWoGGw",
                        "title": {"runs": [{"text": "Nắng Ấm Xa Dần"}]},
                        "ownerText": {"runs": [{"text": "Sơn Tùng M-TP", "navigationEndpoint": {"browseEndpoint": {"browseId": "UC123"}}}]},
                        "lengthText": {"simpleText": "3:12"},
                        "shortViewCountText": {"simpleText": "60M views"},
                    }
                },
                {
                    "lockupViewModel": {
                        "contentId": "eNvUS-6PTbs",
                        "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                        "contentImage": {
                            "thumbnailViewModel": {
                                "image": {"sources": [{"url": "https://i.ytimg.com/vi/eNvUS-6PTbs/hqdefault.jpg", "width": 336}]},
                                "overlays": [{"thumbnailBottomOverlayViewModel": {"badges": [{"thumbnailBadgeViewModel": {"text": "3:46"}}]}}],
                            }
                        },
                        "metadata": {
                            "lockupMetadataViewModel": {
                                "title": {"content": "Cheri Cheri Lady"},
                                "metadata": {
                                    "contentMetadataViewModel": {
                                        "metadataRows": [
                                            {"metadataParts": [{"text": {"content": "Modern Talking"}}]},
                                            {"metadataParts": [{"text": {"content": "500M views"}}, {"text": {"content": "10 years ago"}}]},
                                        ]
                                    }
                                },
                            }
                        },
                    }
                },
            ]
        }
        items = _extract_items_from_payload(payload, limit=10)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].video_id, "488ceQWoGGw")
        self.assertEqual(items[0].duration_sec, 192)
        self.assertEqual(items[1].video_id, "eNvUS-6PTbs")
        self.assertEqual(items[1].channel_name, "Modern Talking")
        self.assertEqual(items[1].duration_text, "3:46")

    def test_stream_format_selection_prefers_opus_hifi_and_h264_mp4(self):
        fake_info = {
            "title": "Hi-Fi Demo",
            "channel": "Demo Channel",
            "channel_id": "UCdemo",
            "duration": 215,
            "formats": [
                {"url": "https://cdn/audio_aac", "acodec": "mp4a.40.2", "vcodec": "none", "abr": 128, "asr": 44100, "protocol": "https"},
                {"url": "https://cdn/audio_opus", "acodec": "opus", "vcodec": "none", "abr": 160, "asr": 48000, "protocol": "https"},
                {"url": "https://cdn/vid_1080_av1", "acodec": "none", "vcodec": "av01.0.08M", "ext": "mp4", "height": 1080, "fps": 30, "protocol": "https"},
                {"url": "https://cdn/vid_1080_h264", "acodec": "none", "vcodec": "avc1.640028", "ext": "mp4", "height": 1080, "fps": 60, "protocol": "https"},
                {"url": "https://cdn/vid_2160_vp9", "acodec": "none", "vcodec": "vp9", "ext": "webm", "height": 2160, "fps": 60, "protocol": "https"},
                {"url": "https://cdn/prog_360", "acodec": "mp4a.40.2", "vcodec": "avc1.42001E", "ext": "mp4", "height": 360, "fps": 30, "protocol": "https"},
            ],
            "subtitles": {
                "vi": [{"ext": "json3", "url": "https://cdn/sub_vi.json3", "name": "Tiếng Việt"}],
                "en": [{"ext": "vtt", "url": "https://cdn/sub_en.vtt", "name": "English"}],
            },
        }
        resolved = YouTubeOnlineClient._build_resolved_stream("dQw4w9WgXcQ", fake_info)
        self.assertEqual(resolved.audio_url, "https://cdn/audio_opus")
        self.assertEqual(resolved.audio_codec, "opus")
        self.assertEqual(resolved.audio_sr, 48000)
        self.assertEqual(resolved.video_streams["1080p"]["url"], "https://cdn/vid_1080_h264")
        self.assertEqual(resolved.video_streams["2160p"]["url"], "https://cdn/vid_2160_vp9")
        self.assertEqual([t.lang_code for t in resolved.subtitles], ["vi", "en"])

        # Closest lower quality fallback when 1440p missing
        picked_label, picked_info = pick_best_video_stream(resolved, "1440p")
        self.assertEqual(picked_label, "1080p")
        self.assertEqual(picked_info["url"], "https://cdn/vid_1080_h264")

    def test_local_profile_store_persistence_and_takeout_csv(self):
        with tempfile.TemporaryDirectory() as td:
            prof_path = Path(td) / "youtube-online-profile.json"
            store = YouTubeOnlineProfileStore(prof_path)

            self.assertTrue(store.toggle_subscription("UC1234567890", "Studio Artist"))
            self.assertTrue(store.is_subscribed("UC1234567890"))

            item = OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Song A", channel_name="Studio Artist", channel_id="UC1234567890")
            self.assertTrue(store.toggle_like(item))
            self.assertTrue(store.is_liked("dQw4w9WgXcQ"))
            self.assertTrue(store.toggle_watch_later(item))
            self.assertTrue(store.is_in_watch_later("dQw4w9WgXcQ"))

            pl = store.create_playlist("Chill Mix", items=[item])
            self.assertEqual(len(store.list_playlists()), 1)
            self.assertFalse(store.add_item_to_playlist(pl["id"], item))  # Deduplicated

            store.record_watch(item, position_sec=42.0)
            store.record_search("hi-res acoustic")
            store.set_pref("subtitle_mode", "youtube_cc")

            csv_file = Path(td) / "subscriptions.csv"
            csv_file.write_text(
                "Channel Id,Channel Url,Channel Title\n"
                "UC1234567890,https://youtube.com/channel/UC1234567890,Studio Artist\n"
                "UC9999999999,https://youtube.com/channel/UC9999999999,New Jazz Channel\n",
                encoding="utf-8",
            )
            added = store.import_subscriptions_csv(csv_file)
            self.assertEqual(added, 1)

            # Reload from disk and verify exact atomic persistence
            reloaded = YouTubeOnlineProfileStore(prof_path)
            self.assertEqual(len(reloaded.list_subscriptions()), 2)
            self.assertTrue(reloaded.is_liked("dQw4w9WgXcQ"))
            self.assertTrue(reloaded.is_in_watch_later("dQw4w9WgXcQ"))
            self.assertEqual(reloaded.list_watch_history()[0].video_id, "dQw4w9WgXcQ")
            self.assertEqual(reloaded.list_search_history(), ["hi-res acoustic"])
            self.assertEqual(reloaded.get_pref("subtitle_mode"), "youtube_cc")

    def test_online_audio_engine_spawns_http_reconnect_ffmpeg(self):
        eng = OnlineAudioStreamEngine()
        eng.set_http_headers({"User-Agent": "BoTube-Test/1.0", "Referer": "https://www.youtube.com/"})
        captured = {}

        def _fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            return MagicMock()

        with patch("core.youtube_online_player.find_tool", return_value="ffmpeg.exe"), \
             patch("core.youtube_online_player.subprocess.Popen", side_effect=_fake_popen):
            eng._spawn_ffmpeg("https://rr1.googlevideo.com/videoplayback?id=1", 12500, 0, "anull", out_sr=48000)

        cmd = captured["cmd"]
        self.assertIn("-reconnect", cmd)
        self.assertIn("-reconnect_streamed", cmd)
        self.assertIn("-user_agent", cmd)
        self.assertIn("-ss", cmd)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertIn("-probesize", cmd)
        self.assertNotIn("+nobuffer", cmd)

    def test_ai_subtitle_disk_cache_roundtrip_and_bilingual_formatting(self):
        from subtitle.model import Subtitle, SubtitleLine
        segments = [
            Subtitle(
                start=1.25,
                end=4.5,
                top=SubtitleLine(text="Stay with me", lang="en", style="EN"),
                middle=SubtitleLine(text="Stay with me", lang="en", style="EN"),
                bottom=SubtitleLine(text="Ở lại bên anh", lang="vi", style="VI"),
            ),
            {"start": 5.0, "end": 8.0, "text": "Forever tonight", "vi": "Mãi mãi đêm nay", "en": "Forever tonight"},
        ]
        cues = serialize_ai_segments_to_cues(segments)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start_ms, 1250)
        self.assertEqual(cues[0].end_ms, 4500)
        self.assertEqual(cues[0].orig, "Stay with me")
        self.assertEqual(cues[0].vi, "Ở lại bên anh")
        self.assertEqual(cues[1].start_ms, 5000)

        with tempfile.TemporaryDirectory() as td:
            cache_root = Path(td)
            with patch("core.youtube_online_client.online_ai_sub_cache_dir", return_value=cache_root):
                self.assertFalse(has_cached_ai_subtitles("dQw4w9WgXcQ"))
                saved_path = save_cached_ai_subtitles("dQw4w9WgXcQ", cues, title="Demo Track")
                self.assertTrue(saved_path.is_file())
                self.assertTrue(has_cached_ai_subtitles("dQw4w9WgXcQ"))
                reloaded = load_cached_ai_subtitles("dQw4w9WgXcQ")
                self.assertEqual(len(reloaded), 2)
                self.assertEqual(reloaded[0].orig, "Stay with me")
                self.assertEqual(reloaded[0].vi, "Ở lại bên anh")
                self.assertEqual(reloaded[1].en, "Forever tonight")

                # Broken legacy cache (every cue stuck at 0..200ms) is rejected cleanly
                broken = [
                    OnlineSubtitleCue(start_ms=0, end_ms=200, text="Line 1"),
                    OnlineSubtitleCue(start_ms=0, end_ms=200, text="Line 2"),
                ]
                save_cached_ai_subtitles("5d0lbdl58ME", broken, title="Broken Legacy")
                self.assertEqual(load_cached_ai_subtitles("5d0lbdl58ME"), [])

        # Verify bilingual normal + fullscreen HTML formatting
        surface = OnlineVideoSurface()
        ctrl = YouTubeOnlinePlaybackController(surface)
        try:
            ctrl._sub_display_mode = "bilingual"
            ctrl._sub_fullscreen = False
            html_norm = ctrl._format_cue_html(cues[0])
            self.assertIn("Stay with me", html_norm)
            self.assertIn("Ở lại bên anh", html_norm)
            self.assertIn("font-size:15px", html_norm)

            ctrl._sub_fullscreen = True
            html_fs = ctrl._format_cue_html(cues[0])
            self.assertIn("font-size:21px", html_fs)

            ctrl._sub_display_mode = "vi_only"
            self.assertEqual(ctrl._format_cue_html(cues[0]), "Ở lại bên anh")
            ctrl._sub_display_mode = "en_only"
            self.assertEqual(ctrl._format_cue_html(cues[0]), "Stay with me")
        finally:
            ctrl.shutdown()
            surface.deleteLater()

    def test_encrypted_cookie_vault_dpapi_roundtrip_and_ephemeral_wipe(self):
        sample_cookie = (
            "# Netscape HTTP Cookie File\n"
            ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tSECRET_TOKEN_XYZ_999\n"
            "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1893456000\t__Secure-3PSID\tSUPER_SECRET_PSID_777\n"
        )
        ok_v, _msg_v, has_auth = validate_netscape_cookie_text(sample_cookie)
        self.assertTrue(ok_v)
        self.assertTrue(has_auth)
        ok_bad, _msg_bad, _ = validate_netscape_cookie_text("just random plain notes\nnot cookies")
        self.assertFalse(ok_bad)

        with tempfile.TemporaryDirectory() as td:
            dl_dir = Path(td) / "Downloads"
            dl_dir.mkdir()
            src_ck = dl_dir / "www.youtube.com_cookies.txt"
            src_ck.write_bytes(sample_cookie.encode("utf-8"))
            vault_file = Path(td) / "storage" / "youtube-cookies.vault"

            # Reject bad files without touching vault
            bad_file = dl_dir / "bad.txt"
            bad_file.write_text("hello world", encoding="utf-8")
            ok_imp_bad, _ = import_cookies_into_vault(bad_file, wipe_source=True, vault_path=vault_file)
            self.assertFalse(ok_imp_bad)
            self.assertTrue(bad_file.is_file())
            self.assertFalse(has_cookie_vault(vault_file))

            # Encrypt into DPAPI vault and auto-shred original Downloads file
            ok_imp, msg_imp = import_cookies_into_vault(src_ck, wipe_source=True, vault_path=vault_file)
            self.assertTrue(ok_imp, msg_imp)
            self.assertFalse(src_ck.exists())
            self.assertTrue(has_cookie_vault(vault_file))
            self.assertTrue(has_active_cookie_source("", COOKIE_VAULT_SENTINEL, vault_path=vault_file))

            # Ciphertext on disk must NOT leak plaintext tokens!
            cipher_bytes = vault_file.read_bytes()
            self.assertNotIn(b"SECRET_TOKEN_XYZ_999", cipher_bytes)
            self.assertNotIn(b"SUPER_SECRET_PSID_777", cipher_bytes)
            self.assertEqual(read_cookie_vault_bytes(vault_file).decode("utf-8"), sample_cookie)

            # Ephemeral context manager yields decrypted temp file ONLY inside with-block and shreds immediately on exit
            client = YouTubeOnlineClient()
            ephemeral_path: Path | None = None
            with patch("core.youtube_online_client.cookie_vault_path", return_value=vault_file):
                with client._ephemeral_cookie_args(cookies_file=COOKIE_VAULT_SENTINEL) as args:
                    self.assertEqual(len(args), 2)
                    self.assertEqual(args[0], "--cookies")
                    ephemeral_path = Path(args[1])
                    self.assertTrue(ephemeral_path.is_file())
                    self.assertEqual(ephemeral_path.read_text(encoding="utf-8"), sample_cookie)
                self.assertIsNotNone(ephemeral_path)
                self.assertFalse(ephemeral_path.exists())

            # Delete vault securely
            self.assertTrue(delete_cookie_vault(vault_file))
            self.assertFalse(has_cookie_vault(vault_file))
            self.assertFalse(has_active_cookie_source("", COOKIE_VAULT_SENTINEL, vault_path=vault_file))

    def test_innertube_ios_fast_path_and_rdem_mix_playlist(self):
        client = YouTubeOnlineClient()
        fake_ios_resp = {
            "playabilityStatus": {"status": "OK"},
            "videoDetails": {
                "title": "IOS Fast MV",
                "author": "Studio Artist",
                "channelId": "UCfast123",
                "lengthSeconds": "210",
            },
            "streamingData": {
                "adaptiveFormats": [
                    {
                        "url": "https://cdn/opus_251",
                        "mimeType": 'audio/webm; codecs="opus"',
                        "bitrate": 160000,
                        "audioSampleRate": "48000",
                    },
                    {
                        "url": "https://cdn/vid_1080",
                        "mimeType": 'video/mp4; codecs="avc1.640028"',
                        "width": 1920,
                        "height": 1080,
                        "fps": 60,
                    },
                ]
            },
            "captions": {
                "playerCaptionsTracklistRenderer": {
                    "captionTracks": [
                        {
                            "languageCode": "vi",
                            "baseUrl": "https://www.youtube.com/api/timedtext?v=abc&lang=vi",
                            "name": {"simpleText": "Tiếng Việt"},
                        }
                    ]
                }
            },
        }
        fake_http = MagicMock()
        fake_http.status_code = 200
        fake_http.json.return_value = fake_ios_resp
        fake_sess = MagicMock()
        fake_sess.post.return_value = fake_http
        with patch.object(client, "_get_session", return_value=fake_sess), \
             patch.object(client, "_ensure_visitor_session", return_value="fake-visitor-id"):
            resolved = client.resolve_stream("dQw4w9WgXcQ", cookies_file="C:/fake/cookies.txt", force_refresh=True)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.audio_url, "https://cdn/opus_251")
        self.assertEqual(resolved.video_streams["1080p"]["url"], "https://cdn/vid_1080")
        self.assertEqual(resolved.subtitles[0].lang_code, "vi")

        fake_mix_resp = {
            "contents": {
                "twoColumnWatchNextResults": {
                    "playlist": {
                        "playlist": {
                            "title": "Tổng hợp - BTS",
                            "contents": [
                                {
                                    "playlistPanelVideoRenderer": {
                                        "videoId": "_gyultVTesk",
                                        "title": {"simpleText": "BTS - Dynamite"},
                                        "lengthText": {"simpleText": "3:44"},
                                        "shortBylineText": {"runs": [{"text": "HYBE LABELS"}]},
                                    }
                                }
                            ],
                        }
                    }
                }
            }
        }
        with patch.object(client, "_innertube_post", return_value=fake_mix_resp):
            mix_title, mix_items = client._fetch_mix_via_innertube(
                "RDEMI0V0e34vA6znf4KLMCIbbQ", seed_video_id="_gyultVTesk"
            )
        self.assertEqual(mix_title, "Tổng hợp - BTS")
        self.assertEqual(len(mix_items), 1)
        self.assertEqual(mix_items[0].video_id, "_gyultVTesk")

    def test_instant_speed_and_audio_profile_reconfigure_without_video_reload(self):
        surface = OnlineVideoSurface()
        ctrl = YouTubeOnlinePlaybackController(surface)
        try:
            ctrl._stream = ResolvedStream(
                video_id="dQw4w9WgXcQ",
                title="Test",
                audio_url="https://cdn/opus",
                audio_codec="opus",
                audio_sr=48000,
                audio_abr=142.0,
                duration_sec=200.0,
            )
            ctrl._using_hifi = True
            ctrl._is_playing = True
            ctrl._is_paused = False
            mock_engine = MagicMock()
            mock_engine.position_ms.return_value = 15000
            mock_engine.start_or_reconfigure.return_value = {"output_mode": "shared", "sample_rate": 48000, "dtype": "float32"}
            ctrl._hifi_engine = mock_engine

            with patch.object(ctrl._qt_player, "setSource") as mock_set_source, \
                 patch.object(ctrl._qt_player, "setPlaybackRate") as mock_set_rate:
                ctrl.set_playback_rate(1.5)
                mock_set_source.assert_not_called()
                mock_set_rate.assert_called_once_with(1.5)
                self.assertEqual(mock_engine.start_or_reconfigure.call_count, 1)

                ctrl.reapply_audio_profile()
                mock_set_source.assert_not_called()
                self.assertEqual(mock_engine.start_or_reconfigure.call_count, 2)
        finally:
            ctrl._hifi_engine = None
            ctrl.shutdown()
            surface.deleteLater()


class YouTubeOnlineUiIntegrationTests(unittest.TestCase):
    def tearDown(self):
        set_language("vi", persist=False)

    def test_isolated_tab_i18n_subtitles_download_handoff_and_mutual_exclusion(self):
        with tempfile.TemporaryDirectory(prefix="botube-yt-store-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _root):
            yt = window.youtube_online_page
            self.assertIsNotNone(yt)
            self.assertEqual(yt.profile.path.parent.resolve(), Path(yt_store_td).resolve())

            # 1. Navigate to YouTube tab via sidebar without disturbing offline pages (0..6)
            yt_row = window.sidebar.row_for_page("youtube_online")
            self.assertGreaterEqual(yt_row, 0)
            with patch.object(yt, "_load_home_feed"):
                window.sidebar.setCurrentRow(yt_row)
                window.handle_sidebar_click(window.sidebar.item(yt_row))
                pump(100)
            self.assertEqual(window.content_stack.currentIndex(), 7)
            self.assertTrue(window.top_toolbar_container.isHidden())
            self.assertTrue(window.sidebar_container.isHidden())
            self.assertTrue(window.playback_bar.isHidden())

            # 1b. Standalone Back-to-BoTube button restores offline sidebar & playback bar cleanly
            yt.btn_back_botube.click()
            pump(60)
            self.assertEqual(window.content_stack.currentIndex(), 0)
            self.assertFalse(window.sidebar_container.isHidden())
            self.assertFalse(window.playback_bar.isHidden())

            # Return to YouTube tab for remaining checks
            with patch.object(yt, "_load_home_feed"):
                window.sidebar.setCurrentRow(yt_row)
                window.handle_sidebar_click(window.sidebar.item(yt_row))
                pump(60)
            self.assertEqual(window.content_stack.currentIndex(), 7)
            self.assertTrue(window.sidebar_container.isHidden())

            # 2. 100% VI/EN i18n check (zero leftover Vietnamese in English mode)
            set_language("en", persist=False)
            pump(40)
            self.assertEqual(_collect_leftover_vietnamese(yt), [])
            dlg = _YouTubeAccountDialog(yt.profile, parent=yt)
            self.addCleanup(dlg.deleteLater)
            self.assertEqual(_collect_leftover_vietnamese(dlg), [])
            set_language("vi", persist=False)
            pump(30)

            # 3. Subtitle 3-mode toggle & live cue overlay (Off -> YouTube CC -> Off)
            cues = [OnlineSubtitleCue(start_ms=0, end_ms=5000, text="Hello Hi-Fi YouTube")]
            idx_cc = yt.combo_sub_mode.findData("youtube_cc")
            yt.combo_sub_mode.blockSignals(True)
            yt.combo_sub_mode.setCurrentIndex(idx_cc)
            yt.combo_sub_mode.blockSignals(False)
            yt.player.set_subtitles(cues, enabled=True)
            yt.player._sync_subtitle_for_pos(1200)
            pump(20)
            self.assertEqual(yt.lbl_sub_overlay.text(), "Hello Hi-Fi YouTube")

            idx_off = yt.combo_sub_mode.findData("off")
            yt.combo_sub_mode.setCurrentIndex(idx_off)
            pump(20)
            self.assertEqual(yt.lbl_sub_overlay.text(), "")
            self.assertTrue(yt.lbl_sub_overlay.isHidden())

            # 4. 1-Click Download Handoff populates DownloadPage cleanly with matching link/name count
            sample_item = OnlineVideoItem(
                video_id="dQw4w9WgXcQ",
                title="Rick Astley - Never Gonna Give You Up",
                channel_name="Rick Astley",
            )
            window.download_page.clear_inputs()
            yt._emit_download_item(sample_item)
            pump(40)
            self.assertEqual(window.content_stack.currentIndex(), 3)
            self.assertIn("https://www.youtube.com/watch?v=dQw4w9WgXcQ", window.download_page.txt_links.toPlainText())
            self.assertIn("Rick Astley - Never Gonna Give You Up", window.download_page.txt_names.toPlainText())

            # 5. Mutual exclusion + hardware key routing when YouTube Online controls media
            with patch.object(yt, "is_playing_active", return_value=True), \
                 patch.object(yt, "play_next") as mock_yt_next, \
                 patch.object(window, "play_next") as mock_off_next:
                window._hw_last_skip_mono = 0.0
                window._hardware_next()
                mock_yt_next.assert_called_once()
                mock_off_next.assert_not_called()

            # Starting YouTube Online pauses offline stream
            with patch.object(window.audio_effects.stream, "pause") as mock_off_pause:
                yt.playback_starting.emit()
                mock_off_pause.assert_called_once()

            # 6. True Edge-to-Edge Video Fullscreen overlays ctrl_box, blocks offline playback_bar & keeps clean cursor!
            with patch.object(yt, "_load_home_feed"):
                window.sidebar.setCurrentRow(yt_row)
                window.handle_sidebar_click(window.sidebar.item(yt_row))
                pump(40)
            yt._show_view(yt.VIEW_WATCH)
            yt._current_item = sample_item
            yt.player._stream = ResolvedStream(video_id=sample_item.video_id, title=sample_item.title)
            with patch.object(window, "showFullScreen"), patch.object(window, "showNormal"):
                yt._toggle_fullscreen_stage()
                pump(30)
                self.assertTrue(yt._is_fullscreen_stage)
                self.assertEqual(yt.stack.currentIndex(), yt.VIEW_FULLSCREEN)
                self.assertEqual(yt.ctrl_box.objectName(), "ytWatchControlsFS")
                self.assertEqual(yt.lbl_sub_overlay.objectName(), "ytSubOverlayFS")
                self.assertTrue(yt.player._sub_fullscreen)
                # Offline MainWindow show_controls/hide_controls must NEVER leak playback_bar or BlankCursor!
                window.show_controls()
                self.assertTrue(window.playback_bar.isHidden())
                window.hide_controls()
                self.assertNotEqual(window.cursor().shape(), window.cursor().shape().BlankCursor)
                yt._update_mini_bar_visibility()
                self.assertTrue(yt.mini_bar.isHidden())

                yt.exit_fullscreen_stage()
                pump(30)
                self.assertFalse(yt._is_fullscreen_stage)
                self.assertEqual(yt.stack.currentIndex(), yt.VIEW_WATCH)
                self.assertEqual(yt.ctrl_box.objectName(), "ytWatchControls")
                self.assertEqual(yt._watch_left_lay.indexOf(yt.stage_frame), 0)
                self.assertEqual(yt._watch_left_lay.indexOf(yt.ctrl_box), 1)
                self.assertEqual(yt.lbl_sub_overlay.objectName(), "ytSubOverlay")
                self.assertFalse(yt.player._sub_fullscreen)

            # 6b. Isolated Floating PiP Mini-Player + BoTube Signature Dynamic Island Pill
            yt.toggle_mini_player()
            pump(30)
            self.assertTrue(yt._is_pip_mode)
            self.assertIsNotNone(yt._pip_window)
            self.assertEqual(yt._pip_window.stage_lay.indexOf(yt.stage_frame), 0)
            yt.exit_mini_player()
            pump(30)
            self.assertFalse(yt._is_pip_mode)
            self.assertEqual(yt._watch_left_lay.indexOf(yt.stage_frame), 0)

            yt.toggle_pill_mode()
            pump(30)
            self.assertTrue(yt._is_pill_mode)
            self.assertIsNotNone(yt._pill_window)
            yt.exit_pill_mode()
            pump(30)
            self.assertFalse(yt._is_pill_mode)

            # 6c. 3-mode Subtitle dropdown (Off / YouTube CC / ✨ AI BoTube) + conditional BoTube Subtitle Style button
            self.assertEqual(yt.combo_sub_mode.count(), 3)
            self.assertEqual(yt.combo_sub_mode.itemData(0), "off")
            self.assertEqual(yt.combo_sub_mode.itemData(1), "youtube_cc")
            self.assertEqual(yt.combo_sub_mode.itemData(2), "ai_botube")
            yt.combo_sub_mode.setCurrentIndex(yt.combo_sub_mode.findData("off"))
            pump(15)
            self.assertTrue(yt.btn_sub_style.isHidden())
            yt.combo_sub_mode.setCurrentIndex(yt.combo_sub_mode.findData("youtube_cc"))
            pump(15)
            self.assertTrue(yt.btn_sub_style.isHidden())

            # 6d. AI-disabled gray-out & auto-run ✨ AI BoTube on new uncached video when enabled
            yt.profile.set_pref("allow_ai_sub", False)
            yt.refresh_ai_availability()
            self.assertFalse(yt.btn_ai_sub_gen.isEnabled())
            self.assertFalse(yt.combo_sub_mode.model().item(2).isEnabled())
            self.assertTrue(yt.btn_sub_style.isHidden())
            yt.profile.set_pref("allow_ai_sub", True)
            with patch("core.youtube_online_client.is_bo_ai_subtitle_available", return_value=(True, "ready")), \
                 patch("ui.pages.youtube_online_page.is_bo_ai_subtitle_available", return_value=(True, "ready")):
                yt.refresh_ai_availability()
                self.assertTrue(yt.btn_ai_sub_gen.isEnabled())
                self.assertTrue(yt.combo_sub_mode.model().item(2).isEnabled())
                idx_ai = yt.combo_sub_mode.findData("ai_botube")
                yt.combo_sub_mode.blockSignals(True)
                yt.combo_sub_mode.setCurrentIndex(idx_ai)
                yt.combo_sub_mode.blockSignals(False)
                with patch.object(yt.player, "load_and_play"), \
                     patch("ui.pages.youtube_online_page.load_cached_ai_subtitles", return_value=[]), \
                     patch.object(yt, "_start_ai_subtitle_generation") as mock_auto_ai:
                    yt._on_stream_resolved(ResolvedStream(video_id=sample_item.video_id, title=sample_item.title))
                    mock_auto_ai.assert_called_once_with(force_regen=False)
                self.assertFalse(yt.btn_sub_style.isHidden())

            # 6e. Real BoTube SubtitleLayer sync + Audio Panel live status + Benchmark handoff AFTER stack switch!
            from subtitle.mode import SubtitleMode
            yt.apply_subtitle_style({
                "mode": "jp_vi",
                "font_size": 28,
                "font_color": "#FEF08A",
                "bg_color": "#000000",
                "bg_opacity": 0.6,
                "phonetic_enabled": True,
                "outline_enabled": True,
                "outline_width": 3,
            })
            self.assertEqual(yt.yt_sub_layer.mode, SubtitleMode.JP_VI)
            self.assertEqual(yt.yt_sub_layer.current_color, "#FEF08A")
            self.assertTrue(yt.yt_sub_layer.phonetic_enabled)
            yt.sync_to_audio_panel(window.audio_effects.panel)
            self.assertIn("YouTube", window.audio_effects.panel.signal_path.text())
            # Simulate real click order: panel opens on YouTube -> open_benchmark_tab switches stack FIRST -> _on_open_benchmark_from_youtube fires SECOND!
            yt._current_stream = ResolvedStream(video_id=sample_item.video_id, title=sample_item.title, audio_url="https://example.invalid/a.opus")
            window._yt_benchmark_armed = True
            window.content_stack.setCurrentWidget(window.audio_effects.benchmark_page)
            with patch.object(yt, "prepare_benchmark_audio_for") as mock_prep_bench:
                window._on_open_benchmark_from_youtube()
                mock_prep_bench.assert_called_once_with(window.audio_effects.benchmark_page)
            self.assertFalse(window.sidebar_container.isHidden())
            self.assertFalse(window.playback_bar.isHidden())

            # 6e2. Workspace Mode selector (Offline / Online / Both) hides irrelevant sidebar tabs & places YouTube FIRST in Online mode!
            window.apply_workspace_mode("offline", navigate=False)
            self.assertTrue(window.sidebar.isRowHidden(window.sidebar.row_for_page("youtube_online")))
            self.assertFalse(window.sidebar.isRowHidden(window.sidebar.row_for_page("home")))
            window.apply_workspace_mode("online", navigate=False)
            r_yt_on = window.sidebar.row_for_page("youtube_online")
            r_dl_on = window.sidebar.row_for_page("download")
            r_st_on = window.sidebar.row_for_page("settings")
            self.assertEqual(r_yt_on, 0)
            self.assertLess(r_yt_on, r_dl_on)
            self.assertLess(r_dl_on, r_st_on)
            self.assertFalse(window.sidebar.isRowHidden(r_yt_on))
            self.assertFalse(window.sidebar.isRowHidden(r_dl_on))
            self.assertFalse(window.sidebar.isRowHidden(r_st_on))
            self.assertTrue(window.sidebar.isRowHidden(window.sidebar.row_for_page("home")))
            self.assertTrue(window.sidebar.isRowHidden(window.sidebar.row_for_page("library")))
            # Offline folder scan completing while in Online / YouTube tab must NEVER hijack back to Home (index 0)!
            window.sidebar.setCurrentRow(r_yt_on)
            window.handle_sidebar_click(window.sidebar.item(r_yt_on))
            pump(25)
            from types import SimpleNamespace
            window._folder_scan_completed([SimpleNamespace(mtime=1, id="m1", title="Local", artist="Artist", path="x.mp3", duration=10, thumbnail=None)])
            self.assertEqual(window.content_stack.currentIndex(), 7)

            # Switching Online -> Offline while sitting in Settings (index 4) MUST immediately restore playback_bar & Home toolbar!
            r_st_on = window.sidebar.row_for_page("settings")
            window.sidebar.setCurrentRow(r_st_on)
            window.handle_sidebar_click(window.sidebar.item(r_st_on))
            pump(25)
            self.assertEqual(window.content_stack.currentIndex(), 4)
            self.assertTrue(window.playback_bar.isHidden())
            window.apply_workspace_mode("offline", navigate=False)
            pump(25)
            self.assertFalse(window.playback_bar.isHidden())
            # Deferred folder scan completing into Home (index 0) must keep playback_bar & top_toolbar visible!
            window._folder_scan_completed([SimpleNamespace(mtime=1, id="m1", title="Local", artist="Artist", path="x.mp3", duration=10, thumbnail=None)])
            pump(25)
            self.assertEqual(window.content_stack.currentIndex(), 0)
            self.assertFalse(window.playback_bar.isHidden())
            self.assertFalse(window.top_toolbar_container.isHidden())

            window.apply_workspace_mode("both", navigate=False)
            self.assertEqual(window.sidebar.row_for_page("home"), 0)
            self.assertEqual(window.sidebar.row_for_page("youtube_online"), window.sidebar.row_for_page("settings") - 1)
            self.assertFalse(window.sidebar.isRowHidden(window.sidebar.row_for_page("home")))
            self.assertFalse(window.sidebar.isRowHidden(window.sidebar.row_for_page("youtube_online")))

            # 6e3. Account Dialog has scrollable layout, Cookie guide, DPAPI Vault migration/auto-wipe & AI Whisper toggles
            with tempfile.TemporaryDirectory() as ck_td:
                legacy_ck = Path(ck_td) / "www.youtube.com_cookies.txt"
                legacy_ck.write_text(
                    "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tUI_TEST_TOKEN\n",
                    encoding="utf-8",
                )
                yt.profile.set_pref("cookies_file", str(legacy_ck))
                acc_dlg = _YouTubeAccountDialog(yt.profile, client=yt.client, parent=yt)
                self.assertTrue(hasattr(acc_dlg, "chk_allow_ai_sub"))
                self.assertTrue(hasattr(acc_dlg, "chk_allow_ai_translate"))
                self.assertTrue(hasattr(acc_dlg, "chk_auto_wipe_source"))
                self.assertTrue(acc_dlg.chk_auto_wipe_source.isChecked())
                self.assertTrue(hasattr(acc_dlg, "btn_copy_ext_name"))
                self.assertTrue(hasattr(acc_dlg, "btn_copy_ext_link"))
                self.assertTrue(hasattr(acc_dlg, "btn_open_ext_store"))
                self.assertFalse(acc_dlg.btn_migrate_vault.isHidden())

                # 1-Click migrate existing plain Downloads cookie -> DPAPI Vault + auto-shred original!
                acc_dlg._on_migrate_existing_cookie_file()
                self.assertFalse(legacy_ck.exists())
                self.assertTrue(acc_dlg._vault_active)
                self.assertTrue(acc_dlg.txt_cookie_file.isReadOnly())
                self.assertTrue(acc_dlg.btn_migrate_vault.isHidden())
                self.assertEqual(yt.profile.get_pref("cookies_file"), COOKIE_VAULT_SENTINEL)
                self.assertTrue(has_cookie_vault())

                # Auto-recovery on cold restart: even if profile JSON had empty cookies_file AND stale cookies_browser,
                # existing DPAPI vault is auto-loaded!
                yt.profile.set_pref("cookies_browser", "firefox")
                yt.profile.set_pref("cookies_file", "")
                reloaded_prof = YouTubeOnlineProfileStore(yt.profile.path)
                self.assertEqual(reloaded_prof.get_pref("cookies_file"), COOKIE_VAULT_SENTINEL)
                yt.profile.set_pref("cookies_browser", "")
                yt.profile.set_pref("cookies_file", COOKIE_VAULT_SENTINEL)

                # Opening Liked / Watch Later / Playlists tabs auto-reads from saved DPAPI vault WITHOUT opening Account dialog!
                fetched_targets: list[str] = []
                def _fake_fetch_pl(target, **_kw):
                    fetched_targets.append(target)
                    if "playlists" in target:
                        return ("playlists", [OnlineVideoItem(video_id="", title="My Anime OST", playlist_id="PL999", item_type="playlist")])
                    return ("Liked videos", [OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Synced From Cookie", channel_name="YT")])

                yt._invalidate_cookie_caches()
                yt._show_view(yt.VIEW_LIBRARY, record_nav=False)
                with patch.object(yt.client, "fetch_playlist", side_effect=_fake_fetch_pl):
                    yt._render_library_section("liked")
                    pump(120)
                    yt._render_library_section("watch_later")
                    pump(120)
                    yt._render_library_section("playlists")
                    pump(120)
                self.assertIn(":ytfav", fetched_targets)
                self.assertIn(":ytwatchlater", fetched_targets)
                self.assertIn("https://www.youtube.com/feed/playlists", fetched_targets)
                self.assertEqual(len(yt._merged_lib_items("liked")), 1)
                self.assertEqual(yt._merged_lib_items("liked")[0].title, "Synced From Cookie")

                # Clear wipes encrypted vault cleanly
                acc_dlg._clear_cookie_file()
                self.assertFalse(acc_dlg._vault_active)
                self.assertFalse(has_cookie_vault())
                self.assertEqual(acc_dlg.txt_cookie_file.text(), "")
                self.assertEqual(yt.profile.get_pref("cookies_file"), "")
                acc_dlg.deleteLater()

            # 6e4. Liked library section shows Play All / Shuffle / Sync YouTube Liked buttons
            yt._render_library_section("liked")
            self.assertFalse(yt.btn_lib_sync_yt_liked.isHidden())
            self.assertFalse(yt.btn_lib_play_all.isHidden())
            self.assertFalse(yt.btn_lib_shuffle.isHidden())

            # 6f. Smooth Seek Slider drag preview -> commit ONCE on release
            from PySide6.QtCore import QPointF, Qt as _Qt
            from PySide6.QtGui import QMouseEvent
            previews, commits = [], []
            yt.seek_slider.setRange(0, 100000)
            yt.seek_slider.resize(200, 20)
            yt.seek_slider.drag_preview.connect(previews.append)
            yt.seek_slider.seek_requested.connect(commits.append)
            ev_p = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(40, 10), QPointF(40, 10), _Qt.MouseButton.LeftButton, _Qt.MouseButton.LeftButton, _Qt.KeyboardModifier.NoModifier)
            ev_m = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(120, 10), QPointF(120, 10), _Qt.MouseButton.NoButton, _Qt.MouseButton.LeftButton, _Qt.KeyboardModifier.NoModifier)
            ev_r = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(120, 10), QPointF(120, 10), _Qt.MouseButton.LeftButton, _Qt.MouseButton.NoButton, _Qt.KeyboardModifier.NoModifier)
            yt.seek_slider.mousePressEvent(ev_p)
            yt.seek_slider.mouseMoveEvent(ev_m)
            self.assertEqual(len(commits), 0)
            self.assertGreaterEqual(len(previews), 2)
            yt.seek_slider.mouseReleaseEvent(ev_r)
            self.assertEqual(len(commits), 1)
            self.assertAlmostEqual(commits[0], 60000, delta=1000)

            # 7. Audio Studio live sync wiring & panel opener
            with patch.object(yt, "on_audio_profile_changed") as mock_reapply:
                window.audio_effects.panel.dac_phase_changed.emit("minimum")
                pump(90)
                mock_reapply.assert_called()

            # 8. In-tab AI Subtitle finish saves isolated disk cache & deletes temp audio directory
            with tempfile.TemporaryDirectory() as td:
                cache_root = Path(td) / "subs_cache"
                fake_tmp = Path(td) / "temp_audio_job"
                fake_tmp.mkdir()
                (fake_tmp / "song.opus").write_bytes(b"fake-audio")
                yt._ai_temp_dir = str(fake_tmp)
                yt._current_item = sample_item
                with patch("core.youtube_online_client.online_ai_sub_cache_dir", return_value=cache_root):
                    yt._on_ai_sub_finished(
                        sample_item.video_id,
                        sample_item.title,
                        [{"start": 0.5, "end": 3.0, "orig": "Never gonna give you up", "vi": "Không bao giờ từ bỏ em"}],
                    )
                    pump(30)
                    self.assertFalse(fake_tmp.exists())
                    self.assertTrue(has_cached_ai_subtitles(sample_item.video_id))
                    self.assertEqual(len(yt._ai_cues), 1)


class TestYouTubeBugfixBatch10(unittest.TestCase):
    """Regression suite covering all 10 field-reported BoTube v6.1.0 fixes & weak-PC optimizations."""

    def test_wheel_guard_blocks_accidental_changes_and_forwards_scroll(self):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget
        from ui.wheel_guard import install_wheel_guard

        app = QApplication.instance() or QApplication([])
        scroll = QScrollArea()
        scroll.resize(360, 180)
        body = QWidget()
        lay = QVBoxLayout(body)
        combo = QComboBox()
        combo.addItems(["A", "B", "C"])
        combo.setCurrentIndex(1)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(50)
        spin = QSpinBox()
        spin.setRange(0, 100)
        spin.setValue(50)
        dspin = QDoubleSpinBox()
        dspin.setRange(-12.0, 12.0)
        dspin.setValue(2.0)
        spacer = QWidget()
        spacer.setMinimumHeight(420)
        for w in (combo, slider, spin, dspin, spacer):
            lay.addWidget(w)
        scroll.setWidget(body)
        install_wheel_guard(scroll)
        scroll.show()
        app.processEvents()

        def _send_wheel(target):
            ev = QWheelEvent(
                QPointF(10, 10),
                QPointF(10, 10),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(target, ev)
            return ev

        from PySide6.QtCore import QPoint
        scroll.verticalScrollBar().setValue(0)
        for ctrl in (combo, slider, spin, dspin):
            _send_wheel(ctrl)
        self.assertEqual(combo.currentIndex(), 1)
        self.assertEqual(slider.value(), 50)
        self.assertEqual(spin.value(), 50)
        self.assertAlmostEqual(dspin.value(), 2.0, places=2)
        self.assertGreater(scroll.verticalScrollBar().value(), 0)
        scroll.close()
        scroll.deleteLater()

    def test_direct_passthrough_audio_skips_hifi_and_supports_dash_1080p(self):
        from PySide6.QtWidgets import QApplication
        from core.youtube_online_player import OnlineVideoSurface, YouTubeOnlinePlaybackController

        _app = QApplication.instance() or QApplication([])
        surface = OnlineVideoSurface()
        ctrl = YouTubeOnlinePlaybackController(surface)
        fake_hifi = MagicMock()
        fake_hifi.position_ms.return_value = 0
        fake_hifi.is_buffering.return_value = False
        fake_hifi.has_reached_eof.return_value = False
        fake_hifi.consume_stream_error.return_value = ""
        ctrl._hifi_engine = fake_hifi

        stream = ResolvedStream(
            video_id="dQw4w9WgXcQ",
            title="Lite Test",
            duration_sec=200.0,
            audio_url="https://example.invalid/audio.opus",
            audio_codec="opus",
            audio_sr=48000,
            audio_abr=128.0,
            video_streams={
                "1080p": {"url": "https://example.invalid/v1080.mp4", "height": 1080},
                "720p": {"url": "https://example.invalid/v720.mp4", "height": 720},
            },
            progressive_url="https://example.invalid/prog720.mp4",
        )

        statuses: list[str] = []
        ctrl.audio_status_changed.connect(statuses.append)

        # Enable Direct Audio (Weak-PC bypass app filter)
        ctrl.set_audio_passthrough(True)
        self.assertTrue(ctrl.audio_passthrough)

        # 1. 720p -> single muxed progressive player, ZERO Hi-Fi engine calls, ZERO dual audio player
        ctrl.load_and_play(stream, audio_only=False, quality="720p")
        self.assertFalse(ctrl._using_hifi)
        self.assertFalse(ctrl._using_direct_dual)
        fake_hifi.start_or_reconfigure.assert_not_called()
        self.assertTrue(any("Direct" in s and "Lite" in s for s in statuses))

        # 2. 1080p DASH -> native dual Qt audio + video, ZERO Hi-Fi/FFmpeg calls
        statuses.clear()
        ctrl.set_quality("1080p")
        self.assertFalse(ctrl._using_hifi)
        self.assertTrue(ctrl._using_direct_dual)
        self.assertIsNotNone(ctrl._qt_direct_audio_player)
        fake_hifi.start_or_reconfigure.assert_not_called()
        self.assertTrue(any("Direct Audio" in s and "1080p" in s for s in statuses))

        # 3. Signal-path info reports Direct Native Lite cleanly
        info = ctrl.live_signal_path_info()
        self.assertIn("Direct", info["output"])

        # 4. Audio-only Direct -> single player, drops dual player cleanly
        ctrl.set_audio_only(True)
        self.assertFalse(ctrl._using_hifi)
        self.assertFalse(ctrl._using_direct_dual)
        fake_hifi.start_or_reconfigure.assert_not_called()

        ctrl.shutdown()
        surface.deleteLater()

    def test_ai_ipc_compaction_worker_factory_and_memory_trim(self):
        from types import SimpleNamespace
        from subtitle.model import Subtitle, SubtitleLine
        from core.youtube_online_client import (
            OnlineSubtitleTrack,
            YouTubeOnlineClient,
            _compact_ai_segments_for_ipc,
            create_youtube_ai_worker,
            load_cached_ai_subtitles,
            parse_xml_subtitles,
            save_cached_ai_subtitles,
            serialize_ai_segments_to_cues,
            trim_process_memory,
        )

        # Compact segments handle BOTH real Subtitle(top/middle/bottom) from run_ai_pipeline AND legacy dicts/objects
        real_sub = Subtitle(
            start=12.5,
            end=15.75,
            top=SubtitleLine(text="夜に駆ける", lang="ja", style="JP"),
            middle=SubtitleLine(text="Racing into the night", lang="en", style="EN"),
            bottom=SubtitleLine(text="Chạy vào màn đêm", lang="vi", style="VI"),
        )
        fake_obj = SimpleNamespace(start=1.25, end=3.5, orig="Hello", en="Hello", vi="Xin chào", phonetic="")
        compacted = _compact_ai_segments_for_ipc([fake_obj, {"start": 4.0, "end": 6.0, "text": "World"}, real_sub])
        self.assertEqual(len(compacted), 3)
        self.assertEqual(compacted[0]["orig"], "Hello")
        self.assertEqual(compacted[0]["vi"], "Xin chào")
        self.assertIs(type(compacted[0]["start"]), float)
        self.assertEqual(compacted[1]["orig"], "World")
        self.assertEqual(compacted[2]["start"], 12.5)
        self.assertEqual(compacted[2]["end"], 15.75)
        self.assertEqual(compacted[2]["orig"], "夜に駆ける")
        self.assertEqual(compacted[2]["en"], "Racing into the night")
        self.assertEqual(compacted[2]["vi"], "Chạy vào màn đêm")

        # End-to-end Subtitle -> IPC compact -> serialize -> disk cache save/load roundtrip preserves exact ms & translations
        cues = serialize_ai_segments_to_cues([compacted[2]])
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].start_ms, 12500)
        self.assertEqual(cues[0].end_ms, 15750)
        with tempfile.TemporaryDirectory() as td:
            with patch("core.youtube_online_client.online_ai_sub_cache_dir", return_value=Path(td)):
                save_cached_ai_subtitles("dQw4w9WgXcQ", cues, title="Test Song")
                reloaded = load_cached_ai_subtitles("dQw4w9WgXcQ")
                self.assertEqual(len(reloaded), 1)
                self.assertEqual(reloaded[0].start_ms, 12500)
                self.assertEqual(reloaded[0].end_ms, 15750)
                self.assertEqual(reloaded[0].orig, "夜に駆ける")
                self.assertEqual(reloaded[0].en, "Racing into the night")
                self.assertEqual(reloaded[0].vi, "Chạy vào màn đêm")

        # XML srv3 & legacy transcript CC parsers + json3 -> vtt fallback in fetch_subtitle_cues
        srv3_xml = '<timedtext format="3"><body><p t="1500" d="2200"><s>Hello </s><s>YouTube</s></p></body></timedtext>'
        cues_srv3 = parse_xml_subtitles(srv3_xml)
        self.assertEqual(len(cues_srv3), 1)
        self.assertEqual(cues_srv3[0].start_ms, 1500)
        self.assertEqual(cues_srv3[0].text, "Hello YouTube")

        legacy_xml = '<transcript><text start="2.5" dur="3.0">Xin ch&amp;agrave;o</text></transcript>'
        cues_leg = parse_xml_subtitles(legacy_xml)
        self.assertEqual(len(cues_leg), 1)
        self.assertEqual(cues_leg[0].start_ms, 2500)

        client = YouTubeOnlineClient()
        seen_urls = []
        class _FakeResp:
            def __init__(self, txt): self.text = txt
            def raise_for_status(self): pass
        class _FakeSess:
            def get(self, url, timeout=10.0):
                seen_urls.append(url)
                if "fmt=json3" in url:
                    return _FakeResp("")
                return _FakeResp("WEBVTT\n\n00:00:01.000 --> 00:00:03.500\nFallback VTT line\n")
        with patch.object(client, "_get_session", return_value=_FakeSess()):
            trk = OnlineSubtitleTrack(lang_code="vi", label="Tiếng Việt", url="https://www.youtube.com/api/timedtext?v=abc&fmt=json3", ext="json3")
            cc_cues = client.fetch_subtitle_cues(trk)
            self.assertEqual(len(cc_cues), 1)
            self.assertEqual(cc_cues[0].text, "Fallback VTT line")
            self.assertTrue(any("fmt=vtt" in u for u in seen_urls))

        # Both skip_translate=False and skip_translate=True return isolated reap-safe workers
        w_full = create_youtube_ai_worker("yt_test1", "in.opus", "out", skip_translate=False)
        w_only = create_youtube_ai_worker("yt_test2", "in.opus", "out", skip_translate=True)
        self.assertFalse(w_full.skip_translate)
        self.assertTrue(w_only.skip_translate)
        self.assertTrue(hasattr(w_full, "_cleanup_process"))
        self.assertTrue(hasattr(w_only, "_cleanup_process"))

        # trim_process_memory is safe on Windows and never evicts live video/WASAPI pages by default
        trim_process_memory()

        # Frozen EXE root resolution for local Whisper models & NVIDIA DLLs
        import sys as _sys
        from ai import pipeline as ai_pipeline_mod
        with patch.object(_sys, "frozen", True, create=True), \
             patch.object(_sys, "executable", r"C:\Program Files\BoTube\BoTube.exe"):
            self.assertEqual(ai_pipeline_mod._resolve_app_root(), r"C:\Program Files\BoTube")
        with patch.object(_sys, "frozen", False, create=True):
            dev_root = Path(ai_pipeline_mod._resolve_app_root()).resolve()
            self.assertTrue((dev_root / "app" / "ai" / "pipeline.py").is_file())

    def test_smtc_media_keys_zero_vol_persistence_stage_sizing_and_settings_sync(self):
        import weakref
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QLabel

        with tempfile.TemporaryDirectory(prefix="botube-yt-batch10-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, tmp):
            yt = window.youtube_online_page
            yt.profile.set_pref("volume", 0.0)
            yt.profile.set_pref("muted", True)
            yt.profile.set_pref("speed", 1.5)
            yt.profile.set_pref("cinema_mode", True)

            # 1. Exact 0% volume must NOT reset to 70% on reload!
            self.assertEqual(yt._saved_volume_pref(), 0.0)
            yt._sync_pref_controls()
            self.assertEqual(yt.vol_slider.value(), 0)
            self.assertAlmostEqual(float(yt.combo_speed.currentData()), 1.5, places=2)
            self.assertTrue(yt._cinema_mode)

            # Reset cinema mode to standard for stage check
            yt._toggle_cinema_mode(False)
            self.assertFalse(yt.profile.get_pref("cinema_mode", True))

            # 2. Debounced volume write flushes immediately on _flush_volume_pref()
            yt.vol_slider.setValue(35)
            yt._flush_volume_pref()
            reloaded = YouTubeOnlineProfileStore(yt.profile.path)
            self.assertAlmostEqual(float(reloaded.get_pref("volume", -1)), 0.35, places=2)

            # 3. Settings Studio -> YouTube Direct Audio 2-way sync
            studio = getattr(window.audio_effects, "settings_studio", None)
            self.assertIsNotNone(studio)
            idx_dir = studio.yt_audio_mode_combo.findData("direct")
            self.assertGreaterEqual(idx_dir, 0)
            studio.yt_audio_mode_combo.setCurrentIndex(idx_dir)
            self.assertTrue(yt.get_audio_passthrough())
            self.assertTrue(yt.player.audio_passthrough)
            self.assertEqual(yt._lbl_hifi_pill.text(), "LITE")
            yt.set_audio_passthrough(False)
            self.assertEqual(studio.yt_audio_mode_combo.currentData(), "hifi")
            self.assertEqual(yt._lbl_hifi_pill.text(), "HI-FI")

            # 4. Windows SMTC & Bluetooth/Headset media keys on YouTube (even when paused / in Pill / other tab!)
            mock_mgr = MagicMock()
            mock_mgr.enabled = True
            window.media_manager = mock_mgr
            item1 = OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Never Gonna Give You Up", channel_name="Rick Astley")
            item2 = OnlineVideoItem(video_id="jNQXAC9IVRw", title="Me at the zoo", channel_name="jawed")
            yt._current_item = item1
            yt._queue = [item1, item2]
            yt._queue_index = 0
            yt.player._stream = ResolvedStream(video_id="dQw4w9WgXcQ", title="Never Gonna Give You Up")

            # Emit playing state -> SMTC updates metadata + Playing status + sets owner to "youtube"
            yt._on_player_state_changed(True)
            mock_mgr.update_meta.assert_called_with("Never Gonna Give You Up", "Rick Astley")
            mock_mgr.set_status.assert_called_with(True)
            self.assertEqual(window._last_media_owner, "youtube")

            # Pause YouTube AND switch away to Settings tab -> Bluetooth Play must STILL resume YouTube!
            yt.player._is_playing = False
            yt.player._is_paused = True
            yt._on_player_state_changed(False)
            window.content_stack.setCurrentIndex(4)  # Settings tab
            self.assertTrue(window._is_youtube_online_controlling_media())

            with patch.object(yt.player, "play") as mock_play, patch.object(yt, "play_next") as mock_next:
                window._hardware_play()
                mock_play.assert_called_once()
                window._hw_last_skip_mono = 0.0
                window._hardware_next()
                mock_next.assert_called_once()

            # 5. MainWindow geometry persistence round-trip inside sandboxed storage
            window.resize(1340, 820)
            window._save_window_state()
            self.assertTrue(window._window_state_file().is_file())
            window.resize(1000, 680)
            window._restore_saved_window_state()
            self.assertGreaterEqual(window.width(), 1200)
            self.assertGreaterEqual(window.height(), 750)

            # 6. Fixed generous 16:9 stage frame sizing (standard & cinema)
            window.resize(1600, 960)
            yt._show_view(yt.VIEW_WATCH, record_nav=False)
            yt._sync_stage_frame_geometry()
            std_h = yt.stage_frame.height()
            self.assertGreaterEqual(std_h, 460)
            yt._toggle_cinema_mode(True)
            cin_h = yt.stage_frame.height()
            self.assertGreaterEqual(cin_h, 540)
            self.assertGreaterEqual(cin_h, std_h)

            # 7. Incremental home-grid batching renders every card without dropping items
            batch_items = [
                OnlineVideoItem(video_id=f"vid{i:08d}", title=f"Track {i}", channel_name="Channel")
                for i in range(18)
            ]
            yt._show_view(yt.VIEW_HOME, record_nav=False)
            yt._populate_home_grid(batch_items)
            for _ in range(10):
                pump(40)
                if not yt._grid_pending_items:
                    break
            self.assertEqual(yt.home_grid.count(), 18)

            # 8. Off-thread QImage thumbnail decoder produces rounded QPixmap and respects trim_memory
            img = QImage(480, 270, QImage.Format.Format_ARGB32)
            img.fill(QColor("#38BDF8"))
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            buf.close()
            lbl = QLabel()
            from ui.pages.youtube_online_page import _ThumbDecodeRunnable
            yt._thumbs._decoding_targets["https://example.invalid/t.png"] = [(weakref.ref(lbl), QSize(160, 90), 8, None)]
            task = _ThumbDecodeRunnable(
                yt._thumbs._gen,
                "https://example.invalid/t.png",
                bytes(ba),
                {(160, 90, 8)},
                yt._thumbs.MAX_DECODE_WIDTH,
                yt._thumbs._decode_signals,
            )
            task.run()
            pump(40)
            self.assertFalse(lbl.pixmap().isNull())
            self.assertEqual(lbl.pixmap().width(), 160)
            self.assertEqual(lbl.pixmap().height(), 90)
            self.assertLessEqual(yt._thumbs.MAX_CACHE, 80)
            lbl.deleteLater()

    def test_ui_craft_and_ultra_lite_old_pc_mode(self):
        """Verify UI craft bugfixes + 1-click Ultra-Lite Old-PC Mode sync, RAM/CPU caps, and offline isolation."""
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QSizePolicy
        from ui.pages.youtube_online_page import _CleanCheckBox, _CleanComboBox

        with tempfile.TemporaryDirectory(prefix="botube-yt-lite-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _root):
            yt = window.youtube_online_page
            studio = getattr(window.audio_effects, "settings_studio", None)
            self.assertIsNotNone(studio)

            # 1. UI Craft structural fixes (no box-in-box, clean combos, default 1080p HD, download pill)
            self.assertIsInstance(yt.combo_sub_mode, _CleanComboBox)
            self.assertIsInstance(yt.combo_quality, _CleanComboBox)
            self.assertIsInstance(yt.combo_speed, _CleanComboBox)
            self.assertEqual(yt.combo_quality.currentData(), "1080p")
            self.assertEqual(yt.watch_right_panel.objectName(), "ytRightRail")
            self.assertEqual(yt.btn_dl_video.objectName(), "ytDownloadPill")
            self.assertEqual(yt.btn_ultra_lite.objectName(), "ytLiteToggle")

            # 2. Account Dialog collapsible Cookie Guide + clean checkboxes + Ultra-Lite checkbox
            dlg = _YouTubeAccountDialog(yt.profile, client=yt.client, parent=yt)
            self.addCleanup(dlg.deleteLater)
            self.assertIsInstance(dlg.combo_browser, _CleanComboBox)
            self.assertIsInstance(dlg.chk_ultra_lite, _CleanCheckBox)
            self.assertIsInstance(dlg.chk_audio_passthrough, _CleanCheckBox)
            self.assertTrue(dlg.lbl_g_body.isHidden())
            dlg.btn_toggle_guide.click()
            self.assertFalse(dlg.lbl_g_body.isHidden())
            dlg.btn_toggle_guide.click()
            self.assertTrue(dlg.lbl_g_body.isHidden())
            dlg.setParent(None)
            dlg.deleteLater()
            pump(15)

            # 3. 1-Click Ultra-Lite Mode ON from Settings Studio -> syncs to YouTube Top Bar, Player, Thumbs, Slider, Stage!
            offline_enabled_before = bool(window.audio_effects.profile.enabled)
            self.assertFalse(yt.get_ultra_lite_mode())
            studio.chk_yt_ultra_lite.setChecked(True)
            pump(30)
            self.assertTrue(yt.get_ultra_lite_mode())
            self.assertTrue(yt.btn_ultra_lite.isChecked())
            self.assertTrue(yt.player.ultra_lite_mode)
            self.assertTrue(yt.player.effective_direct_audio)
            self.assertEqual(yt.player._clock_timer.interval(), 220)
            self.assertEqual(yt._thumbs.MAX_DECODE_WIDTH, 224)
            self.assertEqual(yt._thumbs.MAX_CACHE, 24)
            self.assertEqual(yt._thumbs.MAX_RENDERED, 28)
            self.assertTrue(yt.seek_slider._ultra_lite)
            self.assertTrue(yt.audio_stage._ultra_lite)
            self.assertEqual(yt._lbl_hifi_pill.text(), "ULTRA")
            self.assertIn("ULTRA-LITE", yt.audio_stage.lbl_audio_subpill.text())
            # Offline audio profile stays 100% untouched!
            self.assertEqual(bool(window.audio_effects.profile.enabled), offline_enabled_before)

            # 4. Ultra-Lite caps Home Grid to 20 items, skips auto-comments & background next pre-resolve, prefers progressive <=720p!
            many_items = [
                OnlineVideoItem(video_id=f"lite{i:07d}", title=f"Lite Video {i}", channel_name="Ch")
                for i in range(32)
            ]
            yt._show_view(yt.VIEW_HOME, record_nav=False)
            yt._populate_home_grid(many_items)
            self.assertEqual(len(yt._grid_items), 20)

            sample_stream = ResolvedStream(
                video_id="dQw4w9WgXcQ",
                title="Smooth Test",
                audio_url="https://cdn/audio.opus",
                progressive_url="https://cdn/720_prog.mp4",
                video_streams={
                    "1080p": {"url": "https://cdn/1080_dash.mp4", "progressive": False, "vcodec": "av01"},
                    "720p": {"url": "https://cdn/720_prog.mp4", "progressive": True, "vcodec": "avc1"},
                },
                duration_sec=180.0,
            )
            with patch.object(yt.player._qt_player, "setSource") as mock_src, \
                 patch.object(yt.player._qt_player, "play"), \
                 patch.object(yt.player, "_ensure_direct_audio_player") as mock_dual_audio:
                yt.player.load_and_play(sample_stream, audio_only=False, quality="1080p")
                self.assertTrue(mock_src.called)
                self.assertIn("720_prog.mp4", mock_src.call_args[0][0].toString())
                # Single-stream progressive in Ultra-Lite -> NEVER launches 2nd audio player or FFmpeg!
                mock_dual_audio.assert_not_called()
                self.assertFalse(yt.player._using_hifi)

            yt._current_item = OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Smooth Test", channel_name="Ch")
            with patch.object(yt, "_load_comments_async") as mock_cmts, \
                 patch.object(yt, "_maybe_preresolve_next") as mock_pre:
                yt._on_watch_info_ready(
                    OnlineWatchInfo(video_id="dQw4w9WgXcQ", title="Smooth Test", comment_token="tok123")
                )
                mock_cmts.assert_not_called()
                yt._maybe_preresolve_next()
                mock_pre.assert_called_once()  # patched wrapper called directly; real method early-returns

            # Verify real _maybe_preresolve_next does NOT spawn worker in Ultra-Lite
            with patch.object(yt, "_run_async") as mock_async:
                yt._queue = [yt._current_item, OnlineVideoItem(video_id="jNQXAC9IVRw", title="Next")]
                yt._queue_index = 0
                yt._maybe_preresolve_next()
                mock_async.assert_not_called()

            # 5. Toggle OFF from YouTube Top Bar -> syncs back to Settings Studio & restores normal flagship caps!
            yt.btn_ultra_lite.setChecked(False)
            pump(30)
            self.assertFalse(yt.get_ultra_lite_mode())
            self.assertFalse(studio.chk_yt_ultra_lite.isChecked())
            self.assertFalse(yt.player.ultra_lite_mode)
            self.assertEqual(yt.player._clock_timer.interval(), 80)
            self.assertEqual(yt._thumbs.MAX_DECODE_WIDTH, 440)
            self.assertEqual(yt._thumbs.MAX_CACHE, 76)
            self.assertFalse(yt.seek_slider._ultra_lite)
            self.assertFalse(yt.stage_spinner._ultra_lite)
            self.assertFalse(yt.audio_stage._ultra_lite)
            self.assertEqual(yt._lbl_hifi_pill.text(), "HI-FI")

            # Verify centered YouTube-style circular spinner activates on buffering and stops cleanly
            yt._show_view(yt.VIEW_WATCH, record_nav=False)
            yt._on_buffering_changed(True)
            self.assertTrue(yt._stage_loading_active)
            yt._on_buffering_changed(False)
            self.assertFalse(yt._stage_loading_active)
            self.assertFalse(yt.stage_spinner._timer.isActive())

            # 5b. Seek NEVER deadlocks/pauses QMediaPlayer, and Fullscreen keeps compact 84px control bar!
            yt.player._stream = sample_stream
            yt.player._using_hifi = True
            yt.player._is_playing = True
            yt.player._is_paused = False
            yt.player._audio_only = False
            with patch.object(yt.player._qt_player, "source", return_value=QUrl("https://cdn/1080_dash.mp4")), \
                 patch.object(yt.player._qt_player, "setPosition") as mock_setpos, \
                 patch.object(yt.player._qt_player, "pause") as mock_pause, \
                 patch.object(yt.player._qt_player, "play") as mock_play, \
                 patch.object(yt.player, "_reconfigure_hifi_only"):
                yt.player.seek(45000)
                mock_setpos.assert_called_with(45000)
                mock_pause.assert_not_called()
                mock_play.assert_called()
            yt.player._is_playing = False
            yt.player._using_hifi = False

            with patch.object(window, "showFullScreen"), patch.object(window, "showNormal"):
                yt._toggle_fullscreen_stage()
                pump(30)
                self.assertEqual(yt.ctrl_box.height(), 84)
                self.assertEqual(yt.stage_frame.sizePolicy().verticalPolicy(), QSizePolicy.Policy.Expanding)
                yt.exit_fullscreen_stage()
                pump(30)
                self.assertEqual(yt.ctrl_box.height(), 84)

            # 5c. DPAPI Vault write-back saves rotated cookies & account snapshots pre-hydrate in 0ms!
            raw_ck1 = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tTOK_OLD\n"
            raw_ck2 = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tTOK_ROTATED\n"
            src_ck = Path(yt_store_td) / "init_cookies.txt"
            src_ck.write_text(raw_ck1, encoding="utf-8")
            ok_imp, _ = import_cookies_into_vault(src_ck, wipe_source=True)
            self.assertTrue(ok_imp)
            with yt.client._ephemeral_cookie_args("", COOKIE_VAULT_SENTINEL) as ck_args:
                self.assertEqual(len(ck_args), 2)
                Path(ck_args[1]).write_text(raw_ck2, encoding="utf-8")
            self.assertIn(b"TOK_ROTATED", read_cookie_vault_bytes())

            yt.profile.save_account_snapshot("liked", [OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Persisted Like")])
            reloaded_prof = YouTubeOnlineProfileStore(yt.profile.path)
            snap = reloaded_prof.get_account_snapshot("liked")
            self.assertEqual(len(snap), 1)
            self.assertEqual(snap[0].title, "Persisted Like")

            # 6. 100% VI/EN i18n check in English mode (zero leftover Vietnamese across YouTube, Dialog & Settings!)
            set_language("en", persist=False)
            pump(40)
            self.assertEqual(_collect_leftover_vietnamese(yt), [])
            dlg_en = _YouTubeAccountDialog(yt.profile, client=yt.client, parent=yt)
            self.addCleanup(dlg_en.deleteLater)
            self.assertEqual(_collect_leftover_vietnamese(dlg_en), [])
            self.assertEqual(_collect_leftover_vietnamese(studio.page), [])
            set_language("vi", persist=False)
            pump(20)

    def test_fast_seek_m4a_selection_spinner_advance_and_sub_label_polish(self):
        """Verify fast M4A sidx selection, Qt6 BufferingMedia immunity, clean unpause, and compact Auto CC labels."""
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtWidgets import QApplication
        from core.youtube_online_client import YouTubeOnlineClient
        from core.youtube_online_player import (
            OnlineAudioStreamEngine,
            OnlineVideoSurface,
            YouTubeOnlinePlaybackController,
        )

        # 1. _build_resolved_stream picks highest-bitrate M4A in audio_m4a_url while keeping Opus in audio_url,
        #    and normalizes verbose Vietnamese/English auto-generated subtitle labels cleanly!
        fake_info = {
            "title": "Long Anime Episode",
            "duration": 1440.0,
            "formats": [
                {"url": "https://cdn/audio_139.m4a", "ext": "m4a", "protocol": "https", "acodec": "mp4a.40.5", "vcodec": "none", "abr": 48.0, "asr": 22050},
                {"url": "https://cdn/audio_140.m4a", "ext": "m4a", "protocol": "https", "acodec": "mp4a.40.2", "vcodec": "none", "abr": 128.0, "asr": 44100},
                {"url": "https://cdn/audio_251.webm", "ext": "webm", "protocol": "https", "acodec": "opus", "vcodec": "none", "abr": 140.0, "asr": 48000},
                {"url": "https://cdn/v720.mp4", "ext": "mp4", "protocol": "https", "acodec": "none", "vcodec": "avc1.4D401F", "width": 1280, "height": 720, "fps": 24},
            ],
            "automatic_captions": {
                "ja": [{"ext": "json3", "url": "https://cdn/ja.json3", "name": "Tiếng Nhật (được tạo tự động)"}],
                "en": [{"ext": "json3", "url": "https://cdn/en.json3", "name": "English (auto-generated)"}],
            },
        }
        stream_long = YouTubeOnlineClient._build_resolved_stream("PK5k0R53BO0", fake_info)
        self.assertEqual(stream_long.audio_url, "https://cdn/audio_251.webm")
        self.assertEqual(stream_long.audio_m4a_url, "https://cdn/audio_140.m4a")
        sub_labels = {t.lang_code: t.label for t in stream_long.subtitles}
        self.assertEqual(sub_labels.get("ja"), "Tiếng Nhật (Auto)")
        self.assertEqual(sub_labels.get("en"), "English (Auto)")

        # 2. Hi-Fi keeps Opus 48kHz for music (<=8 min) & Audio-Only, switches to fast-seek M4A for long videos (>8 min)
        _app = QApplication.instance() or QApplication([])
        surf = OnlineVideoSurface()
        ctrl = YouTubeOnlinePlaybackController(surf)
        stream_music = ResolvedStream(
            video_id="dQw4w9WgXcQ",
            title="Short Song",
            duration_sec=213.0,
            audio_url="https://cdn/music_251.webm",
            audio_m4a_url="https://cdn/music_140.m4a",
            audio_codec="opus",
            audio_sr=48000,
            audio_abr=130.0,
            video_streams={"1080p": {"url": "https://cdn/v1080.mp4", "height": 1080}},
        )
        ctrl._audio_only = False
        self.assertEqual(ctrl._pick_hifi_audio_source(stream_music)[0], "https://cdn/music_251.webm")
        self.assertEqual(ctrl._pick_hifi_audio_source(stream_long)[0], "https://cdn/audio_140.m4a")
        ctrl._audio_only = True
        self.assertEqual(ctrl._pick_hifi_audio_source(stream_long)[0], "https://cdn/audio_251.webm")
        ctrl._audio_only = False

        # 3. Direct Dual mode selects audio_m4a_url over WebM Opus & immune to Qt6 BufferingMedia stuck spinner!
        ctrl.set_audio_passthrough(True)
        buf_events: list[bool] = []
        ctrl.buffering_changed.connect(buf_events.append)
        da_pl, _da_out = ctrl._ensure_direct_audio_player()
        with patch.object(da_pl, "setSource") as mock_da_src, \
             patch.object(da_pl, "play"), \
             patch.object(ctrl._qt_player, "setSource"), \
             patch.object(ctrl._qt_player, "play"):
            ctrl.load_and_play(stream_long, audio_only=False, quality="720p")
            self.assertTrue(ctrl._using_direct_dual)
            self.assertEqual(mock_da_src.call_args[0][0].toString(), "https://cdn/audio_140.m4a")
        self.assertTrue(ctrl._last_buffering)

        # Simulate Qt 6.10 reporting BufferingMedia continuously while frames genuinely advance!
        with patch.object(da_pl, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
             patch.object(da_pl, "mediaStatus", return_value=QMediaPlayer.MediaStatus.BufferingMedia), \
             patch.object(da_pl, "position", return_value=420), \
             patch.object(ctrl._qt_player, "source", return_value=QUrl("https://cdn/v720.mp4")), \
             patch.object(ctrl._qt_player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
             patch.object(ctrl._qt_player, "mediaStatus", return_value=QMediaPlayer.MediaStatus.BufferingMedia), \
             patch.object(ctrl._qt_player, "position", return_value=410):
            ctrl._on_clock_tick()
            self.assertFalse(ctrl._last_buffering)
            # Even if Qt fires mediaStatusChanged(BufferingMedia), spinner MUST stay OFF!
            ctrl._on_qt_media_status(QMediaPlayer.MediaStatus.BufferingMedia)
            self.assertFalse(ctrl._last_buffering)

        # 4. Direct Dual pause -> resume does NOT redundantly re-seek or flash buffering spinner!
        buf_events.clear()
        with patch.object(da_pl, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
             patch.object(da_pl, "position", return_value=420), \
             patch.object(da_pl, "pause"), \
             patch.object(ctrl._qt_player, "pause"):
            ctrl.pause()
        with patch.object(da_pl, "source", return_value=QUrl("https://cdn/audio_140.m4a")), \
             patch.object(da_pl, "position", return_value=420), \
             patch.object(da_pl, "setPosition") as mock_da_seek, \
             patch.object(da_pl, "play"), \
             patch.object(ctrl._qt_player, "source", return_value=QUrl("https://cdn/v720.mp4")), \
             patch.object(ctrl._qt_player, "position", return_value=410), \
             patch.object(ctrl._qt_player, "setPosition") as mock_v_seek, \
             patch.object(ctrl._qt_player, "play"):
            ctrl.play()
            mock_da_seek.assert_not_called()
            mock_v_seek.assert_not_called()
            self.assertFalse(ctrl._last_buffering)

        # 5. OnlineAudioStreamEngine._spawn_ffmpeg omits `-avioflags direct` (keeps FFmpeg buffered HTTPS fast-seek!)
        eng = OnlineAudioStreamEngine()
        with patch("core.youtube_online_player.find_tool", return_value="ffmpeg.exe"), \
             patch("subprocess.Popen") as mock_popen:
            eng._spawn_ffmpeg("https://cdn/audio_140.m4a", 400000, 0, "anull", out_sr=48000)
            cmd = mock_popen.call_args[0][0]
            self.assertNotIn("-avioflags", cmd)
            self.assertIn("-ss", cmd)
            self.assertIn("400.000", cmd)

        ctrl.shutdown()
        surf.deleteLater()

    def test_non_destructive_cookie_vault_merge_sapisidhash_and_auto_watcher(self):
        """Verify DPAPI vault never loses SAPISID on partial rotation, SAPISIDHASH direct sync works, and Downloads watcher auto-imports."""
        import requests as _requests
        from core.youtube_online_client import (
            COOKIE_VAULT_SENTINEL,
            YouTubeOnlineClient,
            build_sapisidhash_header,
            cookie_vault_path,
            import_cookies_into_vault,
            merge_rotated_cookie_bytes,
            read_cookie_vault_bytes,
            validate_netscape_cookie_text,
        )

        # 1. LOGIN_INFO alone without SAPISID/SID must NOT pass as authenticated
        login_only = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1893456000\tLOGIN_INFO\tSOME_INFO\n"
        ok_fmt, _m, has_auth = validate_netscape_cookie_text(login_only)
        self.assertTrue(ok_fmt)
        self.assertFalse(has_auth)

        with tempfile.TemporaryDirectory(prefix="botube-ck-merge-") as td:
            vp = Path(td) / "youtube-cookies.vault"
            src = Path(td) / "init_cookies.txt"
            src.write_text(
                "# Netscape HTTP Cookie File\n"
                ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tSAPI_ORIG_123\n"
                "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1893456000\t__Secure-1PSID\tPSID_ORIG_456\n"
                "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1893456000\t__Secure-1PSIDTS\tTS_OLD_001\n",
                encoding="utf-8",
            )
            ok_imp, _ = import_cookies_into_vault(src, wipe_source=True, vault_path=vp)
            self.assertTrue(ok_imp)

            # 2. Non-destructive merge updates __Secure-1PSIDTS while REFUSING to delete SAPISID!
            partial_rot = (
                "# Netscape HTTP Cookie File\n"
                ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tdeleted\n"
                "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1893456000\t__Secure-1PSIDTS\tTS_ROTATED_999\n"
            ).encode("utf-8")
            self.assertTrue(merge_rotated_cookie_bytes(partial_rot, vault_path=vp))
            merged_txt = read_cookie_vault_bytes(vp).decode("utf-8")
            self.assertIn("SAPI_ORIG_123", merged_txt)
            self.assertIn("PSID_ORIG_456", merged_txt)
            self.assertIn("TS_ROTATED_999", merged_txt)
            self.assertNotIn("TS_OLD_001", merged_txt)

            # 3. Direct SAPISIDHASH authenticated InnerTube /browse returns Liked Videos in 1 HTTP call & rotates Set-Cookie!
            hdr = build_sapisidhash_header({"SAPISID": "SAPI_ORIG_123"}, now_ts=1700000000)
            self.assertIn("SAPISIDHASH 1700000000_", hdr)
            self.assertIn("SAPISID1PHASH 1700000000_", hdr)

            fake_resp = MagicMock()
            fake_resp.status_code = 200
            jar = _requests.cookies.RequestsCookieJar()
            jar.set("__Secure-1PSIDTS", "TS_FROM_INNERTUBE_777", domain=".youtube.com", path="/")
            fake_resp.cookies = jar
            fake_resp.json.return_value = {
                "header": {"playlistHeaderRenderer": {"title": {"simpleText": "Video đã thích"}}},
                "contents": {
                    "playlistVideoRenderer": {
                        "videoId": "dQw4w9WgXcQ",
                        "title": {"runs": [{"text": "Direct SAPISIDHASH Song"}]},
                        "shortBylineText": {"runs": [{"text": "Rick Astley"}]},
                        "lengthText": {"simpleText": "3:33"},
                    }
                },
            }
            client = YouTubeOnlineClient()
            with patch("core.youtube_online_client.cookie_vault_path", return_value=vp), \
                 patch("requests.post", return_value=fake_resp):
                title, items = client.fetch_playlist(":ytfav", cookies_file=COOKIE_VAULT_SENTINEL)
                self.assertEqual(title, "Video đã thích")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].title, "Direct SAPISIDHASH Song")
            self.assertIn(b"TS_FROM_INNERTUBE_777", read_cookie_vault_bytes(vp))

            # Logged-out guest response (`logged_out=1`) is cleanly rejected so fallback triggers!
            fake_guest = MagicMock()
            fake_guest.status_code = 200
            fake_guest.cookies = _requests.cookies.RequestsCookieJar()
            fake_guest.json.return_value = {
                "responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_out", "value": "1"}]}]},
                "contents": {},
            }
            with patch("core.youtube_online_client.cookie_vault_path", return_value=vp), \
                 patch("requests.post", return_value=fake_guest):
                self.assertIsNone(client._fetch_personal_via_sapisidhash(":ytfav", cookies_file=COOKIE_VAULT_SENTINEL))

            # 4. Zero-click Downloads watcher in _YouTubeAccountDialog auto-imports & shreds fresh cookies.txt!
            from PySide6.QtWidgets import QApplication
            _app = QApplication.instance() or QApplication([])
            prof = YouTubeOnlineProfileStore(Path(td) / "profile.json")
            dl_dir = Path(td) / "Downloads"
            dl_dir.mkdir()
            with patch("core.youtube_online_client.cookie_vault_path", return_value=vp):
                dlg = _YouTubeAccountDialog(prof, client=client)
                dlg._start_downloads_cookie_watcher()
                fresh_ck = dl_dir / "www.youtube.com_cookies.txt"
                fresh_ck.write_text(
                    "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tWATCHER_SAPI_888\n",
                    encoding="utf-8",
                )
                with patch.object(dlg, "_on_verify_connection") as mock_ver:
                    self.assertTrue(dlg._poll_downloads_for_fresh_cookie(dl_dir))
                    mock_ver.assert_called_once()
                self.assertFalse(fresh_ck.exists())
                self.assertFalse(dlg._dl_watch_timer.isActive())
                self.assertIn(b"WATCHER_SAPI_888", read_cookie_vault_bytes(vp))
                dlg.close()
                dlg.deleteLater()

    def test_mid_playback_recovery_and_premature_eof_never_restart_from_zero(self):
        """Verify stream recovery preserves live position, premature CDN EOF recovers in-place, and zero-glitch never rewinds."""
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtWidgets import QApplication
        from core.youtube_online_player import OnlineVideoSurface, YouTubeOnlinePlaybackController

        _app = QApplication.instance() or QApplication([])
        surf = OnlineVideoSurface()
        ctrl = YouTubeOnlinePlaybackController(surf)
        stream = ResolvedStream(
            video_id="nhu0hEgk_Rw",
            title="Anime Ep 4",
            duration_sec=1440.0,
            audio_url="https://cdn/audio.opus",
            audio_m4a_url="https://cdn/audio.m4a",
            video_streams={"720p": {"url": "https://cdn/v720.mp4", "height": 720}},
        )

        # 1. Pending start_ms fires immediately on BufferingMedia (Qt 6.10 fast-path)
        ctrl.set_audio_passthrough(True)
        da_pl, _da_out = ctrl._ensure_direct_audio_player()
        with patch.object(da_pl, "setSource"), patch.object(da_pl, "play"), \
             patch.object(ctrl._qt_player, "setSource"), patch.object(ctrl._qt_player, "play"):
            ctrl.load_and_play(stream, audio_only=False, quality="720p", start_ms=330000)
        with patch.object(da_pl, "setPosition") as mock_da_pos, \
             patch.object(ctrl._qt_player, "setPosition") as mock_v_pos:
            ctrl._on_direct_audio_status(QMediaPlayer.MediaStatus.BufferingMedia)
            ctrl._on_qt_media_status(QMediaPlayer.MediaStatus.BufferingMedia)
            mock_da_pos.assert_called_once_with(330000)
            mock_v_pos.assert_called_once_with(330000)

        # 2. Transient 0ms position glitch during active playback at 330s must NOT drop position_ms() to 0!
        ctrl._seek_settle_until = 0.0
        ctrl._awaiting_seek_pos_ms = None
        ctrl._last_pos_ms = 330000
        with patch.object(da_pl, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
             patch.object(da_pl, "position", return_value=0):
            self.assertEqual(ctrl.position_ms(), 330000)

        # 3. Premature CDN EndOfMedia at 330s/1440s must recover in-place at 330s (NEVER emit track_ended!)
        ended_events: list[bool] = []
        ctrl.track_ended.connect(lambda: ended_events.append(True))
        with patch.object(da_pl, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
             patch.object(da_pl, "position", return_value=330000), \
             patch.object(da_pl, "setPosition") as mock_da_rec, \
             patch.object(da_pl, "play"), \
             patch.object(ctrl._qt_player, "source", return_value=QUrl("https://cdn/v720.mp4")), \
             patch.object(ctrl._qt_player, "setPosition") as mock_v_rec, \
             patch.object(ctrl._qt_player, "play"):
            ctrl._on_direct_audio_status(QMediaPlayer.MediaStatus.EndOfMedia)
            self.assertEqual(ended_events, [])
            self.assertFalse(ctrl._eof_emitted)
            mock_da_rec.assert_called_once_with(330000)
            mock_v_rec.assert_called_once_with(330000)

        # 4. Page-level _on_stream_recovery_needed captures live position & passes start_ms into load_and_play!
        with tempfile.TemporaryDirectory(prefix="botube-yt-rec-") as yt_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_td)):
            from ui.pages.youtube_online_page import YouTubeOnlinePage
            page = YouTubeOnlinePage()
            page._current_item = OnlineVideoItem(video_id="nhu0hEgk_Rw", title="Anime Ep 4")
            page.player._stream = stream
            page.player._last_pos_ms = 330000
            with patch.object(page.player, "position_ms", return_value=330000), \
                 patch.object(page, "_run_async"):
                page._on_stream_recovery_needed("nhu0hEgk_Rw")
                self.assertEqual(page._stream_recovery_resume_ms, 330000)
            with patch.object(page.player, "load_and_play") as mock_lp, \
                 patch.object(page.player, "position_ms", return_value=332500):
                page._on_stream_resolved(stream)
                self.assertEqual(mock_lp.call_args.kwargs.get("start_ms"), 332500)
                self.assertEqual(page._stream_recovery_resume_ms, 0)
            page.shutdown()
            page.deleteLater()

        ctrl.shutdown()
        surf.deleteLater()

    def test_fullscreen_and_pill_preserve_maximized_window_state_and_input_guards(self):
        """Verify Bugs.txt fix: exiting YouTube/Offline fullscreen & Pill restores Maximized state instead of shrinking."""
        from PySide6.QtWidgets import QApplication

        with tempfile.TemporaryDirectory(prefix="botube-yt-fsmax-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _root):
            yt = window.youtube_online_page
            sample = OnlineVideoItem(video_id="dQw4w9WgXcQ", title="FS Restore Test", channel_name="YT")

            # 1. Cannot enter blank fullscreen from VIEW_HOME with no active watch view
            yt._show_view(yt.VIEW_HOME, record_nav=False)
            yt._current_item = None
            yt._toggle_fullscreen_stage()
            self.assertFalse(yt._is_fullscreen_stage)
            self.assertEqual(yt.stack.currentIndex(), yt.VIEW_HOME)

            # 2. YouTube Fullscreen entered while Maximized MUST call showMaximized() on exit (NEVER showNormal()!)
            yt._current_item = sample
            yt._show_view(yt.VIEW_WATCH, record_nav=False)
            with patch.object(window, "isMaximized", return_value=True), \
                 patch.object(window, "showFullScreen") as mock_fs, \
                 patch.object(window, "isFullScreen", return_value=True), \
                 patch.object(window, "showMaximized") as mock_max, \
                 patch.object(window, "showNormal") as mock_norm:
                yt._toggle_fullscreen_stage()
                mock_fs.assert_called_once()
                self.assertTrue(yt._pre_fs_was_maximized)
                yt.exit_fullscreen_stage()
                mock_max.assert_called_once()
                mock_norm.assert_not_called()

            # 3. YouTube Fullscreen entered while Normal MUST call showNormal() on exit
            with patch.object(window, "isMaximized", return_value=False), \
                 patch.object(window, "showFullScreen") as mock_fs, \
                 patch.object(window, "isFullScreen", return_value=True), \
                 patch.object(window, "showMaximized") as mock_max, \
                 patch.object(window, "showNormal") as mock_norm:
                yt._toggle_fullscreen_stage()
                mock_fs.assert_called_once()
                self.assertFalse(yt._pre_fs_was_maximized)
                yt.exit_fullscreen_stage()
                mock_norm.assert_called_once()
                mock_max.assert_not_called()

            # 4. YouTube Pill mode entered while Maximized MUST call showMaximized() on restore
            with patch.object(window, "isMaximized", return_value=True), \
                 patch.object(window, "hide"), \
                 patch.object(window, "showMaximized") as mock_max, \
                 patch.object(window, "showNormal") as mock_norm:
                yt.toggle_pill_mode()
                self.assertTrue(yt._pre_pill_was_maximized)
                yt.exit_pill_mode()
                mock_max.assert_called_once()
                mock_norm.assert_not_called()

            # 5. Offline toggle_fullscreen() entered while Maximized MUST call showMaximized() on exit
            window.content_stack.setCurrentIndex(0)
            with patch.object(window, "isFullScreen", return_value=False), \
                 patch.object(window, "isMaximized", return_value=True), \
                 patch.object(window, "showFullScreen") as mock_off_fs:
                window.toggle_fullscreen()
                mock_off_fs.assert_called_once()
                self.assertTrue(window._pre_fs_was_maximized)
            with patch.object(window, "isFullScreen", return_value=True), \
                 patch.object(window, "showMaximized") as mock_off_max, \
                 patch.object(window, "showNormal") as mock_off_norm:
                window.toggle_fullscreen()
                mock_off_max.assert_called_once()
                mock_off_norm.assert_not_called()

            # 6. Typing in YouTube search box must NOT trigger fullscreen or volume shortcuts
            window.content_stack.setCurrentWidget(yt)
            with patch.object(QApplication, "focusWidget", return_value=yt.search_input), \
                 patch.object(yt, "_toggle_fullscreen_stage") as mock_yt_fs, \
                 patch.object(yt, "adjust_volume") as mock_yt_vol:
                window.toggle_fullscreen()
                window.adjust_volume(0.05)
                mock_yt_fs.assert_not_called()
                mock_yt_vol.assert_not_called()

            # 7. Pausing saves live watch position into watch_history (not stuck at 0.0)
            yt._current_item = sample
            with patch.object(yt.player, "position_ms", return_value=95000):
                yt._on_player_state_changed(False)
            raw_hist = yt.profile._data["watch_history"]
            self.assertTrue(any(h["video_id"] == "dQw4w9WgXcQ" and h["position_sec"] >= 90.0 for h in raw_hist))

    def test_upgrade1_modularized_widgets_and_dialogs_backward_compatible_reexports(self):
        """Verify Upgrade 1: yt_widgets & yt_dialogs split cleanly with 100% backward-compatible re-exports."""
        from ui.pages import youtube_online_page as yop
        from ui.pages import yt_dialogs, yt_widgets

        for sym in (
            "YOUTUBE_PAGE_STYLE",
            "_TaskWorker",
            "_OnlineThumbnailLoader",
            "_ClickSeekSlider",
            "_StageSpinnerOverlay",
            "_StageHudOverlay",
            "_AmbientAudioStage",
            "_OnlineVideoCard",
            "_CompactRelatedRow",
            "_ThumbProgressStrip",
        ):
            self.assertTrue(hasattr(yt_widgets, sym), f"Missing {sym} in yt_widgets")
            self.assertIs(getattr(yop, sym), getattr(yt_widgets, sym))

        for sym in (
            "ACCOUNT_DIALOG_STYLE",
            "_YouTubeAccountDialog",
            "_YouTubeMiniPlayerWindow",
            "_YouTubePillWindow",
        ):
            self.assertTrue(hasattr(yt_dialogs, sym), f"Missing {sym} in yt_dialogs")
            self.assertIs(getattr(yop, sym), getattr(yt_dialogs, sym))

    def test_upgrade2_smart_resume_online_and_history_progress_bars(self):
        """Verify Upgrade 2: YouTube ALWAYS starts from 0:00 by default, offers opt-in resume ONLY for 15m+ videos, never on Next/Prev."""
        from ui.pages.youtube_online_page import YouTubeOnlinePage
        from ui.pages.yt_widgets import _CompactRelatedRow, _OnlineVideoCard

        with tempfile.TemporaryDirectory(prefix="botube-yt-resume-") as td:
            profile = YouTubeOnlineProfileStore(Path(td) / "profile.json")
            song_item = OnlineVideoItem(
                video_id="dQw4w9WgXcQ",
                title="Music Track MV",
                channel_name="Music Studio",
                duration_text="5:00",
                duration_sec=300,
            )
            podcast_item = OnlineVideoItem(
                video_id="M7lc1UVf-VE",
                title="Long Podcast",
                channel_name="Tech Studio",
                duration_text="30:00",
                duration_sec=1800,
            )
            profile.record_watch(song_item, position_sec=140.0)
            profile.record_watch(podcast_item, position_sec=185.0)
            self.assertAlmostEqual(profile.get_watch_position("M7lc1UVf-VE"), 185.0, places=1)
            pmap = profile.get_watch_progress_map()
            self.assertIn("M7lc1UVf-VE", pmap)
            self.assertAlmostEqual(pmap["M7lc1UVf-VE"], 185.0 / 1800.0, places=2)

            # Near-EOF (>= duration - 12s) should NOT trigger resume or progress bar
            item_done = OnlineVideoItem(video_id="9bZkp7q19f0", title="Done Video", duration_sec=300)
            profile.record_watch(item_done, position_sec=295.0)
            self.assertEqual(profile.get_watch_position("9bZkp7q19f0"), 0.0)
            self.assertNotIn("9bZkp7q19f0", profile.get_watch_progress_map())

            page = YouTubeOnlinePage(profile_store=profile, client=YouTubeOnlineClient(profile_store=profile))
            try:
                # Cards & compact rows render red progress strip when progress_ratio is present
                card = _OnlineVideoCard(podcast_item, page._thumbs, progress_ratio=pmap["M7lc1UVf-VE"])
                self.assertIsNotNone(card._progress_bar)
                card_zero = _OnlineVideoCard(item_done, page._thumbs, progress_ratio=0.0)
                self.assertIsNone(card_zero._progress_bar)
                row = _CompactRelatedRow(podcast_item, page._thumbs, index_num=1, progress_ratio=pmap["M7lc1UVf-VE"])
                self.assertIsNotNone(row._progress_bar)
                card.deleteLater()
                card_zero.deleteLater()
                row.deleteLater()

                # Library History renders progress bar on watched items
                page._render_library_section("history", trigger_cookie_sync=False)
                hist_rows = [
                    page.lib_lay.itemAt(i).widget()
                    for i in range(page.lib_lay.count())
                    if isinstance(page.lib_lay.itemAt(i).widget(), _CompactRelatedRow)
                ]
                self.assertTrue(any(r.item.video_id == "M7lc1UVf-VE" and r._progress_bar is not None for r in hist_rows))

                # 1. Normal music track (<15 min) ALWAYS starts at 0:00 with ZERO resume bar (even with saved progress!)
                song_stream = ResolvedStream(
                    video_id="dQw4w9WgXcQ",
                    title="Music Track MV",
                    channel_name="Music Studio",
                    duration_sec=300,
                    audio_url="https://example.com/a.m4a",
                    video_streams={"1080p": "https://example.com/v.mp4"},
                )
                with patch.object(page, "_run_async"), \
                     patch.object(page.player, "load_and_play") as mock_lp:
                    page._start_watching_item(song_item)
                    page._on_stream_resolved(song_stream)
                    self.assertEqual(mock_lp.call_args.kwargs.get("start_ms"), 0)
                    self.assertTrue(page.resume_bar.isHidden())

                # 2. Long video (>=15 min) manually opened STILL starts at 0:00, and shows opt-in Resume button
                podcast_stream = ResolvedStream(
                    video_id="M7lc1UVf-VE",
                    title="Long Podcast",
                    channel_name="Tech Studio",
                    duration_sec=1800,
                    audio_url="https://example.com/a.m4a",
                    video_streams={"1080p": "https://example.com/v.mp4"},
                )
                with patch.object(page, "_run_async"), \
                     patch.object(page.player, "load_and_play") as mock_lp:
                    page._start_watching_item(podcast_item, allow_resume_prompt=True)
                    page._on_stream_resolved(podcast_stream)
                    self.assertEqual(mock_lp.call_args.kwargs.get("start_ms"), 0)
                    self.assertFalse(page.resume_bar.isHidden())
                    self.assertIn("3:05", page.lbl_resume_text.text())

                    # Switching to English leaves zero Vietnamese in resume bar
                    page.retranslate("en")
                    self.assertEqual(page.btn_resume_restart.text(), "Resume from 3:05")
                    self.assertIn("Last watched at 3:05", page.lbl_resume_text.text())

                # Clicking opt-in "Resume from 3:05" seeks to 185000ms and hides bar
                with patch.object(page.player, "seek") as mock_seek:
                    page._jump_to_saved_resume_position()
                    mock_seek.assert_called_once_with(185000)
                    self.assertTrue(page.resume_bar.isHidden())

                # 3. Switching via Next/Prev (allow_resume_prompt=False) NEVER shows resume bar even on 30-min video!
                with patch.object(page, "_run_async"), \
                     patch.object(page.player, "load_and_play") as mock_lp:
                    page._start_watching_item(podcast_item, allow_resume_prompt=False)
                    page._on_stream_resolved(podcast_stream)
                    self.assertEqual(mock_lp.call_args.kwargs.get("start_ms"), 0)
                    self.assertTrue(page.resume_bar.isHidden())

                # Restart helper still seeks to 0 and clears saved position
                with patch.object(page.player, "seek") as mock_seek:
                    page._restart_current_from_beginning()
                    mock_seek.assert_called_once_with(0)
                    self.assertTrue(page.resume_bar.isHidden())
                    self.assertEqual(profile.get_watch_position("M7lc1UVf-VE"), 0.0)

                # Natural EOF clears saved position cleanly
                profile.record_watch(podcast_item, position_sec=120.0)
                page._current_item = podcast_item
                page._autoplay = False
                page._repeat_mode = False
                page._queue = []
                page._on_track_ended()
                self.assertEqual(profile.get_watch_position("M7lc1UVf-VE"), 0.0)
            finally:
                page.shutdown()
                page.deleteLater()
                from PySide6.QtWidgets import QApplication
                QApplication.processEvents()

    def test_upgrade3_youtube_hotkeys_and_stage_hud_overlay(self):
        """Verify Upgrade 3: K/J/L/M/0-9/C/T/I hotkeys, modifier & text-input guards, and _StageHudOverlay."""
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication
        from ui.pages.yt_widgets import _StageHudOverlay

        with tempfile.TemporaryDirectory(prefix="botube-yt-keys-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _root):
            yt = window.youtube_online_page
            sample = OnlineVideoItem(video_id="dQw4w9WgXcQ", title="Hotkey Demo", duration_sec=200)
            yt._current_item = sample
            yt._show_view(yt.VIEW_WATCH, record_nav=False)
            window.content_stack.setCurrentWidget(yt)

            # Ctrl+C / Ctrl+T must NOT be hijacked
            self.assertFalse(yt.handle_shortcut_key(Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier))
            self.assertFalse(yt.handle_shortcut_key(Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier))

            # K = Play/Pause, J = -10s, L = +10s, M = Mute, 5 = 50%, T = Theater, I = PiP
            with patch.object(yt, "toggle_play_pause") as mock_pp, \
                 patch.object(yt, "seek_relative") as mock_sr, \
                 patch.object(yt, "_toggle_mute") as mock_mute, \
                 patch.object(yt.player, "duration_ms", return_value=200000), \
                 patch.object(yt.player, "seek") as mock_seek, \
                 patch.object(yt, "toggle_mini_player") as mock_pip:
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_K))
                mock_pp.assert_called_once()
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_J))
                mock_sr.assert_called_with(-10000)
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_L))
                mock_sr.assert_called_with(10000)
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_M))
                mock_mute.assert_called_once()
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_5))
                mock_seek.assert_called_once_with(100000)

                was_cinema = yt.btn_cinema.isChecked()
                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_T))
                self.assertEqual(yt.btn_cinema.isChecked(), not was_cinema)

                self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_I))
                mock_pip.assert_called_once()

            # C cycles subtitle modes when CC track exists
            yt.combo_sub_lang.clear()
            yt.combo_sub_lang.addItem("English", OnlineSubtitleTrack(lang_code="en", label="English", url="https://ex"))
            yt.combo_sub_mode.setCurrentIndex(0)  # off
            self.assertTrue(yt.handle_shortcut_key(Qt.Key.Key_C))
            self.assertEqual(yt.combo_sub_mode.currentData(), "youtube_cc")

            # Typing in search_input via MainWindow.keyPressEvent must NEVER fire YouTube hotkeys
            with patch.object(QApplication, "focusWidget", return_value=yt.search_input), \
                 patch.object(yt, "handle_shortcut_key") as mock_hk:
                ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_K, Qt.KeyboardModifier.NoModifier, "k")
                window.keyPressEvent(ev)
                mock_hk.assert_not_called()

            # Stage HUD overlay renders cleanly & supports Ultra-Lite zero-anim + dismiss
            hud = _StageHudOverlay(None)
            try:
                hud.show_feedback("skip-forward", "+10s", QRect(100, 100, 640, 360))
                self.assertTrue(hud.isVisible())
                hud.set_ultra_lite(True)
                hud.show_feedback("volume-2", "80%", QRect(100, 100, 640, 360))
                self.assertTrue(hud.isVisible())
                hud.dismiss()
                self.assertFalse(hud.isVisible())
            finally:
                hud.cleanup()

    def test_upgrade4_continuation_pagination_home_search_and_comments(self):
        """Verify Upgrade 4: InnerTube continuation tokens & UI Load More for Home, Search, and Comments."""
        from core.youtube_online_client import OnlineComment, _extract_continuation_token
        from ui.pages.youtube_online_page import YouTubeOnlinePage

        search_payload = {
            "contents": {
                "twoColumnSearchResultsRenderer": {
                    "primaryContents": {
                        "sectionListRenderer": {
                            "contents": [
                                {
                                    "itemSectionRenderer": {
                                        "contents": [
                                            {
                                                "videoRenderer": {
                                                    "videoId": "dQw4w9WgXcQ",
                                                    "title": {"runs": [{"text": "Page 1 Song"}]},
                                                    "ownerText": {"runs": [{"text": "Artist A"}]},
                                                }
                                            }
                                        ]
                                    }
                                },
                                {
                                    "continuationItemRenderer": {
                                        "continuationEndpoint": {
                                            "continuationCommand": {"token": "NEXT_SEARCH_TOK_123"}
                                        }
                                    }
                                },
                            ]
                        }
                    }
                }
            }
        }
        self.assertEqual(_extract_continuation_token(search_payload), "NEXT_SEARCH_TOK_123")

        # Comments payload with nested reply button token + top-level next page token
        comments_payload = {
            "onResponseReceivedEndpoints": [
                {
                    "appendContinuationItemsAction": {
                        "continuationItems": [
                            {
                                "commentThreadRenderer": {
                                    "comment": {
                                        "commentRenderer": {
                                            "commentId": "c_1",
                                            "authorText": {"simpleText": "@user1"},
                                            "contentText": {"simpleText": "Amazing audio!"},
                                        }
                                    },
                                    "replies": {
                                        "commentRepliesRenderer": {
                                            "contents": [
                                                {
                                                    "continuationItemRenderer": {
                                                        "button": {
                                                            "buttonRenderer": {
                                                                "command": {
                                                                    "continuationCommand": {"token": "REPLY_ONLY_TOK"}
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                            ]
                                        }
                                    },
                                }
                            },
                            {
                                "continuationItemRenderer": {
                                    "continuationEndpoint": {
                                        "continuationCommand": {"token": "TOP_LEVEL_NEXT_COMMENTS_TOK"}
                                    }
                                }
                            },
                        ]
                    }
                }
            ]
        }
        self.assertEqual(
            _extract_continuation_token(comments_payload, skip_button_tokens=True),
            "TOP_LEVEL_NEXT_COMMENTS_TOK",
        )

        with tempfile.TemporaryDirectory(prefix="botube-yt-page-") as td:
            profile = YouTubeOnlineProfileStore(Path(td) / "profile.json")
            client = YouTubeOnlineClient(profile_store=profile)

            with patch.object(client, "_innertube_post", return_value=search_payload):
                items, tok = client.search_page("lofi beats")
                self.assertEqual(len(items), 1)
                self.assertEqual(tok, "NEXT_SEARCH_TOK_123")
                # Backward-compatible search() still returns plain list
                self.assertEqual(len(client.search("lofi beats")), 1)

            with patch.object(client, "_innertube_post", return_value=comments_payload):
                cmts, ctok = client.fetch_comments_page("INIT_TOK")
                self.assertEqual(len(cmts), 1)
                self.assertEqual(ctok, "TOP_LEVEL_NEXT_COMMENTS_TOK")

            page = YouTubeOnlinePage(profile_store=profile, client=client)
            try:
                p1 = [OnlineVideoItem(video_id=f"vidA000000{i}", title=f"Track {i}") for i in range(4)]
                p2 = [
                    OnlineVideoItem(video_id="vidA0000000", title="Dup Track 0"),  # duplicate filtered!
                    OnlineVideoItem(video_id="vidB0000001", title="Page 2 Track 1"),
                    OnlineVideoItem(video_id="vidB0000002", title="Page 2 Track 2"),
                ]
                page._populate_home_grid((p1, "TOK_PAGE_2", "search"))
                self.assertFalse(page.btn_load_more_home.isHidden())
                self.assertEqual(len(page._grid_items), 4)

                # Simulate page 2 continuation loaded
                page._on_more_home_loaded((p2, ""))
                while page._grid_pending_items:
                    page._drain_home_grid_batch()
                self.assertEqual(len(page._grid_items), 6)  # 4 + 2 unique
                self.assertEqual(page.home_grid.count(), 6)
                self.assertTrue(page.btn_load_more_home.isHidden())  # no more token

                # Comments initial + Load More append with dedup
                c1 = [OnlineComment(comment_id="c1", author="Alice", text="Great mix!")]
                c2 = [
                    OnlineComment(comment_id="c1", author="Alice", text="Great mix!"),
                    OnlineComment(comment_id="c2", author="Bob", text="Love the Hi-Fi!"),
                ]
                page._render_comments((c1, "CMT_NEXT"))
                self.assertFalse(page.btn_load_more_comments.isHidden())
                self.assertEqual(page.comments_list_lay.count(), 1)
                page._on_more_comments_loaded((c2, ""))
                self.assertEqual(page.comments_list_lay.count(), 2)
                self.assertTrue(page.btn_load_more_comments.isHidden())

                # Bilingual retranslate on Load More buttons
                page.retranslate("en")
                self.assertEqual(page.btn_load_more_home.text(), "Load more videos")
                self.assertEqual(page.btn_load_more_comments.text(), "Load more comments")
            finally:
                page.shutdown()
                page.deleteLater()
                from PySide6.QtWidgets import QApplication
                QApplication.processEvents()

    def test_upgrade5_ytdlp_sha256_updater_security_and_settings_ui(self):
        """Verify Upgrade 5: strict HTTPS allowlist, SHA-256 + MZ atomic install, bad-hash rejection, and Settings UI i18n."""
        import hashlib
        from core.ytdlp_updater import (
            YtdlpUpdateResult,
            compare_ytdlp_versions,
            install_verified_ytdlp,
            is_allowed_https_url,
            parse_sha256sums,
        )

        # 1. Strict HTTPS allowlist
        self.assertTrue(is_allowed_https_url("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"))
        self.assertTrue(is_allowed_https_url("https://github.com/yt-dlp/yt-dlp/releases/download/2026.04.01/yt-dlp.exe"))
        self.assertTrue(is_allowed_https_url("https://objects.githubusercontent.com/github-production-release-asset/foo"))
        self.assertFalse(is_allowed_https_url("http://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"))
        self.assertFalse(is_allowed_https_url("https://evil.example.com/yt-dlp.exe"))

        # 2. Version comparison & SHA2-256SUMS parser
        self.assertEqual(compare_ytdlp_versions("2026.03.17", "2026.04.02"), -1)
        self.assertEqual(compare_ytdlp_versions("2026.04.02", "2026.04.02"), 0)
        self.assertEqual(compare_ytdlp_versions("2026.05.01", "2026.04.02"), 1)
        fake_payload = b"MZ\x90\x00" + b"\x00" * 2048
        good_sha = hashlib.sha256(fake_payload).hexdigest()
        sums_txt = f"{'a' * 64}  yt-dlp_linux\n{good_sha}  yt-dlp.exe\n"
        self.assertEqual(parse_sha256sums(sums_txt, "yt-dlp.exe"), good_sha)

        # 3. Atomic verified swap + rejection of tampered/non-PE files preserving original binary
        with tempfile.TemporaryDirectory(prefix="botube-ytdlp-upd-") as td:
            root = Path(td)
            target = root / "yt-dlp.exe"
            target.write_bytes(b"MZ_OLD_BINARY_VERSION")
            staged = root / "staged.exe"
            staged.write_bytes(fake_payload)

            # Bad SHA-256 MUST fail and leave original target untouched
            with self.assertRaises(ValueError):
                install_verified_ytdlp(
                    staged,
                    target,
                    expected_sha256="0" * 64,
                    verify_exec=False,
                    strict_min_size=False,
                )
            self.assertEqual(target.read_bytes(), b"MZ_OLD_BINARY_VERSION")

            # Non-PE header MUST fail and leave original target untouched
            bad_pe = root / "not_pe.exe"
            bad_pe_bytes = b"ELF_NOT_WINDOWS_PE"
            bad_pe.write_bytes(bad_pe_bytes)
            with self.assertRaises(ValueError):
                install_verified_ytdlp(
                    bad_pe,
                    target,
                    expected_sha256=hashlib.sha256(bad_pe_bytes).hexdigest(),
                    verify_exec=False,
                    strict_min_size=False,
                )
            self.assertEqual(target.read_bytes(), b"MZ_OLD_BINARY_VERSION")

            # Valid PE + matching SHA-256 replaces target atomically and cleans up backup
            install_verified_ytdlp(
                staged,
                target,
                expected_sha256=good_sha,
                verify_exec=False,
                strict_min_size=False,
            )
            self.assertEqual(target.read_bytes(), fake_payload)

        # 4. Settings Studio UI button, status banner, and 100% EN i18n (zero leftover Vietnamese)
        with tempfile.TemporaryDirectory(prefix="botube-ytdlp-ui-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _root):
            studio = getattr(window.audio_effects, "settings_studio", None)
            self.assertIsNotNone(studio)
            self.assertTrue(hasattr(studio, "btn_update_ytdlp"))
            self.assertTrue(hasattr(studio, "lbl_ytdlp_status"))

            studio._on_ytdlp_update_done(
                YtdlpUpdateResult(
                    status="updated",
                    old_version="2026.03.17",
                    new_version="2026.04.02",
                    vi_message="Đã cập nhật yt-dlp thành công (2026.03.17 → 2026.04.02).",
                    en_message="Updated yt-dlp successfully (2026.03.17 → 2026.04.02).",
                )
            )
            self.assertFalse(studio.lbl_ytdlp_status.isHidden())
            studio.retranslate_ui("en")
            self.assertEqual(studio.btn_update_ytdlp.text(), "Update yt-dlp (1-Click)")
            self.assertIn("Updated yt-dlp successfully", studio.lbl_ytdlp_status.text())
            self.assertEqual(_collect_leftover_vietnamese(studio.update_card), [])

    def test_windows_volume_mixer_memory_per_device_and_identity_contracts(self):
        """Verify per-device Windows Volume Mixer persistence, never-fight-user rule, and Windows AppID order."""
        from core.win_mixer_memory import WindowsMixerMemory

        class _FakeMixerBackend:
            def __init__(self):
                self.sessions: dict[str, tuple[float, bool]] = {}
                self.writes: list[tuple[str, float, bool]] = []

            def read_process_sessions(self, pid: int):
                return dict(self.sessions)

            def write_process_session(self, device_id: str, volume: float, muted: bool, pid: int) -> bool:
                self.sessions[device_id] = (volume, muted)
                self.writes.append((device_id, volume, muted))
                return True

        with tempfile.TemporaryDirectory(prefix="botube-win-mixer-") as td:
            store_path = Path(td) / "win-mixer-volume.json"
            backend = _FakeMixerBackend()
            backend.sessions = {"{dev-speakers}": (0.35, False)}

            # Run 1: user lowered BoTube on speakers to 35% -> saved atomically on close/pause
            m1 = WindowsMixerMemory(store_path, backend=backend, pid=1234, enabled=True)
            self.assertTrue(m1.snapshot_and_save())
            self.assertTrue(store_path.is_file())

            # Run 2: Windows reset speakers back to 100%, headphones plugged in at 100%
            backend.sessions = {"{dev-speakers}": (1.0, False), "{dev-headphones}": (1.0, False)}
            backend.writes.clear()
            m2 = WindowsMixerMemory(store_path, backend=backend, pid=5678, enabled=True)
            self.assertTrue(m2.has_pending_restore())
            restored = m2.restore_if_reset()
            self.assertEqual(restored, 1)
            self.assertAlmostEqual(backend.sessions["{dev-speakers}"][0], 0.35, places=3)
            # Headphones was never lowered -> must stay 100% untouched!
            self.assertAlmostEqual(backend.sessions["{dev-headphones}"][0], 1.0, places=3)

            # User manually drags speakers back up to 100% during session -> restore_if_reset NEVER fights back!
            backend.sessions["{dev-speakers}"] = (1.0, False)
            backend.writes.clear()
            self.assertEqual(m2.restore_if_reset(), 0)
            self.assertEqual(backend.writes, [])
            self.assertTrue(m2.snapshot_and_save())

            # Run 3: if Windows already preserved a custom level (e.g. 62%), never overwrite it!
            backend.sessions = {"{dev-speakers}": (0.62, False)}
            backend.writes.clear()
            m3_seed = WindowsMixerMemory(store_path, backend=backend, pid=9001, enabled=True)
            m3_seed._saved_devices = {"{dev-speakers}": {"volume": 0.25, "muted": False}}
            self.assertEqual(m3_seed.restore_if_reset(), 0)
            self.assertAlmostEqual(backend.sessions["{dev-speakers}"][0], 0.62, places=3)

        # Verify Windows AppID / PE version / Inno Setup shortcut identity contracts
        repo_root = Path(__file__).resolve().parents[1]
        run_app_src = (repo_root / "app" / "run_app.py").read_text(encoding="utf-8")
        self.assertLess(
            run_app_src.index("SetCurrentProcessExplicitAppUserModelID"),
            run_app_src.index("QApplication(sys.argv)"),
        )
        iss_src = (repo_root / "packaging" / "BoTube_Setup.iss").read_text(encoding="utf-8")
        self.assertIn('AppUserModelID: "BoTube.MediaPlayer.1"', iss_src)
        self.assertTrue((repo_root / "packaging" / "file_version_info.txt").is_file())

    def test_youtube_subtitle_overlay_ownership_live_mode_sync_and_demux_recovery_debounce(self):
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtWidgets import QApplication
        from subtitle.mode import SubtitleMode
        from translate.lyric_translation import lyric_translation_system_prompt

        # 1. Translation prompt explicitly keeps column 2 in English even on mixed-language songs
        prompt = lyric_translation_system_prompt("BTS - I NEED U", has_reference=True)
        self.assertIn("English translation luôn phải viết bằng tiếng Anh", prompt)
        self.assertLess(len(prompt), 1300)

        # 2. Live YouTube floating subtitle ownership, popup immunity, mode sync & -10054 recovery debounce
        with tempfile.TemporaryDirectory(prefix="botube-yt-sub-sync-") as yt_store_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_store_td)), \
             patch("ui.main_window.storage_dir", return_value=Path(yt_store_td)), \
             isolated_window() as (window, _tmp):
            window.resize(1280, 800)
            window.show()
            window.handle_sidebar_click(window.sidebar.item(6))
            pump(60)
            yt = window.youtube_online_page
            yt._show_view(yt.VIEW_WATCH, record_nav=False)
            pump(40)

            # Floating overlays must be OS-owned by MainWindow so clicks NEVER bury subtitles
            self.assertIs(yt.yt_sub_layer.parentWidget(), window)
            self.assertIs(yt.lbl_sub_overlay.parentWidget(), window)
            self.assertIs(yt.stage_spinner.parentWidget(), window)
            self.assertIs(yt.stage_hud.parentWidget(), window)

            # Load sample Korean/English/Vietnamese AI cues and position inside cue #0
            yt._ai_cues = [
                OnlineSubtitleCue(
                    start_ms=1000,
                    end_ms=5000,
                    text="떨어진 날",
                    orig="떨어진 날",
                    en="The day I fell",
                    vi="Ngày tôi rơi xuống",
                )
            ]
            yt._ai_cues_vid = "jjskoRh8GTE"
            idx_ai = yt.combo_sub_mode.findData("ai_botube")
            yt.combo_sub_mode.blockSignals(True)
            yt.combo_sub_mode.setCurrentIndex(idx_ai)
            yt.combo_sub_mode.blockSignals(False)
            yt.player._last_pos_ms = 2500
            with patch.object(yt.player, "position_ms", return_value=2500):
                yt._apply_ai_cues_for_mode("ai_botube")
                pump(30)
                self.assertTrue(yt._can_show_floating_subtitle())

                # Opening Subtitle Settings or a child QComboBox popup must NEVER hide YouTube subtitles!
                window.toggle_subsettings_panel()
                pump(30)
                with patch.object(window, "isActiveWindow", return_value=False), \
                     patch.object(QApplication, "activeWindow", return_value=window.subsettings_panel.combo_mode), \
                     patch.object(QApplication, "activePopupWidget", return_value=window.subsettings_panel):
                    self.assertTrue(yt._can_show_floating_subtitle())

                # Live SubtitleMode changes must sync IMMEDIATELY onto yt_sub_layer text
                window._update_mode(SubtitleMode.VI)
                self.assertEqual(yt.yt_sub_layer.mode, SubtitleMode.VI)
                self.assertEqual(yt.yt_sub_layer.text().strip(), "Ngày tôi rơi xuống")
                self.assertFalse(yt.yt_sub_layer.isHidden())

                window._update_mode(SubtitleMode.JP_VI)
                self.assertEqual(yt.yt_sub_layer.mode, SubtitleMode.JP_VI)
                self.assertIn("떨어진 날", yt.yt_sub_layer.text())
                self.assertIn("Ngày tôi rơi xuống", yt.yt_sub_layer.text())

                window._update_mode(SubtitleMode.EN_VI)
                self.assertEqual(yt.yt_sub_layer.mode, SubtitleMode.EN_VI)
                self.assertIn("The day I fell", yt.yt_sub_layer.text())
                self.assertIn("Ngày tôi rơi xuống", yt.yt_sub_layer.text())

                window._update_mode(SubtitleMode.OFF)
                self.assertEqual(yt.yt_sub_layer.mode, SubtitleMode.OFF)
                self.assertTrue(yt.yt_sub_layer.isHidden())
                window.subsettings_panel.hide()

            # 3. Repeated -10054 ResourceError floods from dead Qt demuxer must trigger recovery EXACTLY ONCE
            fake_stream = ResolvedStream(video_id="jjskoRh8GTE", title="I NEED U")
            yt.player._stream = fake_stream
            yt.player._using_direct_dual = True
            yt.player._using_hifi = False
            yt.player._audio_only = False
            yt.player._error_recovery_stream = None
            recovered_vids: list[str] = []
            yt.player.stream_recovery_needed.connect(recovered_vids.append)
            try:
                for _ in range(15):
                    yt.player._on_qt_error(QMediaPlayer.Error.ResourceError, "Demuxing failed")
                    yt.player._on_direct_audio_error(QMediaPlayer.Error.ResourceError, "Demuxing failed")
            finally:
                yt.player.stream_recovery_needed.disconnect(recovered_vids.append)
            self.assertEqual(recovered_vids, ["jjskoRh8GTE"])

    def test_hifi_natural_eof_auto_next_zero_wait_cache_and_fast_403_recovery(self):
        """Verify YouTube Hi-Fi natural EOF triggers auto-next, avoids A<->B loops, uses 0ms stream cache, and fails fast on 403."""
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtWidgets import QApplication
        from core.youtube_online_player import (
            OnlineAudioStreamEngine,
            OnlineVideoSurface,
            YouTubeOnlinePlaybackController,
        )
        from ui.pages.youtube_online_page import YouTubeOnlinePage

        _app = QApplication.instance() or QApplication([])

        # 1. OnlineAudioStreamEngine.has_reached_eof() works after base _writer_loop sets _playing=False + _natural_eof_op_id
        eng = OnlineAudioStreamEngine()
        self.addCleanup(eng.shutdown)
        eng._op_id = 3
        eng._playing = False
        eng._paused = False
        eng._natural_eof_op_id = 2  # stale op_id must be ignored
        self.assertFalse(eng.has_reached_eof())
        eng._natural_eof_op_id = 3  # current op_id natural EOF -> True!
        self.assertTrue(eng.has_reached_eof())
        eng._paused = True
        self.assertFalse(eng.has_reached_eof())
        eng._paused = False
        eng.stop()
        self.assertFalse(eng.has_reached_eof())

        # 1b. FFmpeg reconnect flags recover 5xx/network glitches while letting 403 fail fast
        with patch("core.youtube_online_player.find_tool", return_value="ffmpeg.exe"), \
             patch("subprocess.Popen") as mock_popen:
            eng._spawn_ffmpeg("https://cdn/audio.webm", 0, 0, "anull", out_sr=48000)
            cmd = mock_popen.call_args[0][0]
            self.assertIn("-reconnect_on_network_error", cmd)
            self.assertIn("-reconnect_on_http_error", cmd)
            self.assertIn("500,502,503,504", cmd)
            self.assertNotIn("-avioflags", cmd)

        # 2. Controller _on_hifi_natural_eof emits track_ended once at real EOF & recovers mid-stream premature EOF
        surf = OnlineVideoSurface()
        self.addCleanup(surf.deleteLater)
        ctrl = YouTubeOnlinePlaybackController(surf)
        self.addCleanup(ctrl.shutdown)
        stream = ResolvedStream(
            video_id="dQw4w9WgXcQ",
            title="Demo",
            duration_sec=213.0,
            audio_url="https://cdn/audio.webm",
            video_streams={"1080p": {"url": "https://cdn/v1080.mp4", "height": 1080}},
        )
        ctrl._stream = stream
        ctrl._duration_ms = 213000
        ctrl._using_hifi = True
        ctrl._is_playing = True
        ctrl._is_paused = False
        ctrl._eof_emitted = False
        ctrl._hifi_engine._op_id = 4
        ctrl._hifi_engine._natural_eof_op_id = 4

        ended: list[bool] = []
        ctrl.track_ended.connect(lambda: ended.append(True))

        # Stale op_id ignored
        ctrl._last_pos_ms = 213000
        with patch.object(ctrl, "position_ms", return_value=213000):
            ctrl._on_hifi_natural_eof(3)
            self.assertEqual(ended, [])

        # Premature EOF mid-song recovers in-place instead of ending track
        ctrl._last_pos_ms = 90000
        with patch.object(ctrl, "position_ms", return_value=90000), \
             patch.object(ctrl, "_recover_premature_eof") as mock_rec:
            ctrl._on_hifi_natural_eof(4)
            mock_rec.assert_called_once()
            self.assertEqual(ended, [])

        # Real EOF emits track_ended exactly once
        ctrl._last_pos_ms = 212800
        with patch.object(ctrl, "position_ms", return_value=212800):
            ctrl._on_hifi_natural_eof(4)
            ctrl._on_hifi_natural_eof(4)
            self.assertEqual(len(ended), 1)
            self.assertTrue(ctrl._eof_emitted)

        # 3. Permanent HTTP 403 (rc=3436169992) escalates immediately on 1st tick without 4s retry loop
        self.assertTrue(ctrl._is_permanent_http_stream_error("FFmpeg produced 0 audio bytes (rc=3436169992)"))
        self.assertFalse(ctrl._is_permanent_http_stream_error("PortAudioError: AUDCLNT_E_DEVICE_INVALIDATED"))
        ctrl._is_playing = True
        ctrl._is_paused = False
        ctrl._eof_emitted = False
        ctrl._error_recovery_stream = None
        ctrl._hifi_engine._stream_error = "FFmpeg produced 0 audio bytes (rc=3436169992)"
        with patch.object(ctrl, "_trigger_stream_recovery_once") as mock_trig:
            ctrl._on_clock_tick()
            mock_trig.assert_called_once()

        # 4. Page zero-wait cached stream hit + non-looping related autoplay + chunked related render
        import time
        with tempfile.TemporaryDirectory(prefix="botube-yt-autonext-") as yt_td, \
             patch("core.youtube_online_client.storage_dir", return_value=Path(yt_td)):
            page = YouTubeOnlinePage()
            try:
                it_a = OnlineVideoItem(video_id="aaaaaaaaaaa", title="Song A")
                it_b = OnlineVideoItem(video_id="bbbbbbbbbbb", title="Song B")
                it_c = OnlineVideoItem(video_id="ccccccccccc", title="Song C")
                cached_b = ResolvedStream(
                    video_id=it_b.video_id,
                    title=it_b.title,
                    duration_sec=180.0,
                    audio_url="https://cdn/b.webm",
                    video_streams={"1080p": {"url": "https://cdn/b.mp4", "height": 1080}},
                    resolved_at_mono=time.monotonic(),
                )
                page.client._stream_cache[it_b.video_id] = cached_b
                self.assertIs(page.client.get_cached_stream(it_b.video_id), cached_b)
                page.client.invalidate_cached_stream(it_b.video_id)
                self.assertIsNone(page.client.get_cached_stream(it_b.video_id))
                page.client._stream_cache[it_b.video_id] = cached_b

                # Zero-wait cache hit in _start_watching_item must NOT spawn a 'stream' worker thread
                async_slots: list[str] = []
                with patch.object(page, "_run_async", side_effect=lambda slot, *a, **kw: async_slots.append(slot)), \
                     patch.object(page, "_on_stream_resolved") as mock_res:
                    page._start_watching_item(it_b)
                    mock_res.assert_called_once_with(cached_b)
                    self.assertNotIn("stream", async_slots)
                    self.assertIn("watch_meta", async_slots)

                # Auto-next skips recently played Song A & current Song B to avoid A<->B loop and picks Song C
                page._current_item = it_b
                page._queue = [it_a, it_b]
                page._queue_index = 1
                page._current_watch = OnlineWatchInfo(video_id=it_b.video_id, related=[it_a, it_b, it_c])
                self.assertEqual(page._pick_next_related_item().video_id, it_c.video_id)

                # Manual Next (force_related=True) advances even when autoplay=False and repeat=True
                page._autoplay = False
                page._repeat_mode = True
                with patch.object(page, "_start_watching_item") as mock_watch:
                    page.play_next(force_related=True)
                    mock_watch.assert_called_once()
                    self.assertEqual(mock_watch.call_args[0][0].video_id, it_c.video_id)

                # Chunked related list renders first 6 immediately and finishes remaining rows cleanly
                many_rel = [OnlineVideoItem(video_id=f"vid_{i:07d}", title=f"Rel {i}") for i in range(14)]
                page._render_related_list(many_rel)
                self.assertEqual(len(page._related_pending_items), 8)
                while page._related_pending_items:
                    page._drain_related_batch()
                self.assertEqual(len(page._related_pending_items), 0)
            finally:
                page.shutdown()
                page.deleteLater()
                QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
