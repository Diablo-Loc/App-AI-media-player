"""Isolated YouTube Online data engine (InnerTube + yt-dlp read-only) & local profile store.

Strictly additive module: never mutates offline MediaLibrary, user_collections, or setting.json.
All network reads are strictly read-only with gentle pacing; user subscriptions, likes,
saved online playlists, watch history, and search history live safely in a dedicated
local JSON file (`storage/youtube-online-profile.json`).
"""
from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass, field
import html
import json
import logging
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time
from typing import Any, Iterator
import urllib.parse

from control.worker_lifecycle import OwnedProcesses
from download_core.studio_download_engine import (
    normalize_cookies_browser,
    resolve_ytdlp_executable,
)
from paths import storage_dir

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
_INNERTUBE_CLIENT_VERSION = "2.20250501.00.00"
_INNERTUBE_BASE = "https://www.youtube.com/youtubei/v1"
_SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
_MUSIC_HUB_CHANNEL_ID = "UC-9-kyTW8ZkZNDHQJ6FgpwQ"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Canonical YouTube search filter protobuf params (safe public web filters)
SEARCH_FILTER_PARAMS: dict[str, str] = {
    "all": "",
    "videos": "EgIQAQ%3D%3D",
    "playlists": "EgIQAw%3D%3D",
    "channels": "EgIQAg%3D%3D",
    "live": "EgJAAQ%3D%3D",
    "music": "EgIQAQ%3D%3D",
}

TOPIC_CHIPS: tuple[tuple[str, str, str, str], ...] = (
    ("all", "Tất cả", "All", ""),
    ("music", "Âm nhạc", "Music", ""),
    ("mixes", "Mix đề xuất", "Mixes", "music mix playlist official audio"),
    ("vpop", "Nhạc Việt", "V-Pop", "nhạc việt mới hay nhất official mv"),
    ("lofi", "Lo-Fi & Chill", "Lo-Fi & Chill", "lofi hip hop chill beats"),
    ("acoustic", "Acoustic", "Acoustic", "acoustic ballad cover live session"),
    ("gaming", "Gaming", "Gaming", "gaming soundtrack official trailer"),
    ("podcast", "Podcast", "Podcast", "podcast tiếng việt nổi bật"),
    ("live", "Trực tiếp", "Live", "live music radio 24/7"),
)

_RE_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_RE_TIMESTAMP = re.compile(r"(?:^|[\s(\[-])(\d{1,2}:\d{2}(?::\d{2})?)\b")
_RE_VTT_CUE_TIME = re.compile(
    r"(?P<sh>\d{1,2}:)?(?P<sm>\d{2}):(?P<ss>\d{2})[.,](?P<sms>\d{3})\s*-->\s*"
    r"(?P<eh>\d{1,2}:)?(?P<em>\d{2}):(?P<es>\d{2})[.,](?P<ems>\d{3})"
)
_RE_HTML_TAG = re.compile(r"<[^>]+>")


@dataclass
class OnlineVideoItem:
    video_id: str
    title: str
    channel_name: str = ""
    channel_id: str = ""
    channel_avatar: str = ""
    thumbnail_url: str = ""
    duration_text: str = ""
    duration_sec: int = 0
    views_text: str = ""
    published_text: str = ""
    is_live: bool = False
    item_type: str = "video"  # 'video' | 'playlist' | 'channel'
    playlist_id: str = ""
    video_count_text: str = ""
    description_snippet: str = ""

    @property
    def watch_url(self) -> str:
        if self.item_type == "playlist" and self.playlist_id:
            return f"https://www.youtube.com/playlist?list={self.playlist_id}"
        if self.item_type == "channel" and self.channel_id:
            return f"https://www.youtube.com/channel/{self.channel_id}"
        if self.video_id:
            base = f"https://www.youtube.com/watch?v={self.video_id}"
            if self.playlist_id:
                return f"{base}&list={self.playlist_id}"
            return base
        return ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OnlineVideoItem":
        if not isinstance(data, dict):
            return cls(video_id="", title="")
        return cls(
            video_id=str(data.get("video_id") or ""),
            title=str(data.get("title") or ""),
            channel_name=str(data.get("channel_name") or ""),
            channel_id=str(data.get("channel_id") or ""),
            channel_avatar=str(data.get("channel_avatar") or ""),
            thumbnail_url=str(data.get("thumbnail_url") or ""),
            duration_text=str(data.get("duration_text") or ""),
            duration_sec=int(data.get("duration_sec") or 0),
            views_text=str(data.get("views_text") or ""),
            published_text=str(data.get("published_text") or ""),
            is_live=bool(data.get("is_live", False)),
            item_type=str(data.get("item_type") or "video"),
            playlist_id=str(data.get("playlist_id") or ""),
            video_count_text=str(data.get("video_count_text") or ""),
            description_snippet=str(data.get("description_snippet") or ""),
        )


@dataclass
class OnlineChapter:
    title: str
    start_sec: float
    end_sec: float = 0.0


@dataclass
class OnlineComment:
    comment_id: str
    author: str
    author_channel_id: str = ""
    avatar_url: str = ""
    text: str = ""
    published_text: str = ""
    likes_text: str = ""
    replies_text: str = ""
    is_creator: bool = False


@dataclass
class OnlineSubtitleTrack:
    lang_code: str
    label: str
    url: str
    ext: str = "vtt"
    is_auto: bool = False


@dataclass
class OnlineSubtitleCue:
    start_ms: int
    end_ms: int
    text: str
    orig: str = ""
    en: str = ""
    vi: str = ""
    phonetic: str = ""


def online_ai_sub_cache_dir() -> Path:
    """Isolated directory for YouTube Online AI-generated bilingual subtitles (never touches offline storage)."""
    d = Path(storage_dir()) / "youtube_online_subs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def online_ai_sub_cache_path(video_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(video_id or "").strip())
    return online_ai_sub_cache_dir() / f"{safe_id}.json"


def has_cached_ai_subtitles(video_id: str) -> bool:
    vid = str(video_id or "").strip()
    return bool(_RE_VIDEO_ID.match(vid) and online_ai_sub_cache_path(vid).is_file())


def load_cached_ai_subtitles(video_id: str) -> list[OnlineSubtitleCue]:
    """Load previously generated bilingual AI subtitles for a YouTube video from local disk cache."""
    vid = str(video_id or "").strip()
    if not _RE_VIDEO_ID.match(vid):
        return []
    path = online_ai_sub_cache_path(vid)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("cues") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        cues: list[OnlineSubtitleCue] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            start_ms = max(0, int(e.get("start_ms") or 0))
            end_ms = max(start_ms + 150, int(e.get("end_ms") or (start_ms + 2000)))
            orig = str(e.get("orig") or e.get("text") or "").strip()
            en = str(e.get("en") or "").strip()
            vi = str(e.get("vi") or "").strip()
            phon = str(e.get("phonetic") or "").strip()
            if orig or en or vi:
                cues.append(OnlineSubtitleCue(
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=orig or vi or en,
                    orig=orig,
                    en=en,
                    vi=vi,
                    phonetic=phon,
                ))
        cues.sort(key=lambda c: c.start_ms)
        # Guard against legacy broken cache files where every Subtitle had start_ms=0/end_ms=200
        if len(cues) > 1 and all(c.start_ms == 0 and c.end_ms <= 250 for c in cues):
            return []
        return cues
    except Exception as err:
        logger.warning("Failed to load cached YouTube AI subs for %s: %s", vid, err)
        return []


def serialize_ai_segments_to_cues(segments: list[Any]) -> list[OnlineSubtitleCue]:
    """Convert BoTube AIWorker output (`Subtitle` dataclass with float seconds OR dict) into `OnlineSubtitleCue` list."""
    cues: list[OnlineSubtitleCue] = []
    for seg in segments or []:
        if isinstance(seg, dict):
            raw_s_ms = seg.get("start_ms")
            raw_e_ms = seg.get("end_ms")
            s_ms = int(raw_s_ms) if raw_s_ms is not None else int(round(float(seg.get("start") or 0.0) * 1000))
            e_ms = int(raw_e_ms) if raw_e_ms is not None else int(round(float(seg.get("end") or 0.0) * 1000))
            orig = str(seg.get("orig") or seg.get("text") or seg.get("jp") or "").strip()
            en = str(seg.get("en") or "").strip()
            vi = str(seg.get("vi") or "").strip()
            phon = str(seg.get("phonetic") or seg.get("romaji") or "").strip()
        else:
            raw_s_ms = getattr(seg, "start_ms", None)
            raw_e_ms = getattr(seg, "end_ms", None)
            if raw_s_ms is not None:
                s_ms = int(raw_s_ms)
            else:
                s_ms = int(round(float(getattr(seg, "start", 0.0) or 0.0) * 1000))
            if raw_e_ms is not None:
                e_ms = int(raw_e_ms)
            else:
                e_ms = int(round(float(getattr(seg, "end", 0.0) or 0.0) * 1000))
            top = getattr(seg, "top", None)
            mid = getattr(seg, "middle", None)
            bot = getattr(seg, "bottom", None)
            orig = str(getattr(top, "text", None) or getattr(seg, "text", "") or "").strip()
            en = str(getattr(seg, "en", "") or getattr(mid, "text", None) or (mid if isinstance(mid, str) else "") or "").strip()
            vi = str(getattr(seg, "vi", "") or getattr(bot, "text", None) or (bot if isinstance(bot, str) else "") or "").strip()
            phon = str(getattr(seg, "phonetic", "") or getattr(seg, "romaji", "") or "").strip()
        if orig or en or vi:
            s_clean = max(0, s_ms)
            e_clean = max(s_clean + 200, e_ms)
            cues.append(OnlineSubtitleCue(
                start_ms=s_clean,
                end_ms=e_clean,
                text=orig or vi or en,
                orig=orig,
                en=en,
                vi=vi,
                phonetic=phon,
            ))
    cues.sort(key=lambda c: c.start_ms)
    return cues


def save_cached_ai_subtitles(video_id: str, cues: list[OnlineSubtitleCue], *, title: str = "") -> Path:
    """Atomically save AI-generated bilingual cues to isolated `storage/youtube_online_subs/<vid>.json`."""
    path = online_ai_sub_cache_path(video_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "video_id": str(video_id),
        "title": str(title or ""),
        "saved_at": int(time.time()),
        "cues": [
            {
                "start_ms": c.start_ms,
                "end_ms": c.end_ms,
                "orig": c.orig or c.text,
                "en": c.en,
                "vi": c.vi,
                "phonetic": c.phonetic,
            }
            for c in cues
        ],
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


@dataclass
class OnlineWatchInfo:
    video_id: str
    title: str = ""
    channel_name: str = ""
    channel_id: str = ""
    channel_avatar: str = ""
    subscriber_text: str = ""
    views_text: str = ""
    published_text: str = ""
    likes_text: str = ""
    description: str = ""
    chapters: list[OnlineChapter] = field(default_factory=list)
    related: list[OnlineVideoItem] = field(default_factory=list)
    mix_items: list[OnlineVideoItem] = field(default_factory=list)
    comment_token: str = ""
    is_live: bool = False


@dataclass
class OnlineChannelInfo:
    channel_id: str
    name: str
    handle: str = ""
    avatar_url: str = ""
    subscriber_text: str = ""
    description: str = ""
    items: list[OnlineVideoItem] = field(default_factory=list)


@dataclass
class ResolvedStream:
    video_id: str
    title: str
    channel_name: str = ""
    channel_id: str = ""
    duration_sec: float = 0.0
    thumbnail_url: str = ""
    audio_url: str = ""
    audio_m4a_url: str = ""
    audio_codec: str = ""
    audio_abr: float = 0.0
    audio_sr: int = 48000
    video_streams: dict[str, dict[str, Any]] = field(default_factory=dict)
    progressive_url: str = ""
    http_headers: dict[str, str] = field(default_factory=dict)
    chapters: list[OnlineChapter] = field(default_factory=list)
    subtitles: list[OnlineSubtitleTrack] = field(default_factory=list)
    resolved_at_mono: float = 0.0
    is_live: bool = False


# =====================================================================
# URL / DURATION / TEXT PARSING HELPERS
# =====================================================================

def parse_duration_text(text: str) -> int:
    """Convert '3:45' or '1:02:18' into integer seconds."""
    raw = str(text or "").strip()
    if not raw or ":" not in raw:
        return 0
    parts = raw.split(":")
    try:
        nums = [int(p.strip()) for p in parts]
    except ValueError:
        return 0
    if len(nums) == 2:
        return max(0, nums[0] * 60 + nums[1])
    if len(nums) == 3:
        return max(0, nums[0] * 3600 + nums[1] * 60 + nums[2])
    return 0


def format_seconds_mmss(sec: float | int) -> str:
    total = max(0, int(round(float(sec or 0))))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def parse_youtube_input(raw: str) -> dict[str, str] | None:
    """Detect whether text is a direct YouTube video, playlist, or channel URL/ID."""
    text = str(raw or "").strip()
    if not text:
        return None
    if _RE_VIDEO_ID.match(text):
        return {"kind": "video", "video_id": text}

    if not re.match(r"^https?://", text, re.IGNORECASE):
        if any(dom in text.lower() for dom in ("youtube.com/", "youtu.be/", "music.youtube.com/")):
            text = "https://" + text
        else:
            return None

    try:
        parsed = urllib.parse.urlparse(text)
    except Exception:
        return None
    host = (parsed.hostname or "").lower()
    if not (
        host == "youtu.be"
        or host.endswith(".youtube.com")
        or host == "youtube.com"
        or host.endswith(".youtube-nocookie.com")
    ):
        return None

    qs = urllib.parse.parse_qs(parsed.query)
    path = parsed.path.strip("/")
    list_id = (qs.get("list") or [""])[0].strip()

    if host == "youtu.be":
        vid = path.split("/")[0] if path else ""
        if _RE_VIDEO_ID.match(vid):
            return {"kind": "video", "video_id": vid, "playlist_id": list_id}
        return None

    if path == "watch":
        vid = (qs.get("v") or [""])[0].strip()
        if _RE_VIDEO_ID.match(vid):
            return {"kind": "video", "video_id": vid, "playlist_id": list_id}
        if list_id:
            return {"kind": "playlist", "playlist_id": list_id, "url": text}
    if path.startswith(("shorts/", "embed/", "live/")):
        parts = path.split("/")
        if len(parts) >= 2 and _RE_VIDEO_ID.match(parts[1]):
            return {"kind": "video", "video_id": parts[1], "playlist_id": list_id}
    if path == "playlist" and list_id:
        return {"kind": "playlist", "playlist_id": list_id, "url": text}
    if path in ("feed/playlists", "feed/library"):
        return {"kind": "playlist", "playlist_id": "", "url": text}
    if list_id and not path:
        return {"kind": "playlist", "playlist_id": list_id, "url": text}
    if path.startswith("channel/"):
        cid = path.split("/")[1]
        if cid:
            return {"kind": "channel", "channel_id": cid, "url": text}
    if path.startswith("@") or path.startswith(("c/", "user/")):
        return {"kind": "channel", "channel_id": "", "url": text}
    return None


def parse_chapters_from_description(description: str, duration_sec: float = 0.0) -> list[OnlineChapter]:
    """Extract chapter markers from timestamped YouTube descriptions."""
    if not description:
        return []
    found: list[tuple[float, str]] = []
    for line in str(description).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _RE_TIMESTAMP.search(stripped)
        if not m:
            continue
        ts_str = m.group(1)
        sec = float(parse_duration_text(ts_str))
        # Clean surrounding timestamp & dash separators
        title = (stripped[: m.start(1)] + stripped[m.end(1) :]).strip(" \t-–—:|•[]()")
        if title:
            found.append((sec, title))
    if len(found) < 2:
        return []
    # Deduplicate and ensure monotonic ascending order
    found.sort(key=lambda x: x[0])
    chapters: list[OnlineChapter] = []
    seen_sec: set[int] = set()
    for sec, title in found:
        key = int(sec)
        if key in seen_sec:
            continue
        seen_sec.add(key)
        chapters.append(OnlineChapter(title=title[:120], start_sec=sec))
    for idx, ch in enumerate(chapters):
        if idx + 1 < len(chapters):
            ch.end_sec = chapters[idx + 1].start_sec
        elif duration_sec > ch.start_sec:
            ch.end_sec = float(duration_sec)
    return chapters


def parse_json3_subtitles(raw_text: str) -> list[OnlineSubtitleCue]:
    """Parse YouTube json3 timed-text payload into clean sorted cues."""
    try:
        payload = json.loads(raw_text)
    except (ValueError, TypeError):
        return []
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        return []
    cues: list[OnlineSubtitleCue] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        segs = ev.get("segs")
        if not isinstance(segs, list):
            continue
        text = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict))
        text = html.unescape(text).replace("\r", "")
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if not text:
            continue
        start_ms = max(0, int(ev.get("tStartMs") or 0))
        dur_ms = int(ev.get("dDurationMs") or 2500)
        end_ms = max(start_ms + 300, start_ms + max(300, dur_ms))
        cues.append(OnlineSubtitleCue(start_ms=start_ms, end_ms=end_ms, text=text))
    cues.sort(key=lambda c: c.start_ms)
    # Trim overlapping rolling auto-caption end times cleanly
    for i in range(len(cues) - 1):
        if cues[i].end_ms > cues[i + 1].start_ms:
            cues[i].end_ms = max(cues[i].start_ms + 200, cues[i + 1].start_ms)
    return cues


def parse_xml_subtitles(raw_text: str) -> list[OnlineSubtitleCue]:
    """Parse YouTube XML timed-text payloads (<timedtext>/srv3 and legacy <transcript>) into sorted cues."""
    text = str(raw_text or "").strip()
    if not text or "<" not in text:
        return []
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    cues: list[OnlineSubtitleCue] = []
    # Format A: <timedtext format="3"><body><p t="1234" d="2500"><s>...</s></p></body></timedtext>
    for p in root.iter("p"):
        t_raw = p.attrib.get("t")
        if t_raw is None:
            continue
        try:
            start_ms = max(0, int(round(float(t_raw))))
            dur_ms = max(250, int(round(float(p.attrib.get("d") or 2500))))
        except (TypeError, ValueError):
            continue
        body = "".join(p.itertext())
        body = html.unescape(body).replace("\r", "")
        body = "\n".join(ln.strip() for ln in body.splitlines() if ln.strip())
        if body:
            cues.append(OnlineSubtitleCue(start_ms=start_ms, end_ms=start_ms + dur_ms, text=body))
    # Format B: <transcript><text start="1.23" dur="2.5">...</text></transcript>
    if not cues:
        for node in root.iter("text"):
            s_raw = node.attrib.get("start")
            if s_raw is None:
                continue
            try:
                start_ms = max(0, int(round(float(s_raw) * 1000.0)))
                dur_ms = max(250, int(round(float(node.attrib.get("dur") or 2.5) * 1000.0)))
            except (TypeError, ValueError):
                continue
            body = "".join(node.itertext())
            body = html.unescape(body).replace("\r", "")
            body = "\n".join(ln.strip() for ln in body.splitlines() if ln.strip())
            if body:
                cues.append(OnlineSubtitleCue(start_ms=start_ms, end_ms=start_ms + dur_ms, text=body))
    cues.sort(key=lambda c: c.start_ms)
    for i in range(len(cues) - 1):
        if cues[i].end_ms > cues[i + 1].start_ms:
            cues[i].end_ms = max(cues[i].start_ms + 200, cues[i + 1].start_ms)
    return cues


def _set_url_query_param(url: str, key: str, value: str | None) -> str:
    """Safely replace or remove a single query parameter without creating duplicate keys."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(str(url or ""))
    pairs = [(k, v) for (k, v) in parse_qsl(parts.query, keep_blank_values=True) if k.lower() != key.lower()]
    if value is not None:
        pairs.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


def parse_vtt_subtitles(raw_text: str) -> list[OnlineSubtitleCue]:
    """Parse WebVTT / SRT subtitle text into clean sorted cues."""
    if not raw_text:
        return []
    lines = str(raw_text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues: list[OnlineSubtitleCue] = []
    i = 0
    n = len(lines)
    while i < n:
        m = _RE_VTT_CUE_TIME.search(lines[i])
        if not m:
            i += 1
            continue
        sh = int(m.group("sh")[:-1]) if m.group("sh") else 0
        sm = int(m.group("sm"))
        ss = int(m.group("ss"))
        sms = int(m.group("sms"))
        eh = int(m.group("eh")[:-1]) if m.group("eh") else 0
        em = int(m.group("em"))
        es = int(m.group("es"))
        ems = int(m.group("ems"))
        start_ms = ((sh * 3600 + sm * 60 + ss) * 1000) + sms
        end_ms = ((eh * 3600 + em * 60 + es) * 1000) + ems
        i += 1
        text_lines: list[str] = []
        while i < n and lines[i].strip():
            cleaned = html.unescape(_RE_HTML_TAG.sub("", lines[i])).strip()
            if cleaned:
                text_lines.append(cleaned)
            i += 1
        text = "\n".join(text_lines).strip()
        if text:
            if cues and cues[-1].text == text and abs(start_ms - cues[-1].end_ms) <= 120:
                cues[-1].end_ms = max(cues[-1].end_ms, end_ms)
            else:
                cues.append(OnlineSubtitleCue(start_ms=start_ms, end_ms=max(start_ms + 250, end_ms), text=text))
    cues.sort(key=lambda c: c.start_ms)
    return cues


# =====================================================================
# INNERTUBE JSON EXTRACTION HELPERS (2024-2026 SCHEMAS)
# =====================================================================

def _extract_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if "simpleText" in node and isinstance(node["simpleText"], str):
            return node["simpleText"]
        if "content" in node and isinstance(node["content"], str):
            return node["content"]
        runs = node.get("runs")
        if isinstance(runs, list):
            return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict))
    return ""


def _best_thumb_url(thumbs: Any, fallback_vid: str = "") -> str:
    sources: list[dict[str, Any]] = []
    if isinstance(thumbs, dict):
        if isinstance(thumbs.get("thumbnails"), list):
            sources = thumbs["thumbnails"]
        elif isinstance(thumbs.get("sources"), list):
            sources = thumbs["sources"]
    elif isinstance(thumbs, list):
        sources = thumbs
    best = ""
    best_w = -1
    for src in sources:
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if not url:
            continue
        if url.startswith("//"):
            url = "https:" + url
        w = int(src.get("width") or 0)
        if w >= best_w:
            best_w = w
            best = url
    if not best and fallback_vid:
        best = f"https://i.ytimg.com/vi/{fallback_vid}/hqdefault.jpg"
    return best


def _walk_nodes(obj: Any, target_keys: set[str], out: list[tuple[str, dict[str, Any]]], limit: int = 80) -> None:
    if len(out) >= limit:
        return
    if isinstance(obj, dict):
        for key in target_keys:
            if key in obj and isinstance(obj[key], dict):
                out.append((key, obj[key]))
                if len(out) >= limit:
                    return
        for val in obj.values():
            if len(out) >= limit:
                return
            _walk_nodes(val, target_keys, out, limit)
    elif isinstance(obj, list):
        for item in obj:
            if len(out) >= limit:
                return
            _walk_nodes(item, target_keys, out, limit)


def _parse_video_renderer(node: dict[str, Any]) -> OnlineVideoItem | None:
    vid = str(node.get("videoId") or "").strip()
    if not _RE_VIDEO_ID.match(vid):
        return None
    title = _extract_text(node.get("title"))
    if not title:
        return None
    owner = node.get("ownerText") or node.get("longBylineText") or node.get("shortBylineText") or {}
    channel_name = _extract_text(owner)
    channel_id = ""
    runs = owner.get("runs") if isinstance(owner, dict) else None
    if isinstance(runs, list):
        for r in runs:
            if isinstance(r, dict):
                bid = (
                    r.get("navigationEndpoint", {})
                    .get("browseEndpoint", {})
                    .get("browseId", "")
                )
                if bid:
                    channel_id = str(bid)
                    break

    avatar = ""
    ch_thumb = node.get("channelThumbnailSupportedRenderers", {}).get(
        "channelThumbnailWithLinkRenderer", {}
    )
    if ch_thumb:
        avatar = _best_thumb_url(ch_thumb.get("thumbnail"))
        if not channel_id:
            channel_id = str(
                ch_thumb.get("navigationEndpoint", {})
                .get("browseEndpoint", {})
                .get("browseId", "")
            )

    dur_text = _extract_text(node.get("lengthText"))
    if not dur_text:
        for ov in node.get("thumbnailOverlays") or []:
            if isinstance(ov, dict) and "thumbnailOverlayTimeStatusRenderer" in ov:
                dur_text = _extract_text(ov["thumbnailOverlayTimeStatusRenderer"].get("text"))
                if dur_text:
                    break
    views_text = _extract_text(node.get("shortViewCountText")) or _extract_text(node.get("viewCountText"))
    pub_text = _extract_text(node.get("publishedTimeText"))
    is_live = False
    for b in node.get("badges") or []:
        lbl = _extract_text(b.get("metadataBadgeRenderer", {}).get("label")) if isinstance(b, dict) else ""
        if lbl.upper() in ("LIVE", "TRỰC TIẾP"):
            is_live = True
    if not dur_text and is_live:
        dur_text = "LIVE"

    snippet = ""
    for sn in node.get("detailedMetadataSnippets") or []:
        if isinstance(sn, dict):
            snippet = _extract_text(sn.get("snippetText"))
            if snippet:
                break

    return OnlineVideoItem(
        video_id=vid,
        title=title.strip(),
        channel_name=channel_name.strip(),
        channel_id=channel_id.strip(),
        channel_avatar=avatar,
        thumbnail_url=_best_thumb_url(node.get("thumbnail"), vid),
        duration_text=dur_text.strip(),
        duration_sec=parse_duration_text(dur_text),
        views_text=views_text.strip(),
        published_text=pub_text.strip(),
        is_live=is_live,
        item_type="video",
        description_snippet=snippet.strip(),
    )


def _parse_lockup_view_model(node: dict[str, Any]) -> OnlineVideoItem | None:
    content_id = str(node.get("contentId") or "").strip()
    content_type = str(node.get("contentType") or "").upper()
    meta = node.get("metadata", {}).get("lockupMetadataViewModel", {})
    title = _extract_text(meta.get("title")).strip()
    if not title:
        return None

    # Thumbnail + duration/count badge
    img_root = node.get("contentImage", {})
    thumb_vm = img_root.get("thumbnailViewModel")
    if not thumb_vm:
        thumb_vm = img_root.get("collectionThumbnailViewModel", {}).get("primaryThumbnail", {}).get("thumbnailViewModel")
    thumb_url = _best_thumb_url((thumb_vm or {}).get("image"))

    badge_text = ""
    for ov in (thumb_vm or {}).get("overlays") or []:
        if not isinstance(ov, dict):
            continue
        badges = (
            ov.get("thumbnailBottomOverlayViewModel", {}).get("badges")
            or ov.get("thumbnailOverlayBadgeViewModel", {}).get("thumbnailBadges")
            or []
        )
        for b in badges:
            if isinstance(b, dict):
                t = _extract_text(b.get("thumbnailBadgeViewModel", {}).get("text"))
                if t:
                    badge_text = t.strip()
                    break
        if badge_text:
            break

    # Avatar + channel ID
    avatar_root = meta.get("image", {}).get("decoratedAvatarViewModel", {})
    avatar_url = _best_thumb_url(avatar_root.get("avatar", {}).get("avatarViewModel", {}).get("image"))
    channel_id = str(
        avatar_root.get("rendererContext", {})
        .get("commandContext", {})
        .get("onTap", {})
        .get("innertubeCommand", {})
        .get("browseEndpoint", {})
        .get("browseId", "")
    ).strip()

    # Metadata rows: [channel_name], [views, published]
    rows = meta.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows") or []
    parts_flat: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        for p in row.get("metadataParts") or []:
            if isinstance(p, dict):
                txt = _extract_text(p.get("text")).strip()
                if txt:
                    parts_flat.append(txt)

    channel_name = parts_flat[0] if len(parts_flat) >= 1 else ""
    views_text = parts_flat[1] if len(parts_flat) >= 2 else ""
    pub_text = parts_flat[2] if len(parts_flat) >= 3 else ""

    # Determine video vs playlist
    watch_ep = (
        node.get("rendererContext", {})
        .get("commandContext", {})
        .get("onTap", {})
        .get("innertubeCommand", {})
        .get("watchEndpoint", {})
    )
    watch_vid = str(watch_ep.get("videoId") or "").strip()
    watch_list = str(watch_ep.get("playlistId") or "").strip()

    is_playlist = "PLAYLIST" in content_type or "MIX" in content_type or (
        bool(content_id) and not _RE_VIDEO_ID.match(content_id)
    )

    if is_playlist:
        pl_id = watch_list or content_id
        if not pl_id:
            return None
        return OnlineVideoItem(
            video_id=watch_vid if _RE_VIDEO_ID.match(watch_vid) else "",
            title=title,
            channel_name=channel_name,
            channel_id=channel_id,
            channel_avatar=avatar_url,
            thumbnail_url=thumb_url,
            duration_text=badge_text,
            views_text=views_text,
            published_text=pub_text,
            item_type="playlist",
            playlist_id=pl_id,
            video_count_text=badge_text,
        )

    vid = content_id if _RE_VIDEO_ID.match(content_id) else watch_vid
    if not _RE_VIDEO_ID.match(vid):
        return None
    is_live = badge_text.upper() in ("LIVE", "TRỰC TIẾP")
    return OnlineVideoItem(
        video_id=vid,
        title=title,
        channel_name=channel_name,
        channel_id=channel_id,
        channel_avatar=avatar_url,
        thumbnail_url=thumb_url or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        duration_text=badge_text,
        duration_sec=parse_duration_text(badge_text),
        views_text=views_text,
        published_text=pub_text,
        is_live=is_live,
        item_type="video",
        playlist_id=watch_list,
    )


def _parse_playlist_panel_video(node: dict[str, Any]) -> OnlineVideoItem | None:
    vid = str(node.get("videoId") or "").strip()
    if not _RE_VIDEO_ID.match(vid):
        return None
    title = _extract_text(node.get("title")).strip()
    if not title:
        return None
    dur = _extract_text(node.get("lengthText")).strip()
    owner = node.get("shortBylineText") or node.get("longBylineText") or {}
    ch_name = _extract_text(owner).strip()
    ch_id = ""
    runs = owner.get("runs") if isinstance(owner, dict) else None
    if isinstance(runs, list):
        for r in runs:
            bid = r.get("navigationEndpoint", {}).get("browseEndpoint", {}).get("browseId", "") if isinstance(r, dict) else ""
            if bid:
                ch_id = str(bid)
                break
    return OnlineVideoItem(
        video_id=vid,
        title=title,
        channel_name=ch_name,
        channel_id=ch_id,
        thumbnail_url=_best_thumb_url(node.get("thumbnail"), vid),
        duration_text=dur,
        duration_sec=parse_duration_text(dur),
        item_type="video",
    )


def _parse_channel_renderer(node: dict[str, Any]) -> OnlineVideoItem | None:
    cid = str(node.get("channelId") or "").strip()
    title = _extract_text(node.get("title")).strip()
    if not cid or not title:
        return None
    thumb = _best_thumb_url(node.get("thumbnail"))
    subs = _extract_text(node.get("videoCountText")) or _extract_text(node.get("subscriberCountText"))
    desc = _extract_text(node.get("descriptionSnippet"))
    return OnlineVideoItem(
        video_id="",
        title=title,
        channel_name=title,
        channel_id=cid,
        channel_avatar=thumb,
        thumbnail_url=thumb,
        views_text=subs.strip(),
        description_snippet=desc.strip(),
        item_type="channel",
    )


def _parse_playlist_renderer(node: dict[str, Any]) -> OnlineVideoItem | None:
    pid = str(node.get("playlistId") or "").strip()
    title = _extract_text(node.get("title")).strip()
    if not pid or not title:
        return None
    thumb = _best_thumb_url(node.get("thumbnails") or node.get("thumbnail"))
    ch_name = _extract_text(node.get("shortBylineText") or node.get("longBylineText")).strip() or "Playlist"
    count_txt = _extract_text(node.get("videoCountText") or node.get("videoCountShortText")).strip()
    return OnlineVideoItem(
        video_id="",
        title=title,
        channel_name=ch_name,
        thumbnail_url=thumb,
        views_text=count_txt,
        playlist_id=pid,
        item_type="playlist",
    )


def _extract_items_from_payload(payload: dict[str, Any], *, limit: int = 36, include_playlists: bool = True, include_channels: bool = True) -> list[OnlineVideoItem]:
    nodes: list[tuple[str, dict[str, Any]]] = []
    keys = {"videoRenderer", "compactVideoRenderer", "gridVideoRenderer", "playlistVideoRenderer", "lockupViewModel"}
    if include_playlists:
        keys.update({"playlistRenderer", "gridPlaylistRenderer"})
    if include_channels:
        keys.add("channelRenderer")
    _walk_nodes(payload, keys, nodes, limit=limit * 2)
    items: list[OnlineVideoItem] = []
    seen: set[str] = set()
    for kind, node in nodes:
        item: OnlineVideoItem | None = None
        if kind == "lockupViewModel":
            item = _parse_lockup_view_model(node)
        elif kind in ("playlistRenderer", "gridPlaylistRenderer"):
            item = _parse_playlist_renderer(node)
        elif kind == "channelRenderer":
            item = _parse_channel_renderer(node)
        else:
            item = _parse_video_renderer(node)
        if item is None:
            continue
        if item.item_type == "playlist" and not include_playlists:
            continue
        if item.item_type == "channel" and not include_channels:
            continue
        dedup_key = f"{item.item_type}:{item.video_id or item.playlist_id or item.channel_id}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _extract_continuation_token(payload: dict[str, Any], *, skip_button_tokens: bool = False) -> str:
    """Extract the next-page InnerTube continuation token from search/browse/comments payloads."""
    if not isinstance(payload, dict):
        return ""
    nodes: list[tuple[str, dict[str, Any]]] = []
    _walk_nodes(
        payload,
        {"continuationItemRenderer", "nextContinuationData", "reloadContinuationData"},
        nodes,
        limit=16,
    )
    fallback_tok = ""
    for kind, node in nodes:
        if kind == "continuationItemRenderer":
            # Skip nested reply-thread button continuations when scanning top-level comments
            if skip_button_tokens and isinstance(node.get("button"), dict) and not node.get("continuationEndpoint"):
                continue
            ep = node.get("continuationEndpoint") or {}
            if not isinstance(ep, dict):
                continue
            cmd = ep.get("continuationCommand") or {}
            if isinstance(cmd, dict):
                tok = str(cmd.get("token") or "").strip()
                if tok:
                    return tok
            if not skip_button_tokens:
                btn_ep = (node.get("button") or {}).get("buttonRenderer", {}).get("command", {})
                if isinstance(btn_ep, dict):
                    cmd2 = btn_ep.get("continuationCommand") or {}
                    if isinstance(cmd2, dict):
                        tok2 = str(cmd2.get("token") or "").strip()
                        if tok2 and not fallback_tok:
                            fallback_tok = tok2
        elif kind in ("nextContinuationData", "reloadContinuationData"):
            tok = str(node.get("continuation") or "").strip()
            if tok and not fallback_tok:
                fallback_tok = tok
    return fallback_tok


# =====================================================================
# ENCRYPTED YOUTUBE COOKIE VAULT (WINDOWS DPAPI — USER-BOUND, ZERO PLAINTEXT)
# =====================================================================

COOKIE_VAULT_SENTINEL = "__BOTUBE_COOKIE_VAULT__"
_COOKIE_VAULT_MAGIC_DPAPI = b"BTCV1\x00"
_COOKIE_VAULT_MAGIC_PORTABLE = b"BTCV0\x00"
_COOKIE_VAULT_ENTROPY = b"BoTube.YouTubeCookieVault.v1"
_COOKIE_MAX_BYTES = 4 * 1024 * 1024  # 4 MB safety cap
_YT_CORE_AUTH_COOKIES = frozenset({
    "SAPISID",
    "__Secure-3PAPISID",
    "__Secure-1PAPISID",
    "SID",
    "__Secure-1PSID",
    "__Secure-3PSID",
})
_YT_AUTH_COOKIE_NAMES = frozenset({
    *_YT_CORE_AUTH_COOKIES,
    "HSID",
    "SSID",
    "APISID",
    "LOGIN_INFO",
})


def cookie_vault_path() -> Path:
    """Return private path for the encrypted YouTube cookie vault inside BoTube storage."""
    return Path(storage_dir()) / "youtube-cookies.vault"


def secure_wipe_file(path: Path | str) -> bool:
    """Overwrite a sensitive file with zero bytes, fsync, and unlink it safely."""
    p = Path(path)
    if not p.exists():
        return True
    try:
        try:
            os.chmod(p, 0o666)
        except OSError:
            pass
        size = p.stat().st_size
        if size > 0:
            chunk = b"\x00" * min(size, 65536)
            with open(p, "r+b") as fh:
                remaining = size
                while remaining > 0:
                    n = min(remaining, len(chunk))
                    fh.write(chunk if n == len(chunk) else (b"\x00" * n))
                    remaining -= n
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
    except OSError as err:
        logger.debug("Zero-overwrite before delete skipped for %s: %s", p, err)
    try:
        p.unlink(missing_ok=True)
    except OSError as err:
        logger.warning("Failed to delete sensitive file %s: %s", p, err)
        return False
    return not p.exists()


def validate_netscape_cookie_text(text: str) -> tuple[bool, str, bool]:
    """Validate Netscape cookies.txt text. Returns (ok, message, has_auth_cookie)."""
    if not text or not text.strip():
        return (False, "Tệp cookies.txt đang trống.", False)
    cleaned = text.lstrip("\ufeff")
    total_rows = 0
    yt_rows = 0
    has_auth = False
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].strip().lower()
        name = parts[5].strip()
        val = parts[6].strip()
        if not domain or not name:
            continue
        total_rows += 1
        if domain.endswith("youtube.com") or domain.endswith("google.com") or domain.endswith("youtu.be"):
            yt_rows += 1
            if name in _YT_CORE_AUTH_COOKIES and val and val.lower() not in ("deleted", "expired"):
                has_auth = True
    if total_rows == 0:
        return (
            False,
            "Tệp không đúng chuẩn Netscape cookies.txt (hãy xuất bằng tiện ích Get cookies.txt LOCALLY).",
            False,
        )
    if yt_rows == 0:
        return (
            False,
            "Không tìm thấy cookie của YouTube/Google trong tệp này. Hãy mở youtube.com rồi xuất lại.",
            False,
        )
    return (True, f"{yt_rows} cookie YouTube/Google hợp lệ", has_auth)


def _dpapi_protect(raw: bytes) -> bytes:
    """Encrypt bytes using Windows DPAPI bound to the current Windows user account."""
    if not raw:
        raise ValueError("Empty cookie payload")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_buf = ctypes.create_string_buffer(raw, len(raw))
        ent_buf = ctypes.create_string_buffer(_COOKIE_VAULT_ENTROPY, len(_COOKIE_VAULT_ENTROPY))
        in_blob = _DATA_BLOB(len(raw), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
        ent_blob = _DATA_BLOB(len(_COOKIE_VAULT_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        try:
            ok = crypt32.CryptProtectData(
                ctypes.byref(in_blob),
                "BoTube YouTube Cookie Vault",
                ctypes.byref(ent_blob),
                None,
                None,
                0x01,  # CRYPTPROTECT_UI_FORBIDDEN
                ctypes.byref(out_blob),
            )
            if not ok:
                raise OSError(f"Windows DPAPI CryptProtectData failed (err={ctypes.GetLastError()})")
            try:
                cipher = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            finally:
                if out_blob.pbData:
                    kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
            return _COOKIE_VAULT_MAGIC_DPAPI + cipher
        finally:
            ctypes.memset(in_buf, 0, len(raw))

    # Non-Windows fallback (private 0600 obfuscated blob)
    import hashlib
    import zlib

    comp = zlib.compress(raw, 6)
    seed = hashlib.sha256(_COOKIE_VAULT_ENTROPY + os.path.expanduser("~").encode("utf-8", "ignore")).digest()
    out = bytearray(len(comp))
    for i, b in enumerate(comp):
        out[i] = b ^ seed[i % len(seed)]
    return _COOKIE_VAULT_MAGIC_PORTABLE + bytes(out)


def _dpapi_unprotect(blob: bytes) -> bytes:
    """Decrypt bytes stored by _dpapi_protect."""
    if not blob:
        raise ValueError("Empty cookie vault")
    if blob.startswith(_COOKIE_VAULT_MAGIC_DPAPI):
        if os.name != "nt":
            raise OSError("Windows DPAPI cookie vault can only be decrypted on Windows.")
        import ctypes
        from ctypes import wintypes

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        cipher = blob[len(_COOKIE_VAULT_MAGIC_DPAPI):]
        in_buf = ctypes.create_string_buffer(cipher, len(cipher))
        ent_buf = ctypes.create_string_buffer(_COOKIE_VAULT_ENTROPY, len(_COOKIE_VAULT_ENTROPY))
        in_blob = _DATA_BLOB(len(cipher), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
        ent_blob = _DATA_BLOB(len(_COOKIE_VAULT_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"Windows DPAPI CryptUnprotectData failed (err={ctypes.GetLastError()})")
        try:
            raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            if out_blob.pbData and out_blob.cbData:
                ctypes.memset(ctypes.cast(out_blob.pbData, ctypes.c_void_p), 0, out_blob.cbData)
            return raw
        finally:
            if out_blob.pbData:
                kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

    if blob.startswith(_COOKIE_VAULT_MAGIC_PORTABLE):
        import hashlib
        import zlib

        enc = blob[len(_COOKIE_VAULT_MAGIC_PORTABLE):]
        seed = hashlib.sha256(_COOKIE_VAULT_ENTROPY + os.path.expanduser("~").encode("utf-8", "ignore")).digest()
        comp = bytes(b ^ seed[i % len(seed)] for i, b in enumerate(enc))
        return zlib.decompress(comp)

    raise ValueError("Invalid BoTube cookie vault format")


def has_cookie_vault(vault_path: Path | str | None = None) -> bool:
    """Return True if a non-empty encrypted BoTube cookie vault exists on disk."""
    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    try:
        return vp.is_file() and vp.stat().st_size > len(_COOKIE_VAULT_MAGIC_DPAPI)
    except OSError:
        return False


def read_cookie_vault_bytes(vault_path: Path | str | None = None) -> bytes:
    """Decrypt and return the Netscape cookie bytes from BoTube's private DPAPI vault."""
    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    if not vp.is_file():
        raise FileNotFoundError("Không tìm thấy Két Cookie mã hóa của BoTube.")
    return _dpapi_unprotect(vp.read_bytes())


def import_cookies_into_vault(
    source_path: Path | str,
    *,
    wipe_source: bool = False,
    vault_path: Path | str | None = None,
) -> tuple[bool, str]:
    """Validate a Netscape cookies.txt file, encrypt it into BoTube's DPAPI vault, and optionally shred the source file."""
    src = Path(source_path)
    if not src.is_file():
        return (False, "Không tìm thấy tệp cookies.txt đã chọn.")
    try:
        size = src.stat().st_size
    except OSError as err:
        return (False, f"Không đọc được tệp cookie: {err}")
    if size <= 0 or size > _COOKIE_MAX_BYTES:
        return (False, "Tệp cookies.txt trống hoặc vượt quá giới hạn 4 MB.")

    try:
        raw_bytes = src.read_bytes()
    except OSError as err:
        return (False, f"Không đọc được nội dung tệp cookie: {err}")

    text = raw_bytes.decode("utf-8", errors="replace")
    ok_fmt, fmt_msg, has_auth = validate_netscape_cookie_text(text)
    if not ok_fmt:
        return (False, fmt_msg)

    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    try:
        encrypted = _dpapi_protect(raw_bytes)
        vp.parent.mkdir(parents=True, exist_ok=True)
        tmp = vp.with_suffix(".vault.tmp")
        tmp.write_bytes(encrypted)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, vp)
        # Verify encrypted vault can be cleanly decrypted BEFORE ever wiping the original file!
        if read_cookie_vault_bytes(vp) != raw_bytes:
            raise OSError("Kiểm tra toàn vẹn Két Cookie mã hóa thất bại.")
    except Exception as err:
        return (False, f"Lỗi mã hóa Két Cookie (DPAPI): {err}")

    wiped = False
    if wipe_source:
        try:
            same_file = src.resolve() == vp.resolve()
        except OSError:
            same_file = False
        if not same_file:
            wiped = secure_wipe_file(src)

    auth_note = "" if has_auth else " (Lưu ý: tệp có thể được xuất khi chưa đăng nhập YouTube)"
    if wiped:
        return (
            True,
            f"🔒 Đã mã hóa an toàn vào Két BoTube (Windows DPAPI · {fmt_msg}) và đã xóa sạch tệp gốc trong máy!{auth_note}",
        )
    return (
        True,
        f"🔒 Đã mã hóa an toàn vào Két BoTube (Windows DPAPI · {fmt_msg}). Bạn có thể xóa tệp cookies.txt trong Downloads ngay bây giờ!{auth_note}",
    )


_VAULT_WRITE_LOCK = threading.Lock()


def update_cookie_vault_bytes(
    raw_bytes: bytes,
    *,
    vault_path: Path | str | None = None,
    require_auth: bool = True,
) -> bool:
    """Atomically re-encrypt rotated Netscape cookies back into BoTube's Windows DPAPI vault."""
    if not raw_bytes or len(raw_bytes) > _COOKIE_MAX_BYTES:
        return False
    text = raw_bytes.decode("utf-8", errors="replace")
    ok_fmt, _msg, has_auth = validate_netscape_cookie_text(text)
    if not ok_fmt or (require_auth and not has_auth):
        return False
    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    with _VAULT_WRITE_LOCK:
        try:
            encrypted = _dpapi_protect(raw_bytes)
            vp.parent.mkdir(parents=True, exist_ok=True)
            tmp = vp.with_suffix(".vault.tmp")
            tmp.write_bytes(encrypted)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, vp)
            return True
        except Exception as err:
            logger.debug("Cookie vault write-back skipped: %s", err)
            return False


def _parse_netscape_rows(text: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for raw_line in (text or "").lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        http_only = False
        if line.startswith("#HttpOnly_"):
            http_only = True
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        rows.append({
            "http_only": "1" if http_only else "",
            "domain": parts[0].strip(),
            "subdomains": parts[1].strip() or "TRUE",
            "path": parts[2].strip() or "/",
            "secure": parts[3].strip() or "TRUE",
            "expires": parts[4].strip() or "0",
            "name": parts[5].strip(),
            "value": parts[6].strip(),
        })
    return rows


def _format_netscape_rows(rows: list[dict[str, str]]) -> bytes:
    lines = ["# Netscape HTTP Cookie File"]
    for r in rows:
        prefix = "#HttpOnly_" if r.get("http_only") else ""
        lines.append(
            f"{prefix}{r['domain']}\t{r['subdomains']}\t{r['path']}\t{r['secure']}\t{r['expires']}\t{r['name']}\t{r['value']}"
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def merge_rotated_cookie_bytes(
    updated_bytes: bytes,
    *,
    vault_path: Path | str | None = None,
) -> bool:
    """Non-destructively merge rotated YouTube cookies (e.g. __Secure-1PSIDTS) into DPAPI vault without ever dropping core auth tokens."""
    if not updated_bytes or len(updated_bytes) > _COOKIE_MAX_BYTES:
        return False
    up_rows = _parse_netscape_rows(updated_bytes.decode("utf-8", errors="replace"))
    if not up_rows:
        return False
    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    with _VAULT_WRITE_LOCK:
        try:
            if not has_cookie_vault(vp):
                return False
            cur_raw = read_cookie_vault_bytes(vp)
            cur_rows = _parse_netscape_rows(cur_raw.decode("utf-8", errors="replace"))
            by_key: dict[tuple[str, str, str], int] = {
                (r["domain"].lower(), r["path"], r["name"]): idx for idx, r in enumerate(cur_rows)
            }
            changed = False
            for ur in up_rows:
                name = ur["name"]
                val = ur["value"]
                if not name or not ur["domain"]:
                    continue
                # Never overwrite valid auth/session tokens with empty/deleted values from failed requests!
                if not val or val.lower() in ("deleted", "expired"):
                    continue
                k = (ur["domain"].lower(), ur["path"], name)
                if k in by_key:
                    existing = cur_rows[by_key[k]]
                    if existing["value"] != val or existing["expires"] != ur["expires"]:
                        existing["value"] = val
                        if ur["expires"] and ur["expires"] != "0":
                            existing["expires"] = ur["expires"]
                        if ur["http_only"]:
                            existing["http_only"] = "1"
                        changed = True
                else:
                    dom_l = ur["domain"].lower()
                    if dom_l.endswith(("youtube.com", "google.com", "youtu.be")):
                        by_key[k] = len(cur_rows)
                        cur_rows.append(dict(ur))
                        changed = True
            if not changed:
                return False
            merged_bytes = _format_netscape_rows(cur_rows)
            ok_fmt, _msg, has_auth = validate_netscape_cookie_text(merged_bytes.decode("utf-8", errors="replace"))
            if not ok_fmt or not has_auth:
                return False
            encrypted = _dpapi_protect(merged_bytes)
            vp.parent.mkdir(parents=True, exist_ok=True)
            tmp = vp.with_suffix(".vault.tmp")
            tmp.write_bytes(encrypted)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, vp)
            return True
        except Exception as err:
            logger.debug("Cookie vault merge skipped: %s", err)
            return False


def build_sapisidhash_header(
    cookies_map: dict[str, str],
    *,
    origin: str = "https://www.youtube.com",
    now_ts: int | None = None,
) -> str:
    """Compute YouTube Web 1st-party SAPISIDHASH Authorization header from cookie jar."""
    import hashlib

    sapi = (
        cookies_map.get("SAPISID")
        or cookies_map.get("__Secure-3PAPISID")
        or cookies_map.get("__Secure-1PAPISID")
        or ""
    ).strip()
    if not sapi:
        return ""
    ts = int(now_ts if now_ts is not None else time.time())
    tokens: list[str] = []
    for scheme, val in (
        ("SAPISIDHASH", sapi),
        ("SAPISID1PHASH", (cookies_map.get("__Secure-1PAPISID") or sapi).strip()),
        ("SAPISID3PHASH", (cookies_map.get("__Secure-3PAPISID") or sapi).strip()),
    ):
        if val:
            digest = hashlib.sha1(f"{ts} {val} {origin}".encode("utf-8")).hexdigest()
            tokens.append(f"{scheme} {ts}_{digest}")
    return " ".join(tokens)


def find_latest_downloads_cookie_file(downloads_dir: Path | str | None = None) -> Path | None:
    """Locate the newest valid YouTube Netscape cookies.txt exported to the user's Downloads folder."""
    dl_dir = Path(downloads_dir) if downloads_dir is not None else (Path.home() / "Downloads")
    if not dl_dir.is_dir():
        return None
    now = time.time()
    cands: list[tuple[float, Path]] = []
    try:
        for entry in dl_dir.iterdir():
            if not entry.is_file() or entry.suffix.lower() != ".txt":
                continue
            name_low = entry.name.lower()
            if "cookie" not in name_low and "youtube" not in name_low:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size <= 0 or st.st_size > _COOKIE_MAX_BYTES:
                continue
            if (now - st.st_mtime) > (14 * 86400):
                continue
            cands.append((st.st_mtime, entry))
    except OSError:
        return None
    cands.sort(key=lambda pair: pair[0], reverse=True)
    for _mtime, path in cands[:8]:
        try:
            txt = path.read_bytes().decode("utf-8", errors="replace")
            ok_fmt, _msg, _auth = validate_netscape_cookie_text(txt)
            if ok_fmt:
                return path
        except OSError:
            continue
    return None


def launch_youtube_incognito_signin() -> tuple[bool, str]:
    """Open user's real Chrome/Edge/Brave in an Incognito/InPrivate YouTube sign-in window for 6-12 month sessions."""
    url = "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F"
    if os.name == "nt":
        prog = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        prog86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")
        browsers = [
            ("Google Chrome", [
                Path(prog) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(prog86) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ], "--incognito"),
            ("Microsoft Edge", [
                Path(prog86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(prog) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ], "--inprivate"),
            ("Brave", [
                Path(prog) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                Path(local_app) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ], "--incognito"),
        ]
        for label, paths, flag in browsers:
            for exe in paths:
                if exe.is_file():
                    try:
                        subprocess.Popen([str(exe), flag, url], close_fds=True)
                        return (True, label)
                    except OSError:
                        continue
    return (False, "")


def delete_cookie_vault(vault_path: Path | str | None = None) -> bool:
    """Securely zero-overwrite and delete BoTube's encrypted cookie vault."""
    vp = Path(vault_path) if vault_path is not None else cookie_vault_path()
    return secure_wipe_file(vp)


def has_active_cookie_source(
    cookies_browser: str = "",
    cookies_file: str = "",
    *,
    vault_path: Path | str | None = None,
) -> bool:
    """Return True if a valid encrypted vault, existing cookies.txt, or browser profile is configured."""
    c_file = str(cookies_file or "").strip()
    if c_file == COOKIE_VAULT_SENTINEL:
        return has_cookie_vault(vault_path)
    if c_file and Path(c_file).is_file():
        return True
    return bool(normalize_cookies_browser(cookies_browser))


# =====================================================================
# ISOLATED LOCAL PROFILE STORE (ZERO GOOGLE WRITE RISK)
# =====================================================================

class YouTubeOnlineProfileStore:
    """Thread-safe local profile store for YouTube Online (subscriptions, playlists, likes, history)."""

    DEFAULT_PREFS: dict[str, Any] = {
        "quality": "1080p",
        "audio_only": False,
        "subtitle_mode": "off",  # 'off' | 'youtube_cc' | 'ai_botube'
        "subtitle_lang": "vi",
        "allow_ai_sub": True,
        "allow_ai_translate": True,
        "autoplay": True,
        "speed": 1.0,
        "volume": 0.7,
        "cookies_browser": "",
        "cookies_file": "",
        "cookie_auto_wipe_source": True,
    }

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else (Path(storage_dir()) / "youtube-online-profile.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = self._empty_state()
        self.load()

    def _empty_state(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "subscriptions": [],
            "liked_videos": [],
            "watch_later": [],
            "playlists": [],
            "watch_history": [],
            "search_history": [],
            "account_snapshots": {},
            "preferences": dict(self.DEFAULT_PREFS),
        }

    def load(self) -> None:
        with self._lock:
            state = self._empty_state()
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        for k in ("subscriptions", "liked_videos", "watch_later", "playlists", "watch_history", "search_history"):
                            if isinstance(raw.get(k), list):
                                state[k] = raw[k]
                        if isinstance(raw.get("account_snapshots"), dict):
                            state["account_snapshots"] = raw["account_snapshots"]
                        if isinstance(raw.get("preferences"), dict):
                            merged = dict(self.DEFAULT_PREFS)
                            merged.update(raw["preferences"])
                            state["preferences"] = merged
                except Exception as err:
                    logger.warning("Failed to load YouTube online profile: %s", err)
            # Auto-recover encrypted DPAPI vault on startup/reboot whenever the vault exists on disk
            # (even if a stale cookies_browser preference remained from an earlier attempt).
            prefs = state["preferences"]
            if not str(prefs.get("cookies_file") or "").strip():
                if has_cookie_vault(self.path.parent / "youtube-cookies.vault"):
                    prefs["cookies_file"] = COOKIE_VAULT_SENTINEL
            self._data = state

    def save(self) -> None:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError as err:
                logger.warning("Failed to save YouTube online profile: %s", err)

    # --- Preferences ---
    def get_pref(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data["preferences"].get(key, self.DEFAULT_PREFS.get(key, default))

    def set_pref(self, key: str, value: Any) -> None:
        with self._lock:
            self._data["preferences"][key] = value
            self.save()

    # --- Subscriptions ---
    def list_subscriptions(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(s) for s in self._data["subscriptions"]]

    def is_subscribed(self, channel_id: str) -> bool:
        cid = str(channel_id or "").strip()
        if not cid:
            return False
        with self._lock:
            return any(str(s.get("channel_id") or "") == cid for s in self._data["subscriptions"])

    def toggle_subscription(self, channel_id: str, name: str, avatar_url: str = "") -> bool:
        cid = str(channel_id or "").strip()
        if not cid:
            return False
        with self._lock:
            subs = self._data["subscriptions"]
            for idx, s in enumerate(subs):
                if str(s.get("channel_id") or "") == cid:
                    subs.pop(idx)
                    self.save()
                    return False
            subs.insert(0, {
                "channel_id": cid,
                "name": str(name or cid).strip(),
                "avatar_url": str(avatar_url or "").strip(),
                "subscribed_at": int(time.time()),
            })
            self.save()
            return True

    def import_subscriptions_csv(self, csv_path: Path | str) -> int:
        """Import Google Takeout YouTube subscriptions.csv (Channel Id, Channel Url, Channel Title)."""
        import csv
        added = 0
        p = Path(csv_path)
        if not p.is_file():
            return 0
        with p.open("r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.reader(f)
            rows = list(reader)
        with self._lock:
            existing = {str(s.get("channel_id") or "") for s in self._data["subscriptions"]}
            for row in rows:
                if len(row) < 3:
                    continue
                cid = row[0].strip()
                title = row[2].strip()
                if not cid or cid.lower().startswith("channel") or not cid.startswith("UC"):
                    continue
                if cid in existing:
                    continue
                existing.add(cid)
                self._data["subscriptions"].append({
                    "channel_id": cid,
                    "name": title or cid,
                    "avatar_url": "",
                    "subscribed_at": int(time.time()),
                })
                added += 1
            if added:
                self.save()
        return added

    # --- Liked Videos ---
    def list_liked(self) -> list[OnlineVideoItem]:
        with self._lock:
            return [OnlineVideoItem.from_dict(d) for d in self._data["liked_videos"]]

    def is_liked(self, video_id: str) -> bool:
        vid = str(video_id or "").strip()
        if not vid:
            return False
        with self._lock:
            return any(str(v.get("video_id") or "") == vid for v in self._data["liked_videos"])

    def toggle_like(self, item: OnlineVideoItem) -> bool:
        vid = str(item.video_id or "").strip()
        if not vid:
            return False
        with self._lock:
            liked = self._data["liked_videos"]
            for idx, v in enumerate(liked):
                if str(v.get("video_id") or "") == vid:
                    liked.pop(idx)
                    self.save()
                    return False
            liked.insert(0, item.to_dict())
            del liked[500:]
            self.save()
            return True

    # --- Watch Later (Isolated In-Tab YouTube Queue) ---
    def list_watch_later(self) -> list[OnlineVideoItem]:
        with self._lock:
            return [OnlineVideoItem.from_dict(d) for d in self._data.get("watch_later", [])]

    def is_in_watch_later(self, video_id: str) -> bool:
        vid = str(video_id or "").strip()
        if not vid:
            return False
        with self._lock:
            return any(str(v.get("video_id") or "") == vid for v in self._data.get("watch_later", []))

    def toggle_watch_later(self, item: OnlineVideoItem) -> bool:
        vid = str(item.video_id or "").strip()
        if not vid:
            return False
        with self._lock:
            wl = self._data.setdefault("watch_later", [])
            for idx, v in enumerate(wl):
                if str(v.get("video_id") or "") == vid:
                    wl.pop(idx)
                    self.save()
                    return False
            wl.insert(0, item.to_dict())
            del wl[500:]
            self.save()
            return True

    # --- Online Playlists (Custom + Synced YouTube Playlists) ---
    def list_playlists(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(p) for p in self._data["playlists"]]

    def create_playlist(self, name: str, *, source_url: str = "", playlist_id: str = "", items: list[OnlineVideoItem] | None = None) -> dict[str, Any]:
        clean = str(name or "").strip() or "Playlist Online"
        pid = str(playlist_id or f"local_{int(time.time() * 1000)}")
        with self._lock:
            for existing in self._data["playlists"]:
                if existing.get("id") == pid:
                    existing["name"] = clean
                    if source_url:
                        existing["source_url"] = source_url
                    if items is not None:
                        existing["items"] = [it.to_dict() for it in items]
                    existing["updated_at"] = int(time.time())
                    self.save()
                    return dict(existing)
            entry = {
                "id": pid,
                "name": clean,
                "source_url": str(source_url or "").strip(),
                "is_synced_yt": bool(source_url),
                "items": [it.to_dict() for it in (items or [])],
                "created_at": int(time.time()),
                "updated_at": int(time.time()),
            }
            self._data["playlists"].insert(0, entry)
            self.save()
            return dict(entry)

    def add_item_to_playlist(self, playlist_id: str, item: OnlineVideoItem) -> bool:
        if not item.video_id:
            return False
        with self._lock:
            for pl in self._data["playlists"]:
                if pl.get("id") == playlist_id:
                    items = pl.setdefault("items", [])
                    if any(str(x.get("video_id") or "") == item.video_id for x in items):
                        return False
                    items.append(item.to_dict())
                    pl["updated_at"] = int(time.time())
                    self.save()
                    return True
        return False

    def delete_playlist(self, playlist_id: str) -> bool:
        with self._lock:
            before = len(self._data["playlists"])
            self._data["playlists"] = [p for p in self._data["playlists"] if p.get("id") != playlist_id]
            changed = len(self._data["playlists"]) != before
            if changed:
                self.save()
            return changed

    # --- Watch History & Search History ---
    def record_watch(self, item: OnlineVideoItem, position_sec: float = 0.0) -> None:
        if not item.video_id:
            return
        with self._lock:
            hist = self._data["watch_history"]
            prev_dur = 0
            for h in hist:
                if str(h.get("video_id") or "") == item.video_id:
                    prev_dur = int(h.get("duration_sec") or 0)
                    break
            hist[:] = [h for h in hist if str(h.get("video_id") or "") != item.video_id]
            entry = item.to_dict()
            if not int(entry.get("duration_sec") or 0) and prev_dur > 0:
                entry["duration_sec"] = prev_dur
            entry["watched_at"] = int(time.time())
            entry["position_sec"] = max(0.0, float(position_sec or 0.0))
            hist.insert(0, entry)
            del hist[200:]
            self.save()

    def get_watch_position(self, video_id: str) -> float:
        """Return saved playback position (seconds) for Smart Resume, or 0.0 if none/finished."""
        vid = str(video_id or "").strip()
        if not vid:
            return 0.0
        with self._lock:
            for h in self._data.get("watch_history", []):
                if str(h.get("video_id") or "") == vid:
                    pos = max(0.0, float(h.get("position_sec") or 0.0))
                    dur = int(h.get("duration_sec") or 0)
                    if dur > 30 and pos >= (dur - 12.0):
                        return 0.0
                    return pos
        return 0.0

    def clear_watch_position(self, video_id: str) -> None:
        """Reset saved resume timestamp for a video to 0.0 without deleting it from watch history."""
        vid = str(video_id or "").strip()
        if not vid:
            return
        with self._lock:
            changed = False
            for h in self._data.get("watch_history", []):
                if str(h.get("video_id") or "") == vid:
                    if float(h.get("position_sec") or 0.0) > 0.0:
                        h["position_sec"] = 0.0
                        changed = True
                    break
            if changed:
                self.save()

    def get_watch_progress_map(self) -> dict[str, float]:
        """Return {video_id: ratio (0.02..0.98)} for partially watched videos (for card progress bars)."""
        out: dict[str, float] = {}
        with self._lock:
            for h in self._data.get("watch_history", []):
                vid = str(h.get("video_id") or "").strip()
                if not vid:
                    continue
                pos = float(h.get("position_sec") or 0.0)
                dur = int(h.get("duration_sec") or 0)
                if dur <= 0:
                    dur = parse_duration_text(str(h.get("duration_text") or ""))
                if pos >= 5.0 and dur > 0:
                    if dur > 30 and pos >= (dur - 10.0):
                        continue
                    ratio = max(0.02, min(0.98, pos / float(dur)))
                    out[vid] = ratio
        return out

    def list_watch_history(self) -> list[OnlineVideoItem]:
        with self._lock:
            return [OnlineVideoItem.from_dict(d) for d in self._data["watch_history"]]

    def clear_watch_history(self) -> None:
        with self._lock:
            self._data["watch_history"] = []
            self.save()

    def record_search(self, query: str) -> None:
        q = str(query or "").strip()
        if not q:
            return
        with self._lock:
            sh = self._data["search_history"]
            sh[:] = [s for s in sh if str(s).lower() != q.lower()]
            sh.insert(0, q)
            del sh[30:]
            self.save()

    def list_search_history(self) -> list[str]:
        with self._lock:
            return list(self._data["search_history"])

    # --- Persistent Account Sync Snapshots (Instant 0ms Startup Recall) ---
    def get_account_snapshot(self, section: str) -> list[OnlineVideoItem]:
        sec = str(section or "").strip().lower()
        if not sec:
            return []
        with self._lock:
            snaps = self._data.get("account_snapshots")
            if not isinstance(snaps, dict):
                return []
            raw_list = snaps.get(sec)
            if not isinstance(raw_list, list):
                return []
            return [OnlineVideoItem.from_dict(d) for d in raw_list if isinstance(d, dict)]

    def save_account_snapshot(self, section: str, items: list[OnlineVideoItem]) -> None:
        sec = str(section or "").strip().lower()
        if not sec:
            return
        with self._lock:
            snaps = self._data.setdefault("account_snapshots", {})
            if not isinstance(snaps, dict):
                snaps = {}
                self._data["account_snapshots"] = snaps
            snaps[sec] = [it.to_dict() for it in (items or [])[:100]]
            self.save()

    def clear_account_snapshots(self) -> None:
        with self._lock:
            if self._data.get("account_snapshots"):
                self._data["account_snapshots"] = {}
                self.save()


def is_bo_ai_subtitle_available(profile: YouTubeOnlineProfileStore | None = None) -> tuple[bool, str]:
    """Return (available, reason_key) for Whisper AI subtitle generation on YouTube Online.

    Checks:
      1. User preference `allow_ai_sub` in YouTube profile (`disabled_by_user`).
      2. BoTube Settings AI toggle (`ai_subtitle_enabled` if explicitly set to False in QSettings).
      3. BoTube installed Whisper/Torch AI resources (`check_resource_status()['ready']`).
    """
    if profile is not None and not bool(profile.get_pref("allow_ai_sub", True)):
        return (False, "disabled_by_user")
    try:
        from PySide6.QtCore import QSettings
        qs = QSettings("MyStudio", "AI_Music_Player")
        raw_flag = qs.value("ai_subtitle_enabled", None)
        if raw_flag is not None and str(raw_flag).strip().lower() in ("0", "false", "off", "no"):
            return (False, "disabled_in_settings")
    except Exception:
        pass
    try:
        from download_core.download_source_app import check_resource_status
        st = check_resource_status()
        if not bool(st.get("ready", False)):
            return (False, "not_installed")
    except Exception:
        pass
    return (True, "ready")


# =====================================================================
# YOUTUBE ONLINE CLIENT (INNERTUBE + PORTABLE YT-DLP.EXE)
# =====================================================================

class YouTubeOnlineClient:
    """Resilient, paced, read-only YouTube client powered by InnerTube VISIONOS + bundled yt-dlp.exe."""

    _MIN_PACE_SEC = 0.12
    _FEED_CACHE_TTL_SEC = 300.0
    _STREAM_CACHE_TTL_SEC = 2400.0
    _VISITOR_TTL_SEC = 1200.0

    _SESSION_POOL_MAX = 4

    def __init__(self, profile_store: YouTubeOnlineProfileStore | None = None):
        self.profile = profile_store
        self._session_pool: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=self._SESSION_POOL_MAX)
        self._checked_out_lock = threading.Lock()
        self._checked_out_sessions: set[Any] = set()
        self._closed = False
        self._visitor_lock = threading.Lock()
        self._visitor_data = ""
        self._visitor_mono = 0.0
        self._pace_lock = threading.Lock()
        self._last_req_mono = 0.0
        self._cache_lock = threading.Lock()
        self._feed_cache: dict[str, tuple[float, Any]] = {}
        self._stream_cache: dict[str, ResolvedStream] = {}

    def _create_session(self):
        import requests
        from requests.adapters import HTTPAdapter
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        sess.headers.update({
            "User-Agent": _USER_AGENT,
            "Origin": "https://www.youtube.com",
            "Referer": "https://www.youtube.com/",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        })
        return sess

    def _get_session(self):
        """Checkout a warm reusable session from the bounded pool (or create one if pool is empty)."""
        try:
            return self._session_pool.get_nowait()
        except queue.Empty:
            return self._create_session()

    def _drain_session_pool(self) -> None:
        while True:
            try:
                pooled = self._session_pool.get_nowait()
            except queue.Empty:
                break
            try:
                pooled.close()
            except Exception:
                pass

    def _release_session(self, sess) -> None:
        if sess is None:
            return
        if self._closed:
            try:
                sess.close()
            except Exception:
                pass
            return
        try:
            self._session_pool.put_nowait(sess)
        except queue.Full:
            try:
                sess.close()
            except Exception:
                pass
            return
        # Re-check after put_nowait() to close any TOCTOU window with concurrent close().
        if self._closed:
            self._drain_session_pool()

    @contextlib.contextmanager
    def _borrow_session(self):
        """Thread-safe exclusive checkout/return of a pooled requests.Session with Keep-Alive reuse."""
        patched = "_get_session" in getattr(self, "__dict__", {})
        sess = self._get_session()
        if not patched and sess is not None:
            with self._checked_out_lock:
                self._checked_out_sessions.add(sess)
        try:
            yield sess
        finally:
            if not patched and sess is not None:
                with self._checked_out_lock:
                    self._checked_out_sessions.discard(sess)
                self._release_session(sess)

    def clear_home_cache(self) -> None:
        with self._cache_lock:
            for k in [k for k in self._feed_cache if k.startswith(("home:", "home_page:"))]:
                self._feed_cache.pop(k, None)

    def trim_caches(self, *, keep_feeds: int = 8, keep_streams: int = 6) -> None:
        """Evict older in-RAM feed/stream cache entries to keep footprint tiny on low-RAM PCs."""
        with self._cache_lock:
            if len(self._feed_cache) > keep_feeds:
                oldest = sorted(self._feed_cache.items(), key=lambda kv: kv[1][0])[: max(0, len(self._feed_cache) - keep_feeds)]
                for k, _ in oldest:
                    self._feed_cache.pop(k, None)
            if len(self._stream_cache) > keep_streams:
                oldest_s = sorted(
                    self._stream_cache.items(),
                    key=lambda kv: float(getattr(kv[1], "resolved_at_mono", 0.0)),
                )[: max(0, len(self._stream_cache) - keep_streams)]
                for k, _ in oldest_s:
                    self._stream_cache.pop(k, None)

    def close(self) -> None:
        self._closed = True
        with self._checked_out_lock:
            active_sessions = list(self._checked_out_sessions)
            self._checked_out_sessions.clear()
        for sess in active_sessions:
            try:
                sess.close()
            except Exception:
                pass
        while True:
            try:
                sess = self._session_pool.get_nowait()
            except queue.Empty:
                break
            try:
                sess.close()
            except Exception:
                pass
        with self._cache_lock:
            self._feed_cache.clear()
            self._stream_cache.clear()

    def _pace(self) -> None:
        with self._pace_lock:
            now = time.monotonic()
            wait = self._MIN_PACE_SEC - (now - self._last_req_mono)
            if wait > 0:
                time.sleep(wait)
            self._last_req_mono = time.monotonic()

    @staticmethod
    def _context(lang: str = "vi") -> dict[str, Any]:
        is_en = str(lang or "vi").lower().startswith("en")
        return {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": _INNERTUBE_CLIENT_VERSION,
                    "hl": "en" if is_en else "vi",
                    "gl": "US" if is_en else "VN",
                }
            }
        }

    def _innertube_post(self, endpoint: str, body: dict[str, Any], *, timeout: float = 12.0) -> dict[str, Any]:
        self._pace()
        with self._borrow_session() as sess:
            resp = sess.post(
                f"{_INNERTUBE_BASE}/{endpoint}?prettyPrint=false",
                json=body,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {}

    def _cache_get(self, key: str, ttl: float = _FEED_CACHE_TTL_SEC) -> Any:
        with self._cache_lock:
            hit = self._feed_cache.get(key)
            if hit is not None and (time.monotonic() - hit[0]) < ttl:
                return hit[1]
        return None

    def _cache_set(self, key: str, val: Any) -> None:
        with self._cache_lock:
            if len(self._feed_cache) >= 16:
                oldest = sorted(self._feed_cache.items(), key=lambda kv: kv[1][0])[:6]
                for k, _ in oldest:
                    self._feed_cache.pop(k, None)
            self._feed_cache[key] = (time.monotonic(), val)

    # --- 1. Live Autocomplete Suggestions ---
    def fetch_suggestions(self, query: str, *, lang: str = "vi") -> list[str]:
        q = str(query or "").strip()
        if not q:
            return []
        try:
            with self._borrow_session() as sess:
                resp = sess.get(
                    _SUGGEST_URL,
                    params={"client": "youtube", "ds": "yt", "hl": "en" if lang == "en" else "vi", "q": q},
                    timeout=4.0,
                )
                resp.raise_for_status()
                txt = resp.text.strip()
            start = txt.find("(")
            end = txt.rfind(")")
            if start < 0 or end <= start:
                return []
            arr = json.loads(txt[start + 1 : end])
            if isinstance(arr, list) and len(arr) >= 2 and isinstance(arr[1], list):
                out: list[str] = []
                for entry in arr[1]:
                    if isinstance(entry, list) and entry and isinstance(entry[0], str):
                        val = entry[0].strip()
                        if val and val not in out:
                            out.append(val)
                return out[:10]
        except Exception:
            return []
        return []

    # --- 2. Search (Videos / Music / Playlists / Channels / Live) ---
    def search_page(
        self,
        query: str,
        *,
        filter_key: str = "all",
        lang: str = "vi",
        limit: int = 32,
    ) -> tuple[list[OnlineVideoItem], str]:
        q = str(query or "").strip()
        if not q:
            return [], ""
        cache_key = f"search_page:{lang}:{filter_key}:{q.lower()}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached[0]), str(cached[1])
        body = {**self._context(lang), "query": q}
        params = SEARCH_FILTER_PARAMS.get(filter_key, "")
        if params:
            body["params"] = urllib.parse.unquote(params)
        data = self._innertube_post("search", body)
        items = _extract_items_from_payload(
            data,
            limit=limit,
            include_playlists=(filter_key in ("all", "playlists")),
            include_channels=(filter_key in ("all", "channels")),
        )
        next_token = _extract_continuation_token(data)
        self._cache_set(cache_key, (items, next_token))
        return items, next_token

    def search(self, query: str, *, filter_key: str = "all", lang: str = "vi", limit: int = 32) -> list[OnlineVideoItem]:
        items, _tok = self.search_page(query, filter_key=filter_key, lang=lang, limit=limit)
        return items

    def fetch_continuation_items(
        self,
        continuation_token: str,
        *,
        endpoint: str = "search",
        filter_key: str = "all",
        lang: str = "vi",
        limit: int = 28,
    ) -> tuple[list[OnlineVideoItem], str]:
        """Fetch next page of items for an InnerTube search/browse continuation token."""
        tok = str(continuation_token or "").strip()
        if not tok:
            return [], ""
        ep = "browse" if str(endpoint or "").strip().lower() == "browse" else "search"
        cache_key = f"cont:{ep}:{lang}:{filter_key}:{tok[:48]}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached[0]), str(cached[1])
        data = self._innertube_post(ep, {**self._context(lang), "continuation": tok})
        items = _extract_items_from_payload(
            data,
            limit=limit,
            include_playlists=(filter_key in ("all", "playlists")),
            include_channels=(filter_key in ("all", "channels")),
        )
        next_tok = _extract_continuation_token(data)
        if next_tok == tok:
            next_tok = ""
        self._cache_set(cache_key, (items, next_tok))
        return items, next_tok

    # --- 3. Home / Topic Discovery Feed ---
    def fetch_home_page(
        self,
        topic_key: str = "all",
        *,
        lang: str = "vi",
        force_refresh: bool = False,
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
    ) -> tuple[list[OnlineVideoItem], str, str]:
        """Fetch Home/Topic discovery page with optional InnerTube (next_token, endpoint) for Load More."""
        key = str(topic_key or "all").strip().lower()
        has_ck = has_active_cookie_source(cookies_browser, cookies_file)
        cache_key = f"home_page:{lang}:{key}:{'auth' if has_ck else 'anon'}"
        if not force_refresh:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return list(cached[0]), str(cached[1]), str(cached[2])

        items: list[OnlineVideoItem] = []
        seen_ids: set[str] = set()
        next_token = ""
        cont_endpoint = "search"

        def _append_unique(batch: list[OnlineVideoItem]) -> None:
            for it in batch:
                dk = f"{it.item_type}:{it.video_id or it.playlist_id or it.channel_id}"
                if dk not in seen_ids:
                    seen_ids.add(dk)
                    items.append(it)

        if key == "music":
            try:
                data = self._innertube_post("browse", {**self._context(lang), "browseId": _MUSIC_HUB_CHANNEL_ID})
                _append_unique(_extract_items_from_payload(data, limit=28, include_playlists=True, include_channels=False))
                tok = _extract_continuation_token(data)
                if tok:
                    next_token = tok
                    cont_endpoint = "browse"
            except Exception as err:
                logger.debug("Music hub browse failed: %s", err)
            if len(items) < 12:
                s_items, s_tok = self.search_page(
                    "official music video 2026" if lang == "en" else "nhạc trẻ mới hay nhất official mv",
                    filter_key="videos",
                    lang=lang,
                    limit=24,
                )
                _append_unique(s_items)
                if not next_token and s_tok:
                    next_token = s_tok
                    cont_endpoint = "search"
        elif key == "all":
            # When user has a saved YouTube Cookie (DPAPI Vault / Firefox), auto-load their real YouTube Home feed!
            if has_ck:
                try:
                    _rec_title, rec_items = self.fetch_playlist(
                        ":ytrecommended",
                        cookies_browser=cookies_browser,
                        cookies_file=cookies_file,
                        processes=processes,
                        max_items=28,
                    )
                    _append_unique(rec_items)
                except Exception as err:
                    logger.debug("Personalized :ytrecommended feed fallback to public discovery: %s", err)
            # Blend user's local online profile recommendations + fresh Music/Discovery feed if needed!
            if len(items) < 16 and self.profile is not None:
                hist = self.profile.list_watch_history()
                if hist:
                    try:
                        seed = hist[0]
                        watch = self.fetch_watch_info(seed.video_id, lang=lang)
                        _append_unique(watch.related[:12])
                    except Exception:
                        pass
                subs = self.profile.list_subscriptions()
                for sub in subs[:2]:
                    try:
                        ch = self.fetch_channel(sub["channel_id"], tab="videos", lang=lang, limit=6)
                        _append_unique(ch.items[:4])
                    except Exception:
                        pass
            # Supplement with fresh trending music/videos if still short
            if len(items) < 16:
                try:
                    seed_q = "top trending music videos official" if lang == "en" else "nhạc trẻ thịnh hành official mv"
                    s_items, s_tok = self.search_page(seed_q, filter_key="videos", lang=lang, limit=24)
                    _append_unique(s_items)
                    if not next_token and s_tok:
                        next_token = s_tok
                        cont_endpoint = "search"
                except Exception:
                    pass
            if len(items) < 16:
                try:
                    data = self._innertube_post("browse", {**self._context(lang), "browseId": _MUSIC_HUB_CHANNEL_ID})
                    _append_unique(_extract_items_from_payload(data, limit=20, include_playlists=True, include_channels=False))
                    if not next_token:
                        tok = _extract_continuation_token(data)
                        if tok:
                            next_token = tok
                            cont_endpoint = "browse"
                except Exception:
                    pass
        else:
            chip_query = next((q for k, _vi, _en, q in TOPIC_CHIPS if k == key), "")
            if chip_query:
                flt = "live" if key == "live" else ("all" if key == "mixes" else "videos")
                s_items, s_tok = self.search_page(chip_query, filter_key=flt, lang=lang, limit=30)
                _append_unique(s_items)
                if s_tok:
                    next_token = s_tok
                    cont_endpoint = "search"

        self._cache_set(cache_key, (items, next_token, cont_endpoint))
        return items, next_token, cont_endpoint

    def fetch_home_feed(
        self,
        topic_key: str = "all",
        *,
        lang: str = "vi",
        force_refresh: bool = False,
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
    ) -> list[OnlineVideoItem]:
        items, _tok, _ep = self.fetch_home_page(
            topic_key,
            lang=lang,
            force_refresh=force_refresh,
            cookies_browser=cookies_browser,
            cookies_file=cookies_file,
            processes=processes,
        )
        return items

    # --- 4. Watch Details + Related + Auto-Mix Radio + Comment Token ---
    def fetch_watch_info(self, video_id: str, *, playlist_id: str = "", lang: str = "vi") -> OnlineWatchInfo:
        vid = str(video_id or "").strip()
        if not _RE_VIDEO_ID.match(vid):
            return OnlineWatchInfo(video_id=vid)
        cache_key = f"watch:{lang}:{vid}:{playlist_id}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        body: dict[str, Any] = {**self._context(lang), "videoId": vid}
        if playlist_id:
            body["playlistId"] = playlist_id
        data = self._innertube_post("next", body)

        info = OnlineWatchInfo(video_id=vid)
        prim_nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_nodes(data, {"videoPrimaryInfoRenderer", "videoSecondaryInfoRenderer"}, prim_nodes, limit=4)
        for kind, node in prim_nodes:
            if kind == "videoPrimaryInfoRenderer":
                info.title = _extract_text(node.get("title")).strip()
                vc = node.get("viewCount", {}).get("videoViewCountRenderer", {})
                info.views_text = _extract_text(vc.get("viewCount")) or _extract_text(vc.get("shortViewCount"))
                info.is_live = bool(vc.get("isLive", False))
                info.published_text = _extract_text(node.get("dateText")) or _extract_text(node.get("relativeDateText"))
                # Like count from segmented button
                like_nodes: list[tuple[str, dict[str, Any]]] = []
                _walk_nodes(node, {"likeButtonViewModel", "toggleButtonRenderer"}, like_nodes, limit=3)
                for _lk, lnode in like_nodes:
                    txt = _extract_text(
                        lnode.get("toggleButtonViewModel", {})
                        .get("toggleButtonViewModel", {})
                        .get("defaultButtonViewModel", {})
                        .get("buttonViewModel", {})
                        .get("title")
                    ) or _extract_text(lnode.get("defaultText"))
                    if txt:
                        info.likes_text = txt.strip()
                        break
            elif kind == "videoSecondaryInfoRenderer":
                owner = node.get("owner", {}).get("videoOwnerRenderer", {})
                info.channel_name = _extract_text(owner.get("title")).strip()
                info.channel_avatar = _best_thumb_url(owner.get("thumbnail"))
                info.subscriber_text = _extract_text(owner.get("subscriberCountText")).strip()
                info.channel_id = str(
                    owner.get("navigationEndpoint", {})
                    .get("browseEndpoint", {})
                    .get("browseId", "")
                ).strip()
                desc = _extract_text(node.get("attributedDescription")) or _extract_text(node.get("description"))
                info.description = desc.strip()

        info.chapters = parse_chapters_from_description(info.description)

        # Related videos from secondaryResults
        sec_results = (
            data.get("contents", {})
            .get("twoColumnWatchNextResults", {})
            .get("secondaryResults", {})
            .get("secondaryResults", {})
        )
        info.related = _extract_items_from_payload(sec_results, limit=25, include_playlists=True, include_channels=False)

        # Playlist / Mix panel if present
        pl_panel = (
            data.get("contents", {})
            .get("twoColumnWatchNextResults", {})
            .get("playlist", {})
            .get("playlist", {})
        )
        if isinstance(pl_panel, dict) and pl_panel.get("contents"):
            pp_nodes: list[tuple[str, dict[str, Any]]] = []
            _walk_nodes(pl_panel, {"playlistPanelVideoRenderer"}, pp_nodes, limit=50)
            for _k, pn in pp_nodes:
                item = _parse_playlist_panel_video(pn)
                if item is not None:
                    info.mix_items.append(item)

        # Comments continuation token (avoid expensive full json.dumps of engagement panels)
        for panel in data.get("engagementPanels") or []:
            if not isinstance(panel, dict):
                continue
            p_renderer = panel.get("engagementPanelSectionListRenderer", {})
            target_id = str(p_renderer.get("targetId") or "")
            panel_id = str(p_renderer.get("panelIdentifier") or "")
            sec_id = ""
            content_sec = p_renderer.get("content", {}).get("sectionListRenderer", {}).get("contents") or []
            if content_sec and isinstance(content_sec[0], dict):
                sec_id = str(content_sec[0].get("itemSectionRenderer", {}).get("sectionIdentifier") or "")
            if (
                target_id == "engagement-panel-comments-section"
                or panel_id == "comment-item-section"
                or sec_id == "comment-item-section"
            ):
                conts: list[tuple[str, dict[str, Any]]] = []
                _walk_nodes(p_renderer, {"continuationCommand"}, conts, limit=2)
                if conts and conts[0][1].get("token"):
                    info.comment_token = str(conts[0][1]["token"])
                    break

        self._cache_set(cache_key, info)
        return info

    def fetch_auto_mix(self, video_id: str, *, lang: str = "vi") -> list[OnlineVideoItem]:
        """Fetch YouTube Radio Mix (RD<videoId>) for infinite related auto-play."""
        vid = str(video_id or "").strip()
        if not _RE_VIDEO_ID.match(vid):
            return []
        try:
            info = self.fetch_watch_info(vid, playlist_id=f"RD{vid}", lang=lang)
            if info.mix_items:
                return info.mix_items
            return [x for x in info.related if x.item_type == "video"]
        except Exception:
            return []

    # --- 5. Lazy Comments Loader (with Pagination) ---
    def fetch_comments_page(
        self,
        comment_token: str,
        *,
        lang: str = "vi",
        limit: int = 25,
    ) -> tuple[list[OnlineComment], str]:
        tok = str(comment_token or "").strip()
        if not tok:
            return [], ""
        cache_key = f"comments_page:{lang}:{tok[:48]}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached[0]), str(cached[1])

        data = self._innertube_post("next", {**self._context(lang), "continuation": tok})
        nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_nodes(data, {"commentEntityPayload", "commentRenderer"}, nodes, limit=limit * 2)
        comments: list[OnlineComment] = []
        seen: set[str] = set()
        for kind, node in nodes:
            if kind == "commentEntityPayload":
                props = node.get("properties") or {}
                author = node.get("author") or {}
                toolbar = node.get("toolbar") or {}
                cid = str(props.get("commentId") or node.get("key") or "")
                text = _extract_text(props.get("content")).strip()
                if not text or cid in seen:
                    continue
                seen.add(cid)
                comments.append(OnlineComment(
                    comment_id=cid,
                    author=str(author.get("displayName") or "").strip() or "YouTube User",
                    author_channel_id=str(author.get("channelId") or "").strip(),
                    avatar_url=str(author.get("avatarThumbnailUrl") or "").strip(),
                    text=text,
                    published_text=str(props.get("publishedTime") or "").strip(),
                    likes_text=str(toolbar.get("likeCountNotliked") or "").strip(),
                    replies_text=str(toolbar.get("replyCount") or "").strip(),
                    is_creator=bool(author.get("isCreator", False)),
                ))
            else:
                cid = str(node.get("commentId") or "")
                text = _extract_text(node.get("contentText")).strip()
                if not text or cid in seen:
                    continue
                seen.add(cid)
                comments.append(OnlineComment(
                    comment_id=cid,
                    author=_extract_text(node.get("authorText")).strip() or "YouTube User",
                    avatar_url=_best_thumb_url(node.get("authorThumbnail")),
                    text=text,
                    published_text=_extract_text(node.get("publishedTimeText")).strip(),
                    likes_text=_extract_text(node.get("voteCount")).strip(),
                    is_creator=bool(node.get("authorIsChannelOwner", False)),
                ))
            if len(comments) >= limit:
                break
        next_tok = _extract_continuation_token(data, skip_button_tokens=True)
        if next_tok == tok:
            next_tok = ""
        self._cache_set(cache_key, (comments, next_tok))
        return comments, next_tok

    def fetch_comments(self, comment_token: str, *, lang: str = "vi", limit: int = 25) -> list[OnlineComment]:
        comments, _next_tok = self.fetch_comments_page(comment_token, lang=lang, limit=limit)
        return comments

    # --- 6. Channel View ---
    def fetch_channel(self, channel_id: str, *, tab: str = "videos", lang: str = "vi", limit: int = 30) -> OnlineChannelInfo:
        cid = str(channel_id or "").strip()
        if not cid:
            return OnlineChannelInfo(channel_id="", name="")
        cache_key = f"channel:{lang}:{cid}:{tab}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        tab_params = {
            "videos": "EgZ2aWRlb3PyBgQKAjoA",
            "popular": "EgZ2aWRlb3PyBgQKAjoA",
            "playlists": "EglwbGF5bGlzdHPyBgQKAkIA",
        }.get(tab, "EgZ2aWRlb3PyBgQKAjoA")

        body: dict[str, Any] = {**self._context(lang), "browseId": cid, "params": tab_params}
        data = self._innertube_post("browse", body)

        meta = data.get("metadata", {}).get("channelMetadataRenderer", {})
        name = str(meta.get("title") or "").strip()
        desc = str(meta.get("description") or "").strip()
        avatar = _best_thumb_url(meta.get("avatar"))
        vanity = str(meta.get("vanityChannelUrl") or "").strip()
        handle = vanity.rsplit("/", 1)[-1] if "/@" in vanity else ""

        # Extract subscriber count from header if present
        subs = ""
        header_nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_nodes(data.get("header") or {}, {"c4TabbedHeaderRenderer", "pageHeaderViewModel"}, header_nodes, limit=2)
        for hkind, hnode in header_nodes:
            if hkind == "c4TabbedHeaderRenderer":
                subs = _extract_text(hnode.get("subscriberCountText")).strip()
                if not name:
                    name = str(hnode.get("title") or "").strip()
                if not avatar:
                    avatar = _best_thumb_url(hnode.get("avatar"))
            elif hkind == "pageHeaderViewModel":
                if not name:
                    name = _extract_text(hnode.get("title", {}).get("dynamicTextViewModel", {}).get("text")).strip()
                mrows = hnode.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows") or []
                for mr in mrows:
                    for mp in mr.get("metadataParts") or []:
                        t = _extract_text(mp.get("text")).strip()
                        if t.startswith("@") and not handle:
                            handle = t
                        elif any(tok in t.lower() for tok in ("sub", "đăng ký")) and not subs:
                            subs = t

        items = _extract_items_from_payload(
            data,
            limit=limit,
            include_playlists=(tab == "playlists"),
            include_channels=False,
        )
        for it in items:
            if not it.channel_name and name:
                it.channel_name = name
            if not it.channel_id:
                it.channel_id = cid
            if not it.channel_avatar and avatar:
                it.channel_avatar = avatar

        result = OnlineChannelInfo(
            channel_id=cid,
            name=name or cid,
            handle=handle,
            avatar_url=avatar,
            subscriber_text=subs,
            description=desc,
            items=items,
        )
        self._cache_set(cache_key, result)
        return result

    # --- 7. Playlist Fetch via Portable yt-dlp.exe (--flat-playlist, 1 request!) ---
    def _cookie_args(self, cookies_browser: str = "", cookies_file: str = "") -> list[str]:
        c_file = str(cookies_file or "").strip()
        if c_file and c_file != COOKIE_VAULT_SENTINEL and Path(c_file).is_file():
            return ["--cookies", c_file]
        browser = normalize_cookies_browser(cookies_browser)
        if browser:
            return ["--cookies-from-browser", browser]
        return []

    @contextlib.contextmanager
    def _ephemeral_cookie_args(
        self,
        cookies_browser: str = "",
        cookies_file: str = "",
    ) -> Iterator[list[str]]:
        """Yield yt-dlp cookie CLI args; auto-persists yt-dlp's rotated cookies back into DPAPI vault before shredding."""
        c_file = str(cookies_file or "").strip()
        if c_file == COOKIE_VAULT_SENTINEL:
            if not has_cookie_vault():
                yield []
                return
            raw = read_cookie_vault_bytes()
            fd, tmp_path = tempfile.mkstemp(prefix="botube-ck-", suffix=".txt")
            try:
                try:
                    os.write(fd, raw)
                finally:
                    os.close(fd)
                yield ["--cookies", tmp_path]
            finally:
                # Non-destructively merge refreshed/rotated YouTube session cookies (e.g. __Secure-1PSIDTS) into DPAPI vault!
                try:
                    updated = Path(tmp_path).read_bytes()
                    if updated and updated != raw and has_cookie_vault():
                        merge_rotated_cookie_bytes(updated)
                except OSError:
                    pass
                secure_wipe_file(tmp_path)
            return
        yield self._cookie_args(cookies_browser, cookies_file)

    @staticmethod
    def _load_youtube_cookie_map(cookies_file: str) -> dict[str, str]:
        c_file = str(cookies_file or "").strip()
        raw_text = ""
        try:
            if c_file == COOKIE_VAULT_SENTINEL and has_cookie_vault():
                raw_text = read_cookie_vault_bytes().decode("utf-8", errors="replace")
            elif c_file and c_file != COOKIE_VAULT_SENTINEL and Path(c_file).is_file():
                raw_text = Path(c_file).read_bytes().decode("utf-8", errors="replace")
        except Exception:
            return {}
        if not raw_text:
            return {}
        now_ts = int(time.time())
        out: dict[str, str] = {}
        for r in _parse_netscape_rows(raw_text):
            dom = r["domain"].lower()
            if dom not in ("youtube.com", ".youtube.com", "www.youtube.com", ".www.youtube.com"):
                continue
            exp_s = r["expires"]
            if exp_s and exp_s.isdigit() and int(exp_s) > 0 and int(exp_s) < (now_ts - 60):
                continue
            if r["name"] and r["value"]:
                out[r["name"]] = r["value"]
        return out

    def _fetch_personal_via_sapisidhash(
        self,
        raw_target: str,
        *,
        cookies_file: str,
        lang: str = "vi",
        max_items: int = 150,
    ) -> tuple[str, list[OnlineVideoItem]] | None:
        """Fast (~0.25s) zero-subprocess authenticated InnerTube /browse with automatic Set-Cookie rotation!"""
        ck_map = self._load_youtube_cookie_map(cookies_file)
        auth_hdr = build_sapisidhash_header(ck_map)
        if not auth_hdr:
            return None

        t_low = raw_target.strip().lower()
        if t_low == ":ytrecommended":
            browse_ids = ["FEwhat_to_watch"]
            default_title = "Recommended"
            inc_pl = False
        elif t_low == ":ytfav":
            browse_ids = ["FEliked_videos", "VLLL"]
            default_title = "Liked videos"
            inc_pl = False
        elif t_low == ":ytwatchlater":
            browse_ids = ["VLWL"]
            default_title = "Watch later"
            inc_pl = False
        elif "/feed/playlists" in t_low:
            browse_ids = ["FEplaylist_aggregation", "FElibrary"]
            default_title = "Playlists"
            inc_pl = True
        else:
            return None

        import requests as _requests

        cookie_header = "; ".join(f"{k}={v}" for k, v in ck_map.items())
        req_headers = {
            "User-Agent": _USER_AGENT,
            "Origin": "https://www.youtube.com",
            "Referer": "https://www.youtube.com/",
            "X-Origin": "https://www.youtube.com",
            "X-Goog-AuthUser": "0",
            "Authorization": auth_hdr,
            "Cookie": cookie_header,
            "Accept-Language": "en-US,en;q=0.9" if str(lang).lower().startswith("en") else "vi-VN,vi;q=0.9,en-US;q=0.8",
        }

        for bid in browse_ids:
            try:
                self._pace()
                resp = _requests.post(
                    f"{_INNERTUBE_BASE}/browse?prettyPrint=false",
                    headers=req_headers,
                    json={**self._context(lang), "browseId": bid},
                    timeout=9.0,
                )
                try:
                    # Persist any rotated Set-Cookie (e.g. __Secure-1PSIDTS / SIDCC) right back into DPAPI Vault!
                    if resp.cookies and str(cookies_file).strip() == COOKIE_VAULT_SENTINEL:
                        rot_lines = ["# Netscape HTTP Cookie File"]
                        for ck in resp.cookies:
                            if ck.name and ck.value:
                                dom = ck.domain or ".youtube.com"
                                sub = "TRUE" if dom.startswith(".") else "FALSE"
                                sec = "TRUE" if ck.secure else "FALSE"
                                exp = str(int(ck.expires)) if getattr(ck, "expires", None) else "0"
                                rot_lines.append(f"#HttpOnly_{dom}\t{sub}\t{ck.path or '/'}\t{sec}\t{exp}\t{ck.name}\t{ck.value}")
                        if len(rot_lines) > 1:
                            merge_rotated_cookie_bytes(("\n".join(rot_lines) + "\n").encode("utf-8"))

                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                finally:
                    try:
                        resp.close()
                    except Exception:
                        pass
                if not isinstance(data, dict):
                    continue
                # Verify response is genuinely logged in (reject logged_out=1 guest fallback!)
                logged_out = False
                for stp in (data.get("responseContext") or {}).get("serviceTrackingParams") or []:
                    for prm in (stp.get("params") if isinstance(stp, dict) else None) or []:
                        if isinstance(prm, dict) and prm.get("key") == "logged_out" and str(prm.get("value")) == "1":
                            logged_out = True
                            break
                if logged_out:
                    return None

                items = _extract_items_from_payload(
                    data,
                    limit=max(1, int(max_items)),
                    include_playlists=inc_pl,
                    include_channels=False,
                )
                if inc_pl:
                    items = [it for it in items if it.item_type == "playlist" and it.playlist_id]
                if items:
                    hdr = (
                        (data.get("header") or {}).get("playlistHeaderRenderer")
                        or (data.get("metadata") or {}).get("playlistMetadataRenderer")
                        or {}
                    )
                    title = _extract_text(hdr.get("title")) or str(hdr.get("title") or "").strip() or default_title
                    return (title, items)
            except Exception as err:
                logger.debug("Direct SAPISIDHASH browse (%s) fallback: %s", bid, err)
        return None

    def _fetch_playlist_via_innertube(
        self,
        playlist_id: str,
        *,
        lang: str = "vi",
        max_items: int = 150,
    ) -> tuple[str, list[OnlineVideoItem]]:
        """Fast (~1s) public/unlisted YouTube playlist fetch via InnerTube /browse (zero cookies, zero 401!)."""
        pid = str(playlist_id or "").strip()
        if not pid or pid.upper() in ("LL", "WL"):
            return ("", [])
        browse_id = pid if pid.startswith("VL") else f"VL{pid}"
        try:
            data = self._innertube_post("browse", {**self._context(lang), "browseId": browse_id}, timeout=12.0)
            items = _extract_items_from_payload(
                data,
                limit=max(1, int(max_items)),
                include_playlists=False,
                include_channels=False,
            )
            if not items:
                return ("", [])
            for it in items:
                it.playlist_id = pid
            hdr = (
                (data.get("header") or {}).get("playlistHeaderRenderer")
                or (data.get("metadata") or {}).get("playlistMetadataRenderer")
                or {}
            )
            title = _extract_text(hdr.get("title")) or str(hdr.get("title") or "").strip() or "YouTube Playlist"
            return (title, items)
        except Exception as err:
            logger.debug("InnerTube playlist browse failed for %s: %s", pid, err)
            return ("", [])

    def fetch_playlist(
        self,
        playlist_url_or_id: str,
        *,
        seed_video_id: str = "",
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
        max_items: int = 150,
    ) -> tuple[str, list[OnlineVideoItem]]:
        raw = str(playlist_url_or_id or "").strip()
        if not raw:
            return ("", [])

        # Extract playlist ID & optional seed videoId from URL if pasted
        pl_id = raw
        vid_hint = str(seed_video_id or "").strip()
        if raw.startswith(("http://", "https://")):
            parsed = parse_youtube_input(raw)
            if parsed:
                pl_id = parsed.get("playlist_id") or raw
                if not vid_hint:
                    vid_hint = parsed.get("video_id", "")

        # Normalize personal YouTube special playlists (LL = Liked Videos, WL = Watch Later)
        is_personal = (
            raw.startswith(":")
            or pl_id.upper() in ("LL", "WL")
            or "/feed/playlists" in raw.lower()
            or "/feed/library" in raw.lower()
        )
        if pl_id.upper() == "LL":
            raw = ":ytfav"
        elif pl_id.upper() == "WL":
            raw = ":ytwatchlater"

        # Dynamic YouTube Mixes (RD..., RDEM..., RDCLAK..., UL...) are served via InnerTube /next!
        if pl_id.startswith(("RD", "UL")) and not is_personal:
            mix_title, mix_items = self._fetch_mix_via_innertube(pl_id, seed_video_id=vid_hint)
            if mix_items:
                return mix_title, mix_items

        # Fast-path (~1s): public/unlisted YouTube playlists via InnerTube /browse (immune to Chrome cookie 401/DPAPI!)
        if not is_personal and re.match(r"^[A-Za-z0-9_-]{10,64}$", pl_id):
            it_title, it_items = self._fetch_playlist_via_innertube(pl_id, max_items=max_items)
            if it_items:
                return it_title, it_items

        # Fast-path (~0.25s, zero subprocess!): authenticated personal feeds via SAPISIDHASH when Cookie Vault / file is active!
        if is_personal and str(cookies_file or "").strip():
            sapi_res = self._fetch_personal_via_sapisidhash(
                raw,
                cookies_file=cookies_file,
                max_items=max_items,
            )
            if sapi_res is not None:
                return sapi_res

        if raw.startswith(("http://", "https://", ":")):
            target = raw
        else:
            target = f"https://www.youtube.com/playlist?list={raw}"

        ytdlp = resolve_ytdlp_executable()
        if not ytdlp.is_file():
            raise FileNotFoundError(f"Không tìm thấy yt-dlp.exe tại {ytdlp}")

        if is_personal and not has_active_cookie_source(cookies_browser, cookies_file):
            raise RuntimeError(
                "Cần kết nối Cookie tài khoản YouTube để đọc Danh sách đã thích / Xem sau / Playlist riêng tư. "
                "Hãy bấm “Tài khoản” ở góc trên và xem hướng dẫn lấy cookies.txt (30 giây) hoặc chọn Firefox."
            )

        def _run_ytdlp_pl(use_cookies: list[str]) -> tuple[int, str, str]:
            cmd = [
                str(ytdlp),
                "--flat-playlist",
                "--no-warnings",
                "--skip-download",
                "--playlist-end",
                str(max(1, int(max_items))),
                "-J",
                *use_cookies,
                "--",
                target,
            ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            if processes is not None:
                processes.track(proc)
            try:
                out, err = proc.communicate(timeout=35)
                return proc.returncode, out, err
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                raise TimeoutError("Hết thời gian tải danh sách phát YouTube.")
            finally:
                if processes is not None:
                    processes.release(proc)

        with self._ephemeral_cookie_args(cookies_browser, cookies_file) as cookie_args:
            rc, stdout, stderr = _run_ytdlp_pl(cookie_args)
            # If Cookie Vault / file expired (401) AND user also configured a browser (e.g. Firefox), fallback automatically!
            if (rc != 0 or not stdout.strip()) and str(cookies_file or "").strip():
                alt_br = normalize_cookies_browser(cookies_browser)
                if alt_br:
                    rc_b, out_b, err_b = _run_ytdlp_pl(["--cookies-from-browser", alt_br])
                    if rc_b == 0 and out_b.strip():
                        rc, stdout, stderr = rc_b, out_b, err_b
            # If a public playlist failed solely because saved Chrome/Edge cookies were locked or expired (401), retry anonymously!
            if (rc != 0 or not stdout.strip()) and cookie_args and not is_personal:
                rc2, stdout2, stderr2 = _run_ytdlp_pl([])
                if rc2 == 0 and stdout2.strip():
                    rc, stdout, stderr = rc2, stdout2, stderr2

        if rc != 0 or not stdout.strip():
            # Fallback to InnerTube Mix/Browse when YouTube rejects playlist tab scraping
            if not is_personal:
                mix_title, mix_items = self._fetch_mix_via_innertube(pl_id, seed_video_id=vid_hint)
                if mix_items:
                    return mix_title, mix_items
            low = (stderr or "").lower()
            if "401" in low or "unauthorized" in low or "login" in low or "private" in low:
                raise RuntimeError(
                    "Phiên Cookie YouTube chưa hợp lệ hoặc đã hết hạn (HTTP 401). "
                    "Hãy mở mục “Tài khoản” để xuất tệp cookies.txt mới (Chrome/Edge) hoặc dùng Firefox!"
                )
            if "could not copy chrome cookie database" in low or "dpapi" in low:
                raise RuntimeError(
                    "Chrome/Edge đang khóa tệp Cookie khi mở. Hãy mở “Tài khoản” và dùng tệp cookies.txt hoặc chọn Firefox."
                )
            msg = (stderr or "").strip().splitlines()
            tail = msg[-1] if msg else f"yt-dlp exit {rc}"
            raise RuntimeError(tail)

        data = json.loads(stdout)
        title = str(data.get("title") or "YouTube Playlist").strip()
        pl_id_out = str(data.get("id") or "").strip()
        video_pl_id = "" if pl_id_out.lower() in ("recommended", "subscriptions", "history", "playlists", "ytrecommended", "ytsubs", "ythistory") else pl_id_out
        entries = data.get("entries") or []
        items: list[OnlineVideoItem] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            vid = str(e.get("id") or "").strip()
            e_url = str(e.get("url") or e.get("webpage_url") or "").strip()
            if _RE_VIDEO_ID.match(vid):
                dur_s = int(e.get("duration") or 0)
                items.append(OnlineVideoItem(
                    video_id=vid,
                    title=str(e.get("title") or vid).strip(),
                    channel_name=str(e.get("channel") or e.get("uploader") or "").strip(),
                    channel_id=str(e.get("channel_id") or "").strip(),
                    thumbnail_url=_best_thumb_url(e.get("thumbnails"), vid),
                    duration_text=format_seconds_mmss(dur_s) if dur_s > 0 else "",
                    duration_sec=dur_s,
                    playlist_id=video_pl_id,
                    item_type="video",
                ))
            elif "list=" in e_url or vid.startswith(("PL", "OLAK", "RD", "UU", "LL", "WL")):
                # Support /feed/playlists entries so clicking opens the playlist!
                parsed_e = parse_youtube_input(e_url) if e_url else None
                sub_pid = (parsed_e or {}).get("playlist_id") or vid
                if sub_pid:
                    items.append(OnlineVideoItem(
                        video_id="",
                        title=str(e.get("title") or sub_pid).strip(),
                        channel_name=str(e.get("channel") or e.get("uploader") or "Playlist").strip(),
                        thumbnail_url=_best_thumb_url(e.get("thumbnails")),
                        playlist_id=sub_pid,
                        item_type="playlist",
                    ))
        return title, items

    def _fetch_mix_via_innertube(self, playlist_id: str, *, seed_video_id: str = "", lang: str = "vi") -> tuple[str, list[OnlineVideoItem]]:
        """Resolve dynamic YouTube Mix playlists (RD..., RDEM...) cleanly via InnerTube /next."""
        try:
            body: dict[str, Any] = {**self._context(lang), "playlistId": playlist_id}
            if _RE_VIDEO_ID.match(seed_video_id):
                body["videoId"] = seed_video_id
            data = self._innertube_post("next", body, timeout=10.0)
            pl_panel = (
                data.get("contents", {})
                .get("twoColumnWatchNextResults", {})
                .get("playlist", {})
                .get("playlist", {})
            )
            title = str(pl_panel.get("title") or "YouTube Mix").strip() if isinstance(pl_panel, dict) else "YouTube Mix"
            pp_nodes: list[tuple[str, dict[str, Any]]] = []
            _walk_nodes(pl_panel if isinstance(pl_panel, dict) else data, {"playlistPanelVideoRenderer"}, pp_nodes, limit=60)
            items: list[OnlineVideoItem] = []
            seen: set[str] = set()
            for _k, pn in pp_nodes:
                it = _parse_playlist_panel_video(pn)
                if it is not None and it.video_id not in seen:
                    seen.add(it.video_id)
                    it.playlist_id = playlist_id
                    items.append(it)
            if items:
                return title, items
        except Exception as err:
            logger.debug("InnerTube mix fetch failed for %s: %s", playlist_id, err)
        return ("", [])

    # --- 8. Fast Direct Stream + Subtitles Resolver (0.14s InnerTube VISIONOS 1.02 + yt-dlp.exe Fallback) ---
    def _ensure_visitor_session(self, seed_vid: str = "5d0lbdl58ME", *, force_refresh: bool = False) -> str:
        """Warm YouTube session cookies & visitorData ONCE per 20 min so VISIONOS 1.02 resolves in 0.14s with zero 403."""
        now = time.monotonic()
        if not force_refresh and self._visitor_data and (now - self._visitor_mono) < self._VISITOR_TTL_SEC:
            return self._visitor_data
        with self._visitor_lock:
            now = time.monotonic()
            if not force_refresh and self._visitor_data and (now - self._visitor_mono) < self._VISITOR_TTL_SEC:
                return self._visitor_data
            try:
                vid = seed_vid if _RE_VIDEO_ID.match(str(seed_vid or "")) else "5d0lbdl58ME"
                with self._borrow_session() as sess:
                    resp = sess.get(
                        f"https://www.youtube.com/watch?v={vid}&bpctr=9999999999&has_verified=1",
                        headers={"Cookie": "PREF=hl=en&tz=UTC; SOCS=CAI"},
                        timeout=7.0,
                    )
                    if resp.status_code == 200:
                        m = re.search(r'"visitorData"\s*:\s*"([^"]+)"', resp.text)
                        if m and m.group(1):
                            self._visitor_data = m.group(1)
                            self._visitor_mono = time.monotonic()
                            return self._visitor_data
            except Exception as err:
                logger.debug("YouTube visitor session warm-up failed: %s", err)
        return self._visitor_data

    def get_cached_stream(self, video_id: str) -> ResolvedStream | None:
        """Fast O(1) lock-protected cache lookup so pre-resolved/revisited videos start with 0ms thread latency."""
        vid = str(video_id or "").strip()
        if not vid:
            return None
        with self._cache_lock:
            cached = self._stream_cache.get(vid)
            if cached is not None and (time.monotonic() - cached.resolved_at_mono) < self._STREAM_CACHE_TTL_SEC:
                return cached
        return None

    def invalidate_cached_stream(self, video_id: str) -> None:
        """Evict a stale/rejected stream URL immediately on HTTP 403 or ResourceError recovery."""
        vid = str(video_id or "").strip()
        if not vid:
            return
        with self._cache_lock:
            self._stream_cache.pop(vid, None)

    def _resolve_stream_innertube_visionos(self, vid: str) -> ResolvedStream | None:
        """Ultra-fast (~0.14s) InnerTube VISIONOS 1.02 direct stream resolver (zero 403 in FFmpeg & QMediaPlayer!)."""
        vis_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15"
        )
        try:
            for attempt in range(2):
                visitor_id = self._ensure_visitor_session(vid, force_refresh=(attempt == 1))
                if not visitor_id:
                    return None
                with self._borrow_session() as sess:
                    resp = sess.post(
                        f"{_INNERTUBE_BASE}/player?prettyPrint=false",
                        headers={
                            "User-Agent": vis_ua,
                            "Origin": "https://www.youtube.com",
                            "X-Youtube-Client-Name": "101",
                            "X-Youtube-Client-Version": "1.02",
                            "X-Goog-Visitor-Id": visitor_id,
                        },
                        json={
                            "context": {
                                "client": {
                                    "clientName": "VISIONOS",
                                    "clientVersion": "1.02",
                                    "deviceMake": "Apple",
                                    "deviceModel": "RealityDevice17,1",
                                    "userAgent": vis_ua,
                                    "osName": "visionOS",
                                    "osVersion": "26.5.23O471",
                                    "hl": "vi",
                                    "gl": "VN",
                                }
                            },
                            "videoId": vid,
                            "contentCheckOk": True,
                            "racyCheckOk": True,
                        },
                        timeout=6.0,
                    )
                if resp.status_code != 200:
                    continue
                data = resp.json()
                status_str = (data.get("playabilityStatus") or {}).get("status")
                if status_str != "OK":
                    if attempt == 0:
                        continue
                    return None
                sd = data.get("streamingData") or {}
                adaptive = sd.get("adaptiveFormats") or []
                muxed = sd.get("formats") or []
                if not any(f.get("url") for f in adaptive):
                    return None

                vd = data.get("videoDetails") or {}
                norm_formats: list[dict[str, Any]] = []
                for raw_f in list(adaptive) + list(muxed):
                    url = str(raw_f.get("url") or "").strip()
                    if not url:
                        continue
                    mime = str(raw_f.get("mimeType") or "")
                    codec_m = re.search(r'codecs="([^"]+)"', mime)
                    codecs_str = codec_m.group(1) if codec_m else ""
                    is_audio = mime.startswith("audio/")
                    is_video = mime.startswith("video/")
                    ext = "webm" if "webm" in mime else ("mp4" if "mp4" in mime else "m4a")
                    acodec = "none"
                    vcodec = "none"
                    if is_audio:
                        acodec = codecs_str or "opus"
                    elif is_video:
                        if "," in codecs_str:
                            vcodec, acodec = [c.strip() for c in codecs_str.split(",", 1)]
                        else:
                            vcodec = codecs_str or "avc1"
                    norm_formats.append({
                        "url": url,
                        "ext": ext,
                        "protocol": "https",
                        "width": int(raw_f.get("width") or 0),
                        "height": int(raw_f.get("height") or 0),
                        "fps": float(raw_f.get("fps") or 30),
                        "vcodec": vcodec,
                        "acodec": acodec,
                        "abr": float(raw_f.get("averageBitrate") or raw_f.get("bitrate") or 0) / 1000.0 if is_audio else 0.0,
                        "tbr": float(raw_f.get("averageBitrate") or raw_f.get("bitrate") or 0) / 1000.0,
                        "asr": int(raw_f.get("audioSampleRate") or 48000),
                        "http_headers": {"User-Agent": vis_ua},
                    })

                subs_map: dict[str, list[dict[str, Any]]] = {}
                auto_map: dict[str, list[dict[str, Any]]] = {}
                cap_tracks = (
                    (data.get("captions") or {})
                    .get("playerCaptionsTracklistRenderer", {})
                    .get("captionTracks")
                    or []
                )
                for ct in cap_tracks:
                    if not isinstance(ct, dict) or not ct.get("baseUrl"):
                        continue
                    lc = str(ct.get("languageCode") or "").strip()
                    if not lc:
                        continue
                    base_url = str(ct["baseUrl"])
                    name = _extract_text(ct.get("name")) or lc
                    is_asr = str(ct.get("kind") or "").lower() == "asr"
                    target_map = auto_map if is_asr else subs_map
                    target_map.setdefault(lc, []).append({
                        "ext": "json3",
                        "url": _set_url_query_param(base_url, "fmt", "json3"),
                        "name": name,
                    })

                info_like = {
                    "title": str(vd.get("title") or vid),
                    "channel": str(vd.get("author") or ""),
                    "channel_id": str(vd.get("channelId") or ""),
                    "duration": float(vd.get("lengthSeconds") or 0.0),
                    "thumbnail": _best_thumb_url(vd.get("thumbnail"), vid),
                    "description": str(vd.get("shortDescription") or ""),
                    "is_live": bool(vd.get("isLiveContent") and float(vd.get("lengthSeconds") or 0) == 0),
                    "formats": norm_formats,
                    "subtitles": subs_map,
                    "automatic_captions": auto_map,
                    "http_headers": {"User-Agent": vis_ua},
                }
                resolved = self._build_resolved_stream(vid, info_like)
                if resolved.audio_url and (resolved.video_streams or resolved.progressive_url):
                    return resolved
        except Exception as err:
            logger.debug("InnerTube VISIONOS fast-path fallback to yt-dlp for %s: %s", vid, err)
        return None

    def resolve_stream(
        self,
        video_id: str,
        *,
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
        force_refresh: bool = False,
        prefer_ytdlp: bool = False,
    ) -> ResolvedStream:
        vid = str(video_id or "").strip()
        if not _RE_VIDEO_ID.match(vid):
            raise ValueError(f"Video ID không hợp lệ: {vid}")

        if not force_refresh:
            with self._cache_lock:
                cached = self._stream_cache.get(vid)
                if cached is not None and (time.monotonic() - cached.resolved_at_mono) < self._STREAM_CACHE_TTL_SEC:
                    return cached

        # Fast-path (~0.14s): ALWAYS try InnerTube VISIONOS 1.02 first (even when cookies are saved for Liked/Private playlists!
        # Public videos inside Liked/Watch Later resolve in ~0.14s without hitting yt-dlp's cookie format/PO-token restriction.)
        if not prefer_ytdlp:
            fast = self._resolve_stream_innertube_visionos(vid)
            if fast is not None:
                with self._cache_lock:
                    if len(self._stream_cache) > 40:
                        oldest = sorted(self._stream_cache.items(), key=lambda kv: kv[1].resolved_at_mono)[:10]
                        for k, _ in oldest:
                            self._stream_cache.pop(k, None)
                    self._stream_cache[vid] = fast
                return fast

        ytdlp = resolve_ytdlp_executable()
        if not ytdlp.is_file():
            raise FileNotFoundError(f"Không tìm thấy yt-dlp.exe tại {ytdlp}")

        url = f"https://www.youtube.com/watch?v={vid}"

        def _run_ytdlp_stream(use_cookies: list[str]) -> tuple[int, str, str]:
            cmd = [
                str(ytdlp),
                "--no-playlist",
                "--no-warnings",
                "--skip-download",
                "--ignore-no-formats-error",
                "-J",
                *use_cookies,
                "--",
                url,
            ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            if processes is not None:
                processes.track(proc)
            try:
                out, err = proc.communicate(timeout=30)
                return proc.returncode, out, err
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                raise TimeoutError("Hết thời gian kết nối luồng YouTube.")
            finally:
                if processes is not None:
                    processes.release(proc)

        with self._ephemeral_cookie_args(cookies_browser, cookies_file) as cookie_args:
            used_cookies = bool(cookie_args)
            rc, stdout, stderr = _run_ytdlp_stream(cookie_args)
            # If cookie-authenticated yt-dlp hit YouTube's PO-token / format restriction, retry anonymously!
            if (rc != 0 or not stdout.strip()) and used_cookies:
                rc2, stdout2, stderr2 = _run_ytdlp_stream([])
                if rc2 == 0 and stdout2.strip():
                    rc, stdout, stderr = rc2, stdout2, stderr2

        if rc != 0 or not stdout.strip():
            msg = (stderr or "").strip().splitlines()
            tail = msg[-1] if msg else f"yt-dlp exit {rc}"
            raise RuntimeError(tail)

        info = json.loads(stdout)
        resolved = self._build_resolved_stream(vid, info)
        if not resolved.audio_url and not resolved.progressive_url and used_cookies:
            # Cookie response returned empty playable formats -> retry anonymous yt-dlp!
            rc2, stdout2, _stderr2 = _run_ytdlp_stream([])
            if rc2 == 0 and stdout2.strip():
                resolved2 = self._build_resolved_stream(vid, json.loads(stdout2))
                if resolved2.audio_url or resolved2.progressive_url:
                    resolved = resolved2
        with self._cache_lock:
            if len(self._stream_cache) >= 40:
                oldest = sorted(self._stream_cache.items(), key=lambda kv: kv[1].resolved_at_mono)[:10]
                for k, _ in oldest:
                    self._stream_cache.pop(k, None)
            self._stream_cache[vid] = resolved
        return resolved

    @staticmethod
    def _build_resolved_stream(vid: str, info: dict[str, Any]) -> ResolvedStream:
        formats = info.get("formats") or []
        audio_only: list[dict[str, Any]] = []
        video_only: list[dict[str, Any]] = []
        progressive: list[dict[str, Any]] = []

        for f in formats:
            if not isinstance(f, dict):
                continue
            f_url = str(f.get("url") or "").strip()
            if not f_url or f.get("protocol") in ("mhtml", "storyboard"):
                continue
            ac = str(f.get("acodec") or "none")
            vc = str(f.get("vcodec") or "none")
            has_a = ac not in ("none", "")
            has_v = vc not in ("none", "")
            if has_a and not has_v:
                audio_only.append(f)
            elif has_v and not has_a:
                video_only.append(f)
            elif has_v and has_a:
                progressive.append(f)

        # Pick best Hi-Fi Audio stream (prefer Opus 48kHz highest bitrate, then AAC M4A)
        def _audio_rank(f: dict[str, Any]) -> tuple[int, int, float, int]:
            ac = str(f.get("acodec") or "").lower()
            proto = str(f.get("protocol") or "").lower()
            is_https = 1 if proto in ("https", "http") else 0
            is_opus = 2 if "opus" in ac else (1 if ("mp4a" in ac or "aac" in ac) else 0)
            abr = float(f.get("abr") or f.get("tbr") or 0.0)
            asr = int(f.get("asr") or 0)
            return (is_https, is_opus, abr, asr)

        best_audio = max(audio_only, key=_audio_rank) if audio_only else (
            max(progressive, key=lambda f: float(f.get("abr") or f.get("tbr") or 0.0)) if progressive else None
        )

        # Pick highest-bitrate HTTPS M4A/AAC audio (MP4 sidx fast-seek in ~0.25s for native Qt Direct playback!)
        m4a_cands = [
            f for f in audio_only
            if str(f.get("protocol") or "").lower() in ("https", "http")
            and (
                str(f.get("ext") or "").lower() in ("m4a", "mp4")
                or "mp4a" in str(f.get("acodec") or "").lower()
                or "aac" in str(f.get("acodec") or "").lower()
            )
        ]
        best_m4a = max(
            m4a_cands,
            key=lambda f: (float(f.get("abr") or f.get("tbr") or 0.0), int(f.get("asr") or 0)),
        ) if m4a_cands else None

        # Best progressive fallback (e.g. 720p/360p MP4 with muxed audio)
        best_prog = None
        if progressive:
            best_prog = max(
                progressive,
                key=lambda f: (
                    1 if str(f.get("protocol") or "").lower() in ("https", "http") else 0,
                    int(f.get("height") or 0),
                    float(f.get("tbr") or 0.0),
                ),
            )

        # Bucket video streams by standard YouTube resolutions, supporting both 16:9 AND
        # CinemaScope 21:9 MVs (e.g., 1920x776 -> 1080p, 3840x1550 -> 2160p) and vertical Shorts.
        buckets: dict[str, dict[str, Any]] = {}
        target_heights = (2160, 1440, 1080, 720, 480, 360)
        all_video = video_only + progressive

        def _effective_resolution(f: dict[str, Any]) -> int:
            w = int(f.get("width") or 0)
            h = int(f.get("height") or 0)
            if w <= 0 and h <= 0:
                return 0
            if w >= h:
                return max(h, int(round(w * 9.0 / 16.0)))
            return min(w, h) if w > 0 else h

        def _video_rank(f: dict[str, Any]) -> tuple[int, int, float, float]:
            vc = str(f.get("vcodec") or "").lower()
            ext = str(f.get("ext") or "").lower()
            proto = str(f.get("protocol") or "").lower()
            is_https = 1 if proto in ("https", "http") else 0
            # H.264 in MP4 decodes natively on 100% of Windows GPUs via QtMultimedia WMF/FFmpeg!
            codec_score = 3 if ("avc" in vc or "h264" in vc) and ext == "mp4" else (
                2 if "vp9" in vc else (1 if "av01" in vc else 0)
            )
            fps = float(f.get("fps") or 30.0)
            tbr = float(f.get("vbr") or f.get("tbr") or 0.0)
            return (is_https, codec_score, fps, tbr)

        for target_h in target_heights:
            tol = max(50, int(target_h * 0.12))
            cands = [
                f for f in all_video
                if abs(_effective_resolution(f) - target_h) <= tol
                and str(f.get("protocol") or "").lower() in ("https", "http", "m3u8_native", "m3u8")
            ]
            if not cands:
                continue
            pick = max(cands, key=_video_rank)
            label = f"{target_h}p"
            buckets[label] = {
                "url": str(pick.get("url") or ""),
                "height": int(pick.get("height") or target_h),
                "width": int(pick.get("width") or 0),
                "fps": int(round(float(pick.get("fps") or 30))),
                "vcodec": str(pick.get("vcodec") or ""),
                "ext": str(pick.get("ext") or ""),
                "progressive": str(pick.get("acodec") or "none") not in ("none", ""),
                "headers": dict(pick.get("http_headers") or {}),
            }

        # Chapters
        chapters: list[OnlineChapter] = []
        raw_ch = info.get("chapters") or []
        for ch in raw_ch:
            if isinstance(ch, dict):
                chapters.append(OnlineChapter(
                    title=str(ch.get("title") or "").strip(),
                    start_sec=float(ch.get("start_time") or 0.0),
                    end_sec=float(ch.get("end_time") or 0.0),
                ))
        if not chapters and info.get("description"):
            chapters = parse_chapters_from_description(str(info.get("description")), float(info.get("duration") or 0.0))

        # Subtitles (prefer human subtitles, then curated auto-captions)
        sub_tracks: list[OnlineSubtitleTrack] = []
        priority_langs = ("vi", "en", "en-US", "en-GB", "ja", "ko", "zh-Hans", "zh-Hant", "zh", "fr", "de", "es")

        def _collect_subs(sub_dict: dict[str, Any], is_auto: bool) -> None:
            if not isinstance(sub_dict, dict):
                return
            ordered_keys = [k for k in priority_langs if k in sub_dict] + [
                k for k in sub_dict.keys() if k not in priority_langs
            ]
            seen_codes = {t.lang_code for t in sub_tracks}
            for lang_code in ordered_keys:
                if is_auto and lang_code not in priority_langs and len(sub_tracks) >= 16:
                    continue
                if lang_code in seen_codes:
                    continue
                entries = sub_dict.get(lang_code)
                if not isinstance(entries, list):
                    continue
                chosen = None
                for pref_ext in ("json3", "vtt", "srv3"):
                    chosen = next((e for e in entries if isinstance(e, dict) and e.get("ext") == pref_ext and e.get("url")), None)
                    if chosen:
                        break
                if chosen:
                    name = str(chosen.get("name") or lang_code).strip()
                    name = re.sub(r"\s*\((?:được tạo tự động|auto-generated)\)", " (Auto)", name, flags=re.IGNORECASE)
                    if is_auto and "(auto)" not in name.lower() and "auto" not in name.lower():
                        name = f"{name} (Auto)"
                    sub_tracks.append(OnlineSubtitleTrack(
                        lang_code=str(lang_code),
                        label=name,
                        url=str(chosen["url"]),
                        ext=str(chosen.get("ext") or "vtt"),
                        is_auto=is_auto,
                    ))
                    seen_codes.add(lang_code)

        _collect_subs(info.get("subtitles") or {}, is_auto=False)
        _collect_subs(info.get("automatic_captions") or {}, is_auto=True)

        headers = dict((best_audio or best_prog or {}).get("http_headers") or info.get("http_headers") or {})
        if "User-Agent" not in headers:
            headers["User-Agent"] = _USER_AGENT

        return ResolvedStream(
            video_id=vid,
            title=str(info.get("title") or vid).strip(),
            channel_name=str(info.get("channel") or info.get("uploader") or "").strip(),
            channel_id=str(info.get("channel_id") or "").strip(),
            duration_sec=float(info.get("duration") or 0.0),
            thumbnail_url=str(info.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
            audio_url=str((best_audio or {}).get("url") or (best_prog or {}).get("url") or info.get("url") or ""),
            audio_m4a_url=str((best_m4a or {}).get("url") or ""),
            audio_codec=str((best_audio or {}).get("acodec") or ""),
            audio_abr=float((best_audio or {}).get("abr") or (best_audio or {}).get("tbr") or 0.0),
            audio_sr=int((best_audio or {}).get("asr") or 48000),
            video_streams=buckets,
            progressive_url=str((best_prog or {}).get("url") or ""),
            http_headers=headers,
            chapters=chapters,
            subtitles=sub_tracks,
            resolved_at_mono=time.monotonic(),
            is_live=bool(info.get("is_live", False)),
        )

    # --- 9. Fetch & Parse YouTube Subtitle/CC Track ---
    def fetch_subtitle_cues(self, track: OnlineSubtitleTrack) -> list[OnlineSubtitleCue]:
        if not track or not track.url:
            return []
        cache_key = f"sub:{track.lang_code}:{track.url[:100]}"
        cached = self._cache_get(cache_key, ttl=900.0)
        if cached is not None:
            return list(cached)

        def _parse_any(payload_text: str, ext_hint: str) -> list[OnlineSubtitleCue]:
            stripped = str(payload_text or "").lstrip()
            if not stripped:
                return []
            if ext_hint == "json3" or stripped.startswith("{"):
                parsed = parse_json3_subtitles(stripped)
                if parsed:
                    return parsed
            if stripped.startswith("<"):
                parsed = parse_xml_subtitles(stripped)
                if parsed:
                    return parsed
            return parse_vtt_subtitles(stripped)

        attempts: list[tuple[str, str]] = [(track.url, str(track.ext or ""))]
        if "timedtext" in track.url.lower() or "fmt=" in track.url.lower():
            vtt_url = _set_url_query_param(track.url, "fmt", "vtt")
            srv3_url = _set_url_query_param(track.url, "fmt", "srv3")
            if vtt_url != track.url:
                attempts.append((vtt_url, "vtt"))
            if srv3_url != track.url:
                attempts.append((srv3_url, "srv3"))

        cues: list[OnlineSubtitleCue] = []
        last_err: Exception | None = None
        with self._borrow_session() as sess:
            for url_try, ext_hint in attempts:
                try:
                    resp = sess.get(url_try, timeout=10.0)
                    resp.raise_for_status()
                    cues = _parse_any(resp.text, ext_hint)
                    if cues:
                        break
                except Exception as err:
                    last_err = err
                    continue
        if not cues and last_err is not None:
            raise last_err
        if cues:
            self._cache_set(cache_key, cues)
        return cues

    # --- 10. Verify Read-Only Browser / Cookie Account Connection ---
    def verify_cookie_connection(
        self,
        *,
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
    ) -> tuple[bool, str, int]:
        """Test read-only cookie access to Liked Videos (:ytfav) and return (ok, message, count)."""
        if not has_active_cookie_source(cookies_browser, cookies_file):
            return (False, "Chưa chọn trình duyệt hoặc chưa nạp cookies.txt vào Két mã hóa.", 0)
        try:
            title, items = self.fetch_playlist(
                ":ytfav",
                cookies_browser=cookies_browser,
                cookies_file=cookies_file,
                processes=processes,
                max_items=5,
            )
            return (True, title or "Liked Videos", len(items))
        except Exception as err:
            raw = str(err)
            low = raw.lower()
            if "could not copy chrome cookie database" in low or "dpapi" in low or "permission" in low:
                return (
                    False,
                    "Trình duyệt Chrome/Edge đang khóa Cookie khi mở. Hãy chọn Firefox, tạm đóng trình duyệt 3 giây, hoặc dùng tệp cookies.txt.",
                    0,
                )
            return (False, raw[:220], 0)

    # --- 11. Download Compact Temp Audio Only for In-Tab AI Subtitles / Benchmark Lab ---
    def download_temp_audio_for_ai(
        self,
        video_id: str,
        stream: ResolvedStream | None,
        temp_dir: Path | str,
        *,
        title: str = "",
        cookies_browser: str = "",
        cookies_file: str = "",
        processes: OwnedProcesses | None = None,
        max_duration_sec: float = 0.0,
        start_sec: float = 0.0,
    ) -> Path:
        """Download ONLY the lightweight audio track to an owned temp dir (deleted immediately after job finishes)."""
        from core.audio_effects import find_tool
        from download_core.utils import sanitize_folder_name

        dest_dir = Path(temp_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        # Preserve sanitized song title in filename so BoTube Fast-Lyrics / Genius reference lookup works identically!
        safe_title = sanitize_folder_name(str(title or video_id).strip())[:110] or video_id

        # Fast path: stream-copy audio URL via FFmpeg (~1-2 seconds, zero re-encode!)
        if stream is not None and stream.audio_url:
            ext = "webm" if "opus" in (stream.audio_codec or "").lower() else "m4a"
            out_path = dest_dir / f"{safe_title}.{ext}"
            ffmpeg = find_tool("ffmpeg")
            cmd = [
                ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
            ]
            ua = (stream.http_headers or {}).get("User-Agent")
            if ua:
                cmd.extend(["-user_agent", str(ua)])
            if start_sec > 1.0:
                cmd.extend(["-ss", f"{float(start_sec):.2f}"])
            cmd.extend(["-i", stream.audio_url])
            if max_duration_sec > 1.0:
                cmd.extend(["-t", f"{float(max_duration_sec):.2f}"])
            cmd.extend(["-vn", "-c:a", "copy", str(out_path)])
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
            if processes is not None:
                processes.track(proc)
            try:
                _out, _err = proc.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
            finally:
                if processes is not None:
                    processes.release(proc)
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 4096:
                return out_path

        # Fallback: yt-dlp.exe audio-only download into temp_dir
        ytdlp = resolve_ytdlp_executable()
        if not ytdlp.is_file():
            raise FileNotFoundError(f"Không tìm thấy yt-dlp.exe tại {ytdlp}")
        out_tmpl = str(dest_dir / f"{safe_title}.%(ext)s")
        with self._ephemeral_cookie_args(cookies_browser, cookies_file) as cookie_args:
            cmd = [
                str(ytdlp),
                "--no-playlist",
                "--no-warnings",
                "-f", "ba/b",
                *cookie_args,
                "-o", out_tmpl,
                "--",
                f"https://www.youtube.com/watch?v={video_id}",
            ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            if processes is not None:
                processes.track(proc)
            try:
                _out, stderr = proc.communicate(timeout=150)
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                raise TimeoutError("Hết thời gian tải audio nền cho AI Sub.")
            finally:
                if processes is not None:
                    processes.release(proc)

        candidates = [p for p in dest_dir.iterdir() if p.is_file() and p.stat().st_size > 4096]
        if candidates:
            return candidates[0]
        tail = (stderr or "").strip().splitlines()
        raise RuntimeError(tail[-1] if tail else "Không tải được audio nền cho AI Sub.")


# =====================================================================
# MEMORY TRIM & ISOLATED YOUTUBE AI WORKER (ZERO-LEAK SUBPROCESS REAP)
# =====================================================================

def trim_process_memory(*, aggressive: bool = False) -> None:
    """Release Python cyclic garbage safely without evicting live video/WASAPI pages.

    Note: AI child processes already exit via ``os._exit()``, returning 100% of
    PyTorch/Whisper/NLLB RAM & VRAM to Windows automatically. Calling
    ``EmptyWorkingSet`` on the active media-player process forces hard page faults
    on live Qt6 video & WASAPI audio buffers and causes playback freezes/glitches,
    so working-set eviction is strictly opt-in (``aggressive=True``) only.
    """
    import gc as _gc
    try:
        _gc.collect()
    except Exception:
        pass
    if aggressive and os.name == "nt":
        try:
            import ctypes as _ct
            k32 = _ct.windll.kernel32
            k32.GetCurrentProcess.restype = _ct.c_void_p
            handle = k32.GetCurrentProcess()
            k32.SetProcessWorkingSetSize.argtypes = [_ct.c_void_p, _ct.c_size_t, _ct.c_size_t]
            k32.SetProcessWorkingSetSize.restype = _ct.c_bool
            k32.SetProcessWorkingSetSize(handle, _ct.c_size_t(-1), _ct.c_size_t(-1))
        except Exception:
            pass


def _kill_process_tree(pid: int | None) -> None:
    """Force-reap an AI child process and all its grandchildren (FFmpeg / worker pools) on Windows."""
    if not pid:
        return
    try:
        import psutil as _psutil
        parent = _psutil.Process(int(pid))
        children = parent.children(recursive=True)
        for ch in children:
            try:
                ch.terminate()
            except Exception:
                pass
        try:
            parent.terminate()
        except Exception:
            pass
        gone, alive = _psutil.wait_procs(children + [parent], timeout=1.2)
        for p in alive:
            try:
                p.kill()
            except Exception:
                pass
        if alive:
            _psutil.wait_procs(alive, timeout=0.8)
    except Exception:
        pass


def _extract_subtitle_line_text(val: Any) -> str:
    """Safely extract text from a SubtitleLine dataclass, dict, or plain string."""
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        return str(val.get("text") or "").strip()
    return str(getattr(val, "text", "") or "").strip()


def _compact_ai_segments_for_ipc(raw_segments: Any) -> list[dict[str, Any]]:
    """Convert pipeline Subtitle (top/middle/bottom) or dict segments to pure Python primitives before IPC."""
    compact: list[dict[str, Any]] = []
    for seg in (raw_segments or ()):
        if isinstance(seg, dict):
            raw_s_ms = seg.get("start_ms")
            raw_e_ms = seg.get("end_ms")
            start_v = (float(raw_s_ms) / 1000.0) if raw_s_ms is not None else seg.get("start", 0)
            end_v = (float(raw_e_ms) / 1000.0) if raw_e_ms is not None else seg.get("end", 0)
            orig = (
                str(seg.get("orig") or seg.get("text") or seg.get("jp") or "").strip()
                or _extract_subtitle_line_text(seg.get("top"))
            )
            en = str(seg.get("en") or "").strip() or _extract_subtitle_line_text(seg.get("middle"))
            vi = str(seg.get("vi") or "").strip() or _extract_subtitle_line_text(seg.get("bottom"))
            phon = str(seg.get("phonetic") or seg.get("romaji") or "").strip()
        else:
            raw_s_ms = getattr(seg, "start_ms", None)
            raw_e_ms = getattr(seg, "end_ms", None)
            start_v = (float(raw_s_ms) / 1000.0) if raw_s_ms is not None else getattr(seg, "start", 0)
            end_v = (float(raw_e_ms) / 1000.0) if raw_e_ms is not None else getattr(seg, "end", 0)
            orig = (
                _extract_subtitle_line_text(getattr(seg, "top", None))
                or str(getattr(seg, "orig", "") or getattr(seg, "text", "") or "").strip()
            )
            en = (
                str(getattr(seg, "en", "") or "").strip()
                or _extract_subtitle_line_text(getattr(seg, "middle", None))
            )
            vi = (
                str(getattr(seg, "vi", "") or "").strip()
                or _extract_subtitle_line_text(getattr(seg, "bottom", None))
            )
            phon = str(getattr(seg, "phonetic", "") or getattr(seg, "romaji", "") or "").strip()
        try:
            s_num = float(start_v)
            e_num = float(end_v)
        except (TypeError, ValueError):
            continue
        if not (orig or en or vi):
            continue
        compact.append({
            "start": s_num,
            "end": e_num,
            "orig": orig,
            "en": en,
            "vi": vi,
            "phonetic": phon,
        })
    return compact


def _yt_ai_process_wrapper(
    input_path: str,
    output_dir: str,
    media_id: str,
    queue,
    cancel_event=None,
    skip_translate: bool = False,
) -> None:
    """Child process running BoTube's AI pipeline for YouTube and exiting immediately to release 100% RAM/VRAM."""
    import gc as _gc
    import traceback as _tb

    exit_code = 0
    try:
        import sys as _sys
        # Immediately drop child CPU priority so live 1080p/4K video & WASAPI audio stay silky smooth!
        if os.name == "nt":
            try:
                import ctypes as _ct
                from ctypes import wintypes as _wt
                _BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
                _k32 = _ct.WinDLL("kernel32", use_last_error=True)
                _k32.GetCurrentProcess.argtypes = []
                _k32.GetCurrentProcess.restype = _ct.c_void_p
                _k32.SetPriorityClass.argtypes = [_ct.c_void_p, _wt.DWORD]
                _k32.SetPriorityClass.restype = _wt.BOOL
                _k32.SetPriorityClass(_k32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS)
            except Exception:
                pass
        # Ensure frozen EXE child process resolves app_resources/libs and bin/ identically to parent
        if getattr(_sys, "frozen", False):
            _app_root = os.path.dirname(os.path.abspath(_sys.executable))
            _libs_dir = os.path.join(_app_root, "app_resources", "libs")
            if os.path.isdir(_libs_dir) and _libs_dir not in _sys.path:
                _sys.path.insert(0, _libs_dir)
            _bin_dir = os.path.join(_app_root, "bin")
            if os.path.isdir(_bin_dir) and _bin_dir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = _bin_dir + os.pathsep + os.environ.get("PATH", "")

        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("MKL_NUM_THREADS", "1")
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

        def proxy_progress_cb(percent, message):
            queue.put(("progress", int(percent or 0), str(message or "")))

        def proxy_cancel_cb():
            return bool(cancel_event is not None and cancel_event.is_set())

        if skip_translate:
            import translate.pipeline as _tp
            import translate.online_logic as _tol

            _tp.translate_pipeline = lambda subs, *a, **kw: subs
            _tol.translate_online_pipeline = lambda subs, *a, **kw: subs

        from ai.pipeline import run_ai_pipeline

        result = run_ai_pipeline(
            input_path=input_path,
            output_dir=output_dir,
            media_id=media_id,
            progress_cb=proxy_progress_cb,
            cancel_cb=proxy_cancel_cb,
            device_policy="auto",
        )
        compact_segs = _compact_ai_segments_for_ipc(result.get("segments", []) if isinstance(result, dict) else [])
        del result
        _gc.collect()
        queue.put(("finished", {"media_id": str(media_id), "segments": compact_segs}))
        try:
            queue.close()
            queue.join_thread()
        except Exception:
            time.sleep(0.15)
    except Exception:
        exit_code = 1
        if cancel_event is not None and cancel_event.is_set():
            exit_code = 0
        else:
            try:
                queue.put(("failed", _tb.format_exc()))
                queue.close()
                queue.join_thread()
            except Exception:
                pass
    finally:
        # Flush IPC & immediately terminate child OS process so PyTorch/CTranslate2/NLLB 1+ GB RAM returns to Windows!
        try:
            import sys as _sys
            if _sys.stdout is not None:
                _sys.stdout.flush()
            if _sys.stderr is not None:
                _sys.stderr.flush()
        except Exception:
            pass
        os._exit(exit_code)


def create_youtube_ai_worker(
    media_id: str,
    input_path: str,
    output_dir: str,
    *,
    skip_translate: bool = False,
    parent=None,
):
    """Create isolated YouTube AI worker (full or Whisper-only) with airtight subprocess reaping & RAM release."""
    import multiprocessing
    import queue as _queue_mod
    from PySide6.QtCore import QThread, Signal

    class _YouTubeIsolatedAIWorker(QThread):
        started = Signal(str)
        progress = Signal(int, str)
        data_ready = Signal(str, list)
        failed = Signal(str, str)

        def __init__(self, mid: str, in_p: str, out_d: str, skip_tr: bool, p=None):
            super().__init__(p)
            self.media_id = mid
            self.input_path = in_p
            self.output_dir = out_d
            self.skip_translate = bool(skip_tr)
            self._cancelled = False
            self._process = None
            self._queue = None
            self._cancel_event = None

        def run(self):
            self.started.emit(self.media_id)
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue()
            self._queue = q
            ev = ctx.Event() if hasattr(ctx, "Event") else None
            self._cancel_event = ev
            self._process = ctx.Process(
                target=_yt_ai_process_wrapper,
                kwargs={
                    "input_path": self.input_path,
                    "output_dir": self.output_dir,
                    "media_id": self.media_id,
                    "queue": q,
                    "cancel_event": ev,
                    "skip_translate": self.skip_translate,
                },
            )
            self._process.start()
            try:
                while not self.isInterruptionRequested():
                    if self._cancelled:
                        break
                    try:
                        msg = q.get(timeout=0.1)
                        if not isinstance(msg, tuple) or not msg:
                            continue
                        mtype = msg[0]
                        if mtype == "progress":
                            self.progress.emit(int(msg[1]), str(msg[2]))
                        elif mtype == "finished":
                            res = msg[1]
                            segs = res.get("segments", []) if isinstance(res, dict) else []
                            self.data_ready.emit(self.media_id, segs)
                            break
                        elif mtype == "failed":
                            self.failed.emit(self.media_id, str(msg[1]))
                            break
                    except _queue_mod.Empty:
                        if not self._process.is_alive():
                            # Grace drain once in case child posted 'finished' right before exiting
                            try:
                                msg = q.get(timeout=0.05)
                                if isinstance(msg, tuple) and msg:
                                    if msg[0] == "finished":
                                        res = msg[1]
                                        segs = res.get("segments", []) if isinstance(res, dict) else []
                                        self.data_ready.emit(self.media_id, segs)
                                        break
                                    if msg[0] == "failed":
                                        self.failed.emit(self.media_id, str(msg[1]))
                                        break
                                    if msg[0] == "progress":
                                        self.progress.emit(int(msg[1]), str(msg[2]))
                                        continue
                            except _queue_mod.Empty:
                                pass
                            self.failed.emit(self.media_id, "AI Process stopped unexpectedly.")
                            break
                    except Exception:
                        if self._cancelled or not self._process.is_alive():
                            break
            finally:
                self._cleanup_process()

        def _cleanup_process(self) -> None:
            proc = self._process
            q = self._queue
            ev = self._cancel_event
            pid = getattr(proc, "pid", None) if proc is not None else None
            try:
                if ev is not None and self._cancelled:
                    try:
                        ev.set()
                    except Exception:
                        pass
                if proc is not None:
                    if getattr(proc, "is_alive", lambda: False)():
                        try:
                            proc.join(timeout=1.5)
                        except Exception:
                            pass
                    if getattr(proc, "is_alive", lambda: False)():
                        _kill_process_tree(pid)
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        try:
                            proc.join(timeout=1.5)
                        except Exception:
                            pass
                    if getattr(proc, "is_alive", lambda: False)():
                        try:
                            proc.kill()
                        except Exception:
                            pass
                        try:
                            proc.join(timeout=1.0)
                        except Exception:
                            pass
                    try:
                        proc.close()
                    except Exception:
                        pass
            finally:
                if q is not None:
                    try:
                        while True:
                            q.get_nowait()
                    except Exception:
                        pass
                    try:
                        q.close()
                    except Exception:
                        pass
                    try:
                        q.cancel_join_thread()
                    except Exception:
                        pass
                self._process = None
                self._queue = None
                self._cancel_event = None
                self._cancelled = False
                trim_process_memory()

        def cancel(self):
            self._cancelled = True
            if self._cancel_event is not None:
                try:
                    self._cancel_event.set()
                except Exception:
                    pass

        def stop(self):
            if self.isRunning():
                self.cancel()
                self.requestInterruption()
                if not self.wait(3500):
                    proc = self._process
                    if proc is not None:
                        _kill_process_tree(getattr(proc, "pid", None))
                    self.wait(1500)

    return _YouTubeIsolatedAIWorker(media_id, input_path, output_dir, skip_translate, parent)
