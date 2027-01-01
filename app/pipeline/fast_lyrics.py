"""Fast, zero-model pre-ASR lyric acquisition: Sidecar, Embedded Subs & Dual-Verified LRCLIB.

Design contract:
- Never adds AI models or GPU/CPU weight.
- Never applies unverified external timestamps onto MVs, short cuts, medleys, or covers.
- Synced LRCLIB lyrics are accepted ONLY when:
    1. Title/artist metadata matches strongly and duration agrees within +/-2.0s.
    2. Original script matches title script (rejects Romaji/translation for CJK songs).
    3. Local Silero VAD cross-check confirms first vocal onset (<=1.25s) and voiced cue overlap (>=55%).
- When synced verification fails (or only plainLyrics exist), clean plain lyrics are still
  returned as a Cloudflare-free reference candidate for single-pass online translation.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import unicodedata
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Optional

from pipeline.aligner import visual_len
from pipeline.lyric_accuracy import credit_text
from pipeline.lyric_refinement import finalize_cue_times

_SAMPLE_RATE = 16000
_LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
_LRCLIB_USER_AGENT = "BoTube/1.0 (https://github.com/botube-player)"
_VIDEO_CONTAINERS = frozenset({".mkv", ".mp4", ".m4v", ".mov", ".webm"})
_TEXT_SUB_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"})

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_TAG_RE = re.compile(r"^\[([a-zA-Z]+)\s*:\s*([^\]]*)\]$")
_LRC_INLINE_WORD_TIME_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")
_MUSIC_SYMBOL_RE = re.compile(r"^[\s♪♫♬🎵🎶♩♭♯•·.\-~—_=*()\[\]【】「」『』]+$")
_INSTRUMENTAL_LINE_RE = re.compile(
    r"^(?:\[?\s*(?:instrumental|music|interlude|outro|intro|solo|guitar solo|piano solo|間奏|前奏|後奏|伴奏|纯音乐|純音樂)\s*\]?)$",
    re.IGNORECASE,
)

_HIRAGANA_KATAKANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_CJK_IDEOGRAPH_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_VI_SPECIFIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯ"
    r"áàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"
    r"ÁÀẢÃẠẤẦẨẪẬẮẰẲẴẶÉÈẺẼẸẾỀỂỄỆÍÌỈĨỊÓÒỎÕỌỐỒỔỖỘỚỜỞỠỢÚÙỦŨỤỨỪỬỮỰÝỲỶỸỴ]"
)
_LATIN_RE = re.compile(r"[A-Za-z]")

_VERSION_PENALTY_MARKERS = (
    "romanized", "romaji", "english translation", "translation",
    "instrumental", "karaoke", "off vocal", "live", "remix",
    "cover", "acoustic", "nightcore", "sped up", "slowed", "short", "tv size", "medley",
)
_DERIVATIVE_PERFORMANCE_RE = re.compile(
    r"(?i)(?:"
    r"\bcovered\s+by\b|\bcover\s+by\b|\bcover\b|\bremix\b|\bacoustic\b|"
    r"\bpiano\s*(?:ver(?:sion)?|cover|arr)|\borchestral\b|\blive\b|"
    r"\bmedley\b|\bmashup\b|\bnightcore\b|\bsped\s*up\b|\bslowed\b|"
    r"\btv\s*size\b|\bshort\s*(?:ver(?:sion)?)?\b|\b1\s*hour\b|\b8d\b|"
    r"歌ってみた|うたってみた|翻唱|커버|メドレー|ライブ|アコースティック"
    r")"
)


def _is_derivative_performance(raw_title: str) -> bool:
    """True when the local media title marks a cover/remix/medley/live/short edit that must never inherit original studio LRC timestamps."""
    text = unicodedata.normalize("NFKC", str(raw_title or ""))
    return bool(_DERIVATIVE_PERFORMANCE_RE.search(text))

_TITLE_BRACKET_RE = re.compile(r"[【\[]([^】\]]*)[】\]]|\(([^)]*)\)|（([^）]*)）")
_NOISE_TITLE_WORDS = frozenset({
    "official", "mv", "pv", "music", "video", "lyric", "lyrics", "audio",
    "4k", "8k", "hd", "fhd", "qhd", "uhd", "hq", "2160p", "1440p", "1080p", "720p", "480p",
    "60fps", "30fps", "creditless", "ncop", "nced", "visualizer", "amv", "full", "ver",
    "version", "sub", "vietsub", "engsub", "karaoke", "ost", "op", "ed",
    "theme", "song", "feat", "ft", "prod", "topic",
})


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def detect_text_language(text: str, fallback: str = "en") -> str:
    """Fast deterministic script-based language detection (0 ms, zero dependencies)."""
    sample = unicodedata.normalize("NFKC", str(text or ""))
    if not sample.strip():
        return fallback
    kana = len(_HIRAGANA_KATAKANA_RE.findall(sample))
    hangul = len(_HANGUL_RE.findall(sample))
    cjk = len(_CJK_IDEOGRAPH_RE.findall(sample))
    vi = len(_VI_SPECIFIC_RE.findall(sample))
    cyr = len(_CYRILLIC_RE.findall(sample))
    arab = len(_ARABIC_RE.findall(sample))
    thai = len(_THAI_RE.findall(sample))
    latin = len(_LATIN_RE.findall(sample))

    if kana >= 3 or (kana >= 1 and kana + cjk >= max(3, latin)):
        return "ja"
    if hangul >= 3 and hangul >= kana:
        return "ko"
    if cjk >= 3 and cjk >= latin // 2:
        return "zh"
    if cyr >= 4 and cyr > latin:
        return "ru"
    if arab >= 4 and arab > latin:
        return "ar"
    if thai >= 4 and thai > latin:
        return "th"
    if vi >= 2 and (vi / max(1, latin + vi)) >= 0.04:
        return "vi"
    if latin >= 3:
        return "en"
    return fallback


def _read_text_file_safe(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp932", "gb18030", "cp1252"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def _clean_subtitle_line(text: str) -> str:
    text = _LRC_INLINE_WORD_TIME_RE.sub("", str(text or ""))
    text = _ASS_OVERRIDE_RE.sub("", text)
    text = text.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    text = re.sub(r"<[^>]{1,40}>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _is_non_lyric_line(text: str) -> bool:
    if not text:
        return True
    if _MUSIC_SYMBOL_RE.fullmatch(text):
        return True
    if _INSTRUMENTAL_LINE_RE.fullmatch(text):
        return True
    if credit_text(text, timed_words=True):
        return True
    return False


def _cue_hold_cap_seconds(text: str) -> float:
    """Conservative fallback hold cap for unspaced LRC cues when audio VAD is unavailable."""
    vlen = max(1, visual_len(text))
    is_cjk = bool(_HIRAGANA_KATAKANA_RE.search(text) or _CJK_IDEOGRAPH_RE.search(text) or _HANGUL_RE.search(text))
    cps = 4.0 if is_cjk else 10.5
    return max(4.5, min(8.0, (vlen / cps) + 2.4))


def close_flicker_micro_gaps(cues: list[dict], *, min_clean_gap: float = 0.52) -> list[dict]:
    """Close sub-520ms micro-gaps that fall inside SubtitleLayer's 380ms fade-out window and cause flicker.

    Genuine vocal pauses (>= 520ms) stay cleanly open; touching transitions (0ms) stay seamless.
    """
    if not cues or len(cues) < 2:
        return cues
    out = [dict(c) for c in cues]
    for idx in range(len(out) - 1):
        try:
            end_i = float(out[idx]["end"])
            next_s = float(out[idx + 1]["start"])
        except (KeyError, TypeError, ValueError):
            continue
        gap = next_s - end_i
        if 0.0 < gap < min_clean_gap:
            out[idx]["end"] = round(next_s, 3)
    return out


def _read_full_pcm16(audio_path: str | Path) -> Optional[Any]:
    import numpy as np
    try:
        with wave.open(str(audio_path), "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != _SAMPLE_RATE:
                return None
            raw = audio.readframes(audio.getnframes())
    except Exception:
        return None
    if not raw:
        return None
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _full_song_dual_vocal_spans(
    wav_path: str | Path,
) -> tuple[Optional[list[tuple[float, float]]], Optional[list[tuple[float, float]]]]:
    """Compute both sensitive (0.22) and strict (0.48) full-song Silero VAD maps in ONE single ONNX pass."""
    waveform = _read_full_pcm16(wav_path)
    if waveform is None or len(waveform) == 0:
        return None, None
    try:
        from faster_whisper.vad import VadOptions
        from pipeline.vad_utils import multi_threshold_speech_spans

        sens_opts = VadOptions(
            threshold=0.22,
            min_speech_duration_ms=100,
            max_speech_duration_s=float("inf"),
            min_silence_duration_ms=350,
            window_size_samples=1024,
            speech_pad_ms=150,
        )
        strict_opts = VadOptions(
            threshold=0.48,
            min_speech_duration_ms=250,
            max_speech_duration_s=float("inf"),
            min_silence_duration_ms=200,
            window_size_samples=1024,
            speech_pad_ms=60,
        )
        dual = multi_threshold_speech_spans(waveform, {"sens": sens_opts, "strict": strict_opts})
        if dual is not None:
            return dual["sens"], dual["strict"]
    except Exception:
        pass
    return _full_song_vocal_spans(wav_path), _full_song_strict_vocal_spans(wav_path)


def _full_song_vocal_spans(wav_path: str | Path) -> Optional[list[tuple[float, float]]]:
    """Sensitive full-song Silero VAD map (threshold=0.22) so soft/sustained vocals are never cut early."""
    waveform = _read_full_pcm16(wav_path)
    if waveform is None or len(waveform) == 0:
        return None
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        options = VadOptions(
            threshold=0.22,
            min_speech_duration_ms=100,
            max_speech_duration_s=float("inf"),
            min_silence_duration_ms=350,
            window_size_samples=1024,
            speech_pad_ms=150,
        )
        return [
            (item["start"] / _SAMPLE_RATE, item["end"] / _SAMPLE_RATE)
            for item in get_speech_timestamps(waveform, vad_options=options)
        ]
    except Exception:
        return None


def _full_song_strict_vocal_spans(wav_path: str | Path) -> Optional[list[tuple[float, float]]]:
    """Higher-confidence full-song Silero VAD (threshold=0.48) for LRC coverage validation so guitar/synth solos don't false-reject."""
    waveform = _read_full_pcm16(wav_path)
    if waveform is None or len(waveform) == 0:
        return None
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        options = VadOptions(
            threshold=0.48,
            min_speech_duration_ms=250,
            max_speech_duration_s=float("inf"),
            min_silence_duration_ms=200,
            window_size_samples=1024,
            speech_pad_ms=60,
        )
        return [
            (item["start"] / _SAMPLE_RATE, item["end"] / _SAMPLE_RATE)
            for item in get_speech_timestamps(waveform, vad_options=options)
        ]
    except Exception:
        return None


def refine_lrc_ends_with_audio(
    cues: list[dict],
    wav_path: Optional[str | Path] = None,
    *,
    media_duration: Optional[float] = None,
    spacer_flags: Optional[list[bool]] = None,
    vad_spans: Optional[list[tuple[float, float]]] = None,
) -> list[dict]:
    """Refine start-only LRC cue end timestamps using real full-song vocal activity.

    - Never chops sustained vocal notes / ballads early based on character count.
    - Trims cue ends cleanly right after real singing finishes before genuine instrumental breaks (>=0.90s silence).
    - Never leaves a sub-550ms micro-gap that causes visual strobe/flicker on transition.
    """
    if not cues:
        return cues
    spans = vad_spans if vad_spans is not None else (_full_song_vocal_spans(wav_path) if wav_path is not None else None)
    if not spans:
        return close_flicker_micro_gaps(cues, min_clean_gap=0.55)

    refined: list[dict] = []
    total = len(cues)
    for idx, cue in enumerate(cues):
        item = dict(cue)
        start = float(item["start"])
        old_end = float(item["end"])
        is_explicit_spacer = bool(spacer_flags and idx < len(spacer_flags) and spacer_flags[idx])
        if is_explicit_spacer:
            refined.append(item)
            continue

        next_t = float(cues[idx + 1]["start"]) if idx + 1 < total else (float(media_duration) if media_duration else None)
        if next_t is None or next_t <= start + 0.2:
            refined.append(item)
            continue

        span = next_t - start
        ov = [
            (max(start, vs), min(next_t, ve))
            for vs, ve in spans
            if ve > start + 0.15 and vs < next_t - 0.10
        ]
        if ov:
            last_ve = max(ve for _, ve in ov)
            silent_tail = next_t - last_ve
            if silent_tail >= 0.90 and last_ve >= start + min(1.8, span * 0.45):
                # Genuine instrumental pause/outro after real vocal finish
                trimmed = round(min(next_t - 0.55, last_ve + 0.25), 3)
                new_end = max(round(start + min(1.5, span * 0.60), 3), trimmed)
                if span > 9.0:
                    new_end = min(new_end, round(start + 8.0, 3))
                if next_t - new_end < 0.55:
                    new_end = next_t
            elif span <= 9.0:
                # Continuous vocal activity into next line: hold cleanly with zero flicker gap!
                new_end = next_t
            else:
                # Extreme >9s unspaced solo where dense instrumentation kept VAD active
                new_end = min(next_t, round(start + 8.0, 3))
                if 0.0 < (next_t - new_end) < 0.55:
                    new_end = next_t
            item["end"] = round(new_end, 3)
        else:
            # Quiet/percussion-masked vocal where VAD had no hit: keep safe fallback end without micro-gaps
            if 0.0 < (next_t - old_end) < 0.55:
                item["end"] = round(next_t, 3)
        refined.append(item)

    return finalize_cue_times(refined, duration=media_duration)


def _parse_lrc_with_spacer_flags(text: str, media_duration: Optional[float] = None) -> tuple[list[dict], list[bool]]:
    """Parse standard/multi-timestamp LRC into cues plus per-cue explicit-spacer flags."""
    if not text or not str(text).strip():
        return [], []

    offset_sec = 0.0
    events: list[tuple[float, str, bool]] = []  # (time_sec, clean_text, is_spacer)

    for raw_line in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        timestamps = list(_LRC_TIME_RE.finditer(line))
        if not timestamps:
            tag_match = _LRC_TAG_RE.match(line)
            if tag_match and tag_match.group(1).lower() == "offset":
                try:
                    offset_sec = float(tag_match.group(2).strip()) / 1000.0
                except ValueError:
                    pass
            continue

        body = _LRC_TIME_RE.sub("", line).strip()
        cleaned = _clean_subtitle_line(body)
        is_spacer = not cleaned or bool(_MUSIC_SYMBOL_RE.fullmatch(cleaned)) or bool(_INSTRUMENTAL_LINE_RE.fullmatch(cleaned))
        if not is_spacer and credit_text(cleaned, timed_words=True):
            is_spacer = True

        for match in timestamps:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac = match.group(3) or "0"
            if len(frac) == 1:
                sub_sec = int(frac) / 10.0
            elif len(frac) == 2:
                sub_sec = int(frac) / 100.0
            else:
                sub_sec = int(frac[:3]) / 1000.0
            t = minutes * 60.0 + seconds + sub_sec
            events.append((t, "" if is_spacer else cleaned, is_spacer))

    if not events:
        return [], []

    # Standard LRC spec: positive [offset:+ms] shifts lyrics earlier; clamp to >= 0.
    adjusted = []
    for t, body, is_spacer in events:
        adj_t = max(0.0, t - offset_sec)
        if media_duration is not None and media_duration > 0 and adj_t >= media_duration - 0.05:
            continue
        adjusted.append((adj_t, body, is_spacer))

    # Stable sort by timestamp, keeping lyric lines before spacer at identical timestamp.
    adjusted.sort(key=lambda item: (item[0], 1 if item[2] else 0))

    raw_cues: list[dict] = []
    spacer_map: dict[float, bool] = {}
    total = len(adjusted)
    for idx, (start, body, is_spacer) in enumerate(adjusted):
        if is_spacer or not body:
            continue
        next_t = None
        next_is_spacer = False
        for nxt in range(idx + 1, total):
            if adjusted[nxt][0] > start + 0.05:
                next_t = adjusted[nxt][0]
                next_is_spacer = adjusted[nxt][2]
                break
        hold_cap = _cue_hold_cap_seconds(body)
        if next_t is not None:
            if next_is_spacer:
                end = min(next_t, start + 8.0)
            else:
                # Never inject <600ms flicker micro-gaps; only cap long unspaced instrumental breaks.
                end = min(next_t, start + hold_cap)
                if 0.0 < (next_t - end) < 0.60:
                    end = next_t
        elif media_duration is not None and media_duration > start + 0.1:
            end = min(media_duration, start + hold_cap)
        else:
            end = start + hold_cap
        if end <= start + 0.05:
            end = start + 0.5
        s_rounded = round(start, 3)
        raw_cues.append({"start": s_rounded, "end": round(end, 3), "text": body})
        spacer_map[s_rounded] = bool(next_is_spacer)

    finalized = finalize_cue_times(raw_cues, duration=media_duration)
    flags = [spacer_map.get(round(float(c["start"]), 3), False) for c in finalized]
    return finalized, flags


def parse_lrc_text(text: str, media_duration: Optional[float] = None) -> list[dict]:
    """Parse standard and multi-timestamp LRC text into non-overlapping timed cues.

    - Supports `[offset:±ms]` header tag.
    - Expands repeated chorus lines `[00:15.00][01:20.00] Text`.
    - Treats empty timestamp markers (`[00:19.50]`) as explicit cue end boundaries.
    - Strips credit/metadata/music-only lines and avoids <600ms flicker micro-gaps.
    """
    cues, _ = _parse_lrc_with_spacer_flags(text, media_duration=media_duration)
    return cues


def _normalize_parsed_cues(raw_segments: list[dict], media_duration: Optional[float] = None) -> list[dict]:
    cues = []
    for seg in raw_segments or ():
        try:
            start = float(seg.get("start", 0.0))
            end = float(seg.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
            continue
        txt = _clean_subtitle_line(seg.get("text", "") or seg.get("orig", "") or seg.get("jp", ""))
        if _is_non_lyric_line(txt):
            continue
        cues.append({"start": round(max(0.0, start), 3), "end": round(end, 3), "text": txt})
    return finalize_cue_times(cues, duration=media_duration)


def probe_media_duration(media_path: str | Path) -> Optional[float]:
    """Read media duration via wave (for WAV) or ffprobe (timeout <= 2.5s)."""
    path = Path(media_path)
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                fr = w.getframerate()
                if fr > 0:
                    return w.getnframes() / float(fr)
        except Exception:
            pass
    try:
        from core.audio_effects import find_tool
        ffprobe = find_tool("ffprobe")
    except Exception:
        ffprobe = "ffprobe"
    try:
        proc = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=_no_window_flags(),
        )
        if proc.returncode == 0:
            val = float((proc.stdout or "").strip())
            if math.isfinite(val) and val > 0:
                return val
    except Exception:
        pass
    return None


def find_sidecar_subtitle(media_path: str | Path, media_duration: Optional[float] = None) -> Optional[dict]:
    """Check for same-stem `.lrc`, `.srt`, or `.ass` next to the media file."""
    path = Path(media_path)
    parent = path.parent
    stem = path.stem
    if not parent.exists():
        return None

    from ui.subs_ui.subtitle_io import parse_srt_text, parse_ass_text

    for ext, source_name in ((".lrc", "sidecar_lrc"), (".srt", "sidecar_srt"), (".ass", "sidecar_ass")):
        candidate = parent / f"{stem}{ext}"
        if not candidate.is_file():
            continue
        try:
            raw_text = _read_text_file_safe(candidate)
            if ext == ".lrc":
                cues = parse_lrc_text(raw_text, media_duration=media_duration)
            elif ext == ".srt":
                cues = _normalize_parsed_cues(parse_srt_text(raw_text), media_duration=media_duration)
            else:
                cues = _normalize_parsed_cues(parse_ass_text(raw_text), media_duration=media_duration)
            if len(cues) >= 3:
                full_text = "\n".join(c["text"] for c in cues)
                return {
                    "source": source_name,
                    "path": str(candidate),
                    "cues": cues,
                    "language": detect_text_language(full_text),
                }
        except Exception:
            continue
    return None


def probe_video_duration_and_embedded(media_path: str | Path) -> tuple[Optional[float], Optional[dict]]:
    """Single combined ffprobe call for video containers (0 ffprobe calls for audio-only)."""
    path = Path(media_path)
    if path.suffix.lower() not in _VIDEO_CONTAINERS or not path.is_file():
        return None, None

    try:
        from core.audio_effects import find_tool
        ffprobe = find_tool("ffprobe")
        ffmpeg = find_tool("ffmpeg")
    except Exception:
        ffprobe, ffmpeg = "ffprobe", "ffmpeg"

    media_duration = None
    streams = []
    try:
        probe = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration:stream=index,codec_type,codec_name:stream_disposition=default,forced:stream_tags=language,title",
                "-of", "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=2.2,
            creationflags=_no_window_flags(),
        )
        if probe.returncode == 0 and probe.stdout.strip():
            payload = json.loads(probe.stdout)
            raw_dur = (payload.get("format") or {}).get("duration")
            if raw_dur is not None:
                val = float(raw_dur)
                if math.isfinite(val) and val > 0:
                    media_duration = val
            streams = [
                st for st in (payload.get("streams") or [])
                if str(st.get("codec_type") or "").lower() == "subtitle"
            ]
    except Exception:
        return None, None

    candidates = []
    for st in streams:
        codec = str(st.get("codec_name") or "").lower()
        if codec not in _TEXT_SUB_CODECS:
            continue
        disp = st.get("disposition") or {}
        if int(disp.get("forced", 0) or 0) == 1:
            continue
        tags = st.get("tags") or {}
        title_l = str(tags.get("title") or "").lower()
        if any(skip in title_l for skip in ("sign", "signs", "songs only", "forced")):
            continue
        is_default = int(disp.get("default", 0) or 0) == 1
        candidates.append((0 if is_default else 1, int(st.get("index", 0)), tags))

    if not candidates:
        return media_duration, None

    candidates.sort(key=lambda item: (item[0], item[1]))
    from ui.subs_ui.subtitle_io import parse_srt_text

    for _, stream_index, tags in candidates[:2]:
        try:
            ext = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-i", str(path),
                    "-map", f"0:{stream_index}",
                    "-f", "srt", "pipe:1",
                ],
                capture_output=True,
                timeout=3.5,
                creationflags=_no_window_flags(),
            )
            if ext.returncode != 0 or not ext.stdout:
                continue
            srt_text = ext.stdout.decode("utf-8", errors="ignore")
            cues = _normalize_parsed_cues(parse_srt_text(srt_text), media_duration=media_duration)
            if len(cues) >= 3:
                full_text = "\n".join(c["text"] for c in cues)
                tag_lang = str(tags.get("language") or "").lower()[:2]
                detected = detect_text_language(full_text, fallback=tag_lang or "en")
                return media_duration, {
                    "source": "embedded_sub",
                    "stream_index": stream_index,
                    "cues": cues,
                    "language": detected,
                }
        except Exception:
            continue
    return media_duration, None


def extract_embedded_subtitle(media_path: str | Path, media_duration: Optional[float] = None) -> Optional[dict]:
    """Extract an embedded text subtitle track from MKV/MP4/WebM containers (< 0.4s)."""
    _, hit = probe_video_duration_and_embedded(media_path)
    return hit


_SCRIPT_BOUNDARY_RE = re.compile(
    r"(?<=[A-Za-z0-9])(?=[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af])|"
    r"(?<=[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af])(?=[A-Za-z0-9])"
)
_UNBRACKETED_MEDIA_NOISE_RE = re.compile(
    r"(?i)(?:^|\s)(?:"
    r"official\s+(?:music\s+video|lyric\s+video|audio|mv|pv|visualizer)|"
    r"music\s+video|lyric\s+video|color\s+coded|lyrics?\s+karaoke|"
    r"vietsub\s*kara|vietsubkara|vietsub|engsub|hansub|thaisub|indosub|"
    r"v?\d{3,4}p|\d{2,3}fps|4k|8k|uhd|qhd|fhd|320kbps|"
    r"mv|pv|karaoke|audio"
    r")(?=\s|$)"
)


def _clean_query_title(raw_title: str) -> str:
    text = unicodedata.normalize("NFKC", str(raw_title or "")).strip()
    text = re.sub(r"\.(?:mp3|m4a|aac|flac|wav|ogg|opus|mp4|mkv|webm|mov|avi)$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", text)
    text = text.replace("_", " ")

    def _strip_noise_bracket(match: re.Match) -> str:
        inner = next((g for g in match.groups() if g is not None), "")
        low_inner = inner.casefold().strip()
        words = set(re.findall(r"[a-z0-9]+", low_inner))
        if (
            (words and (words & _NOISE_TITLE_WORDS or "music video" in low_inner))
            or low_inner in {"歌ってみた", "ってみた", "cover", "mv", "pv", "公式"}
        ):
            return " "
        return match.group(0)

    text = _TITLE_BRACKET_RE.sub(_strip_noise_bracket, text)
    text = _SCRIPT_BOUNDARY_RE.sub(" ", text)
    text = re.sub(r"\s+[-|｜]\s+(?:official\s*)?(?:music\s*)?(?:video|audio|lyrics?|mv|pv)\s*$", "", text, flags=re.IGNORECASE)
    # Strip unbracketed resolution / MV / fansub tags (never stripping whole title)
    stripped = _UNBRACKETED_MEDIA_NOISE_RE.sub(" ", text)
    stripped = re.sub(r"\s+", " ", stripped).strip(" -|｜")
    if len(_compact_alnum(stripped)) >= 2:
        text = stripped
    return re.sub(r"\s+", " ", text).strip(" -|｜")


def _compact_alnum(text: str) -> str:
    norm = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(ch for ch in norm if ch.isalnum())


def _token_set(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return set(re.findall(r"[^\W_]+", norm, flags=re.UNICODE))


def _score_lrclib_candidate(raw_title: str, item: dict, media_duration: Optional[float]) -> tuple[float, Optional[float]]:
    """Score metadata + duration agreement conservatively."""
    query = _clean_query_title(raw_title)
    track = str(item.get("trackName") or item.get("name") or "").strip()
    artist = str(item.get("artistName") or "").strip()
    if not query or not track:
        return 0.0, None

    q_compact = _compact_alnum(query)
    t_compact = _compact_alnum(track)
    full_compact = _compact_alnum(f"{artist} {track}")
    rev_compact = _compact_alnum(f"{track} {artist}")
    if not q_compact or not t_compact:
        return 0.0, None

    full_ratio = max(
        SequenceMatcher(None, q_compact, full_compact, autojunk=False).ratio(),
        SequenceMatcher(None, q_compact, rev_compact, autojunk=False).ratio(),
    )
    title_ratio = SequenceMatcher(None, q_compact, t_compact, autojunk=False).ratio()
    containment = 1.0 if (len(t_compact) >= 3 and (t_compact in q_compact or q_compact in full_compact)) else 0.0

    q_tokens = _token_set(query)
    c_tokens = _token_set(f"{artist} {track}")
    token_overlap = len(q_tokens & c_tokens) / max(1, len(c_tokens)) if c_tokens else 0.0

    score = 0.42 * full_ratio + 0.24 * title_ratio + 0.22 * containment + 0.12 * token_overlap

    q_low = unicodedata.normalize("NFKC", raw_title).casefold()
    cand_low = unicodedata.normalize("NFKC", f"{artist} {track} {item.get('albumName') or ''}").casefold()
    for marker in _VERSION_PENALTY_MARKERS:
        in_q = marker in q_low
        in_c = marker in cand_low
        if in_c and not in_q:
            score -= 0.30 if marker in {"romanized", "romaji", "translation", "english translation", "instrumental", "karaoke"} else 0.20
        elif in_q and not in_c and marker in {"short", "tv size", "medley", "remix", "nightcore", "sped up", "slowed"}:
            # Query explicitly denotes a shortened/edited cut; studio album duration/timestamps won't match.
            score -= 0.25

    dur_diff = None
    try:
        cand_dur = float(item.get("duration") or 0.0)
        if media_duration and media_duration > 0 and cand_dur > 0:
            dur_diff = abs(cand_dur - media_duration)
            if dur_diff <= 1.0:
                score += 0.08
            elif dur_diff <= 2.0:
                score += 0.04
            elif dur_diff > 10.0:
                score -= 0.12
    except (TypeError, ValueError):
        pass

    return max(0.0, min(1.0, score)), dur_diff


def _script_compatible(raw_title: str, cues_text: str) -> bool:
    """Reject community Romaji/English translations when the song title is clearly CJK/Korean."""
    title_cjk = bool(_HIRAGANA_KATAKANA_RE.search(raw_title) or _CJK_IDEOGRAPH_RE.search(raw_title) or _HANGUL_RE.search(raw_title))
    if not title_cjk:
        return True
    lyric_cjk = len(_HIRAGANA_KATAKANA_RE.findall(cues_text)) + len(_CJK_IDEOGRAPH_RE.findall(cues_text)) + len(_HANGUL_RE.findall(cues_text))
    lyric_latin = len(_LATIN_RE.findall(cues_text))
    # Require real CJK/Hangul script in lyrics when the title itself is CJK/Hangul,
    # while allowing bilingual K-Pop/J-Pop songs with substantial English choruses.
    return lyric_cjk >= 8 and lyric_cjk * 6 >= lyric_latin


_ANIME_TRACK_EXTRACT_RE = re.compile(
    r"(?:-\s*-([^-\n]{2,80}?)-(?:\s+by\b|$)|"
    r"[「『]([^」』]{1,80})[」』]|"
    r"\b(?:EP|OST|Opening(?:\s+Full)?|Ending(?:\s+Full)?|Full\s+(?:Opening|Ending)|OP\d*|ED\d*|Theme)\s*[-:｜|]\s*(.+)$)",
    re.IGNORECASE,
)


def _bilingual_script_fallback(cleaned_title: str) -> str:
    """When a title mixes Latin + CJK/Hangul aliases (e.g. 'BTS 방탄소년단 RUN'), build a single-script query."""
    tokens = re.findall(r"[^\s\-|｜/]+", cleaned_title)
    latin_tokens = [t for t in tokens if _LATIN_RE.search(t) and not (_HIRAGANA_KATAKANA_RE.search(t) or _CJK_IDEOGRAPH_RE.search(t) or _HANGUL_RE.search(t))]
    native_tokens = [t for t in tokens if (_HIRAGANA_KATAKANA_RE.search(t) or _CJK_IDEOGRAPH_RE.search(t) or _HANGUL_RE.search(t))]
    if not latin_tokens or not native_tokens:
        return ""
    latin_q = " ".join(latin_tokens).strip()
    native_q = " ".join(native_tokens).strip()
    # Prefer Latin core when it contains >= 2 meaningful words (artist + English title),
    # otherwise prefer native script core (e.g. native title + single Latin artist/tag).
    if len(latin_tokens) >= 2 and len(_compact_alnum(latin_q)) >= 4:
        return latin_q
    if len(_compact_alnum(native_q)) >= 3:
        return native_q
    return ""


_COVER_SUFFIX_RE = re.compile(
    r"\s*(?:[-–—|/｜]\s*)?(?:covered\s+by|cover\s+by|vocal\s*[:：])\s+.+$",
    re.IGNORECASE,
)


def _lrclib_query_variants(raw_title: str) -> tuple[str, ...]:
    """Build at most two clean search queries, ordering the highest-hit studio query FIRST."""
    primary = _clean_query_title(raw_title)
    base = ""
    if primary and len(_compact_alnum(primary)) >= 2:
        base = re.sub(r"\s+", " ", re.sub(r"[「」『』【】]", " ", primary)).strip() or primary

    # 1. Explicit 'covered by ...' tail: studio catalog never contains cover vocalist credits -> put stripped query FIRST!
    cover_stripped = _COVER_SUFFIX_RE.sub("", base).strip(" -–—|｜") if base else ""
    if cover_stripped and cover_stripped != base and len(_compact_alnum(cover_stripped)) >= 2:
        return (cover_stripped, base)

    # 2. Long anime / EP banner ('EP - Song', 'Season 2 - Ending Full - -Song- by Artist'):
    #    LRCLIB full-text AND-search returns 0 on episode prefixes after ~1.3s -> put extracted song title FIRST when banner is long!
    extracted = ""
    m = _ANIME_TRACK_EXTRACT_RE.search(primary or "")
    if m:
        extracted = next((g for g in m.groups() if g is not None), "").strip(" -|｜\"'「」『』")
        extracted = re.sub(r"\s+by\s+.+$", "", extracted, flags=re.IGNORECASE).strip(" -|｜")
        if len(_compact_alnum(extracted)) < 2 or extracted == base:
            extracted = ""

    if extracted and base:
        if len(base.split()) >= 6:
            return (extracted, base)
        return (base, extracted)

    variants: list[str] = [base] if base else []
    if len(variants) < 2 and variants:
        bilingual = _bilingual_script_fallback(variants[0])
        if bilingual and bilingual not in variants:
            variants.append(bilingual)
    return tuple(variants[:2])


_LRCLIB_CACHE_MAX = 250
_LRCLIB_HIT_TTL_S = 14 * 86400
_LRCLIB_MISS_TTL_S = 2 * 86400


def _lrclib_cache_path() -> Optional[Path]:
    try:
        from paths import storage_dir
        return storage_dir() / "lrclib-cache.json"
    except Exception:
        return None


def _read_lrclib_disk_cache(cache_key: str) -> Optional[tuple[list[dict], str, str]]:
    import time as _time
    cpath = _lrclib_cache_path()
    if cpath is None or not cpath.exists():
        return None
    try:
        data = json.loads(cpath.read_text(encoding="utf-8"))
        entry = (data.get("entries") or {}).get(cache_key)
        if not isinstance(entry, dict):
            return None
        ts = float(entry.get("ts") or 0.0)
        items = entry.get("items")
        reason = str(entry.get("reason") or "no_results")
        ttl = _LRCLIB_HIT_TTL_S if (isinstance(items, list) and items) else _LRCLIB_MISS_TTL_S
        if (_time.time() - ts) > ttl:
            return None
        if isinstance(items, list):
            return items, str(entry.get("query") or ""), reason
    except Exception:
        return None
    return None


def _write_lrclib_disk_cache(cache_key: str, items: list[dict], query: str, reason: str) -> None:
    import time as _time
    if reason not in ("ok", "no_results"):
        return
    cpath = _lrclib_cache_path()
    if cpath is None:
        return
    try:
        cpath.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {"entries": {}}
        if cpath.exists():
            try:
                loaded = json.loads(cpath.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("entries"), dict):
                    data = loaded
            except Exception:
                pass
        entries = data["entries"]
        # Trim to compact fields only so cache file stays tiny (< 250 KB)
        slim_items = [
            {
                "trackName": it.get("trackName"),
                "artistName": it.get("artistName"),
                "albumName": it.get("albumName"),
                "duration": it.get("duration"),
                "instrumental": it.get("instrumental"),
                "syncedLyrics": it.get("syncedLyrics"),
                "plainLyrics": it.get("plainLyrics"),
            }
            for it in (items or [])[:8]
            if isinstance(it, dict)
        ]
        entries[cache_key] = {"ts": round(_time.time(), 1), "query": query, "reason": reason, "items": slim_items}
        if len(entries) > _LRCLIB_CACHE_MAX:
            sorted_keys = sorted(entries.keys(), key=lambda k: float(entries[k].get("ts") or 0.0), reverse=True)
            data["entries"] = {k: entries[k] for k in sorted_keys[:_LRCLIB_CACHE_MAX]}
        tmp_path = cpath.with_suffix(f".{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp_path), str(cpath))
    except Exception:
        pass


def fetch_lrclib_items(
    song_title_raw: str,
    *,
    timeout: float = 1.6,
    http_get=None,
    cancel_cb=None,
) -> tuple[list[dict], str, str]:
    """Pure HTTP lookup against LRCLIB (runs in parallel with FFmpeg WAV extraction).

    Uses persistent local cache + single keep-alive TLS session + strict wall-clock budget.
    """
    import time as _time
    variants = _lrclib_query_variants(song_title_raw)
    if not variants:
        return [], "", "empty_query"

    cache_key = " || ".join(v.casefold() for v in variants)
    use_real_net = http_get is None
    if use_real_net:
        cached = _read_lrclib_disk_cache(cache_key)
        if cached is not None:
            return cached

    session = None
    if use_real_net:
        import requests
        session = requests.Session()
        getter = session.get
    else:
        getter = http_get

    deadline = _time.monotonic() + max(0.8, min(float(timeout) * 1.35, 2.2))
    last_reason = "no_results"
    try:
        for query in variants:
            if cancel_cb and cancel_cb():
                return [], query, "cancelled"
            rem = deadline - _time.monotonic()
            if rem <= 0.15 and use_real_net:
                last_reason = "timeout"
                break
            req_timeout = (min(0.95, rem), min(float(timeout), rem)) if use_real_net else timeout
            try:
                resp = getter(
                    _LRCLIB_SEARCH_URL,
                    params={"q": query},
                    headers={"User-Agent": _LRCLIB_USER_AGENT, "Accept": "application/json"},
                    timeout=req_timeout,
                )
                status = getattr(resp, "status_code", 200)
                if status != 200:
                    last_reason = f"http_{status}"
                    continue
                items = resp.json()
                if isinstance(items, list) and items:
                    if use_real_net:
                        _write_lrclib_disk_cache(cache_key, items, query, "ok")
                    return items, query, "ok"
                last_reason = "no_results"
            except Exception as err:
                return [], query, f"request_error:{type(err).__name__}"
        if use_real_net and last_reason == "no_results":
            _write_lrclib_disk_cache(cache_key, [], variants[0], "no_results")
        return [], variants[0], last_reason
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def verify_synced_cues_against_audio(
    cues: list[dict],
    wav_path: str | Path,
    *,
    max_onset_diff_s: float = 0.85,
    min_voiced_ratio: float = 0.55,
    vad_probe_fn: Optional[Callable[[str | Path], Optional[dict]]] = None,
    prefetched_probe: Optional[dict] = None,
) -> tuple[bool, dict[str, Any], Optional[dict]]:
    """Cross-check synced lyric timestamps against actual audio vocals using bundled Silero VAD.

    Returns (verified_ok, diagnostic_info, probe_dict) so callers can reuse `probe_dict`
    directly inside `audit_primary_intro` without ever running Silero VAD twice.
    """
    info: dict[str, Any] = {"verified": False}
    if not cues or len(cues) < 3:
        info["reason"] = "too_few_cues"
        return False, info, prefetched_probe

    probe = prefetched_probe
    if probe is None:
        try:
            if vad_probe_fn is not None:
                probe = vad_probe_fn(wav_path)
            else:
                from pipeline.asr_intro_guard import _intro_speech_probe
                try:
                    probe = _intro_speech_probe(wav_path, confirmed_only=True)
                except TypeError:
                    probe = _intro_speech_probe(wav_path)
        except Exception as err:
            info["reason"] = f"vad_error:{type(err).__name__}"
            return False, info, None

    if not probe:
        info["reason"] = "no_probe"
        return False, info, None

    confirmed = probe.get("confirmed_speech") or []
    speech = probe.get("speech") or confirmed
    if not speech:
        info["reason"] = "no_speech_detected"
        return False, info, probe

    first_vad = None
    for s, e in sorted(confirmed):
        if e - s >= 0.35:
            first_vad = s
            break
    if first_vad is None:
        for s, e in sorted(speech):
            if e - s >= 0.35:
                first_vad = s
                break
    if first_vad is None:
        info["reason"] = "no_sustained_vocal"
        return False, info, probe

    probed_cues = [c for c in cues if float(c["start"]) < 58.0]
    if not probed_cues:
        info["reason"] = "no_cues_in_probe_window"
        return False, info, probe

    first_lrc = float(probed_cues[0]["start"])
    onset_diff = abs(first_lrc - first_vad)
    info["first_lrc"] = round(first_lrc, 3)
    info["first_vad"] = round(first_vad, 3)
    info["onset_diff"] = round(onset_diff, 3)

    sample = probed_cues[:6]
    voiced_hits = 0
    confirmed_hits = 0
    for cue in sample:
        cs, ce = float(cue["start"]), min(59.5, float(cue["end"]))
        dur = max(0.05, ce - cs)
        req_ov = min(0.25, dur * 0.25)
        ov_sens = sum(max(0.0, min(ce, se) - max(cs, ss)) for ss, se in speech)
        ov_conf = sum(max(0.0, min(ce, se) - max(cs, ss)) for ss, se in confirmed)
        if ov_sens >= req_ov:
            voiced_hits += 1
        if ov_conf >= req_ov:
            confirmed_hits += 1
    ratio = voiced_hits / float(len(sample))
    confirmed_ratio = confirmed_hits / float(len(sample))
    info["voiced_ratio"] = round(ratio, 3)
    info["confirmed_ratio"] = round(confirmed_ratio, 3)

    if onset_diff > max_onset_diff_s:
        # Instrumental intros (flute/guitar/strings/synth) often trigger brief VAD hits
        # near t=0 before real singing begins. Accept when first_lrc lands squarely on the
        # onset of a sustained confirmed vocal block (>=4s), all earlier VAD bursts were
        # brief (<6s), and default-VAD confirms >=80% of opening cues.
        matched_main_onset = None
        if first_lrc > first_vad + max_onset_diff_s and confirmed_ratio >= 0.80:
            ordered_conf = sorted(confirmed)
            for idx_c, (cs, ce) in enumerate(ordered_conf):
                if (ce - cs) < 4.0:
                    continue
                delta = first_lrc - cs
                if -max_onset_diff_s <= delta <= max(1.65, max_onset_diff_s):
                    earlier_all_brief = all((pe - ps) < 6.0 for ps, pe in ordered_conf[:idx_c])
                    if earlier_all_brief:
                        matched_main_onset = cs
                        break
        if matched_main_onset is None:
            info["reason"] = "onset_mismatch"
            return False, info, probe
        info["matched_vocal_block_onset"] = round(matched_main_onset, 3)
        info["onset_diff"] = round(abs(first_lrc - matched_main_onset), 3)

    if ratio < min_voiced_ratio:
        info["reason"] = "low_voiced_overlap"
        return False, info, probe

    info["verified"] = True
    info["reason"] = "ok"
    return True, info, probe


def _verify_full_song_lrc_coverage(
    cues: list[dict],
    vad_spans: Optional[list[tuple[float, float]]],
    *,
    check_second_half: bool = False,
) -> tuple[bool, dict[str, Any]]:
    """Reject truncated, partial, or second-half-drifted LRC files using full-song Silero VAD spans."""
    if not cues or not vad_spans:
        return True, {}
    sustained = [(float(s), float(e)) for s, e in vad_spans if (float(e) - float(s)) >= 1.2]
    if not sustained:
        return True, {}

    def _span_overlap(a: float, b: float, intervals: list[tuple[float, float]]) -> float:
        if b <= a:
            return 0.0
        return sum(max(0.0, min(b, ie) - max(a, is_)) for is_, ie in intervals)

    cue_intervals = [(float(c["start"]), float(c["end"])) for c in cues if float(c["end"]) > float(c["start"])]
    if not cue_intervals:
        return False, {"reason": "lrc_empty_intervals"}

    # 1. Truncated tail check (e.g. LRC stops 45s early while final chorus is still singing)
    last_cue_end = max(e for _, e in cue_intervals)
    last_vocal_end = max(e for _, e in sustained)
    if (last_vocal_end - last_cue_end) > 20.0:
        tail_vocal = _span_overlap(last_cue_end + 1.0, last_vocal_end, sustained)
        if tail_vocal >= 6.0:
            return False, {
                "reason": "lrc_truncated_tail",
                "last_cue_end": round(last_cue_end, 2),
                "last_vocal_end": round(last_vocal_end, 2),
                "uncovered_tail_vocal": round(tail_vocal, 2),
            }

    # 2. Overall sustained-vocal coverage across full song
    total_vocal = sum(e - s for s, e in sustained)
    if total_vocal >= 20.0:
        covered_vocal = sum(
            min(e - s, _span_overlap(s, e, cue_intervals))
            for s, e in sustained
        )
        cov_ratio = covered_vocal / total_vocal
        if cov_ratio < 0.45:
            return False, {
                "reason": "lrc_low_full_song_coverage",
                "full_vocal_coverage": round(cov_ratio, 3),
            }

    # 3. Large interior missing-verse gap check
    ordered = sorted(cue_intervals, key=lambda pair: pair[0])
    for idx_g in range(1, len(ordered)):
        gap_s = ordered[idx_g - 1][1]
        gap_e = ordered[idx_g][0]
        if (gap_e - gap_s) >= 20.0:
            gap_vocal = _span_overlap(gap_s + 0.5, gap_e - 0.5, sustained)
            if gap_vocal >= 16.0:
                return False, {
                    "reason": "lrc_missing_verse_gap",
                    "gap_start": round(gap_s, 1),
                    "gap_end": round(gap_e, 1),
                    "gap_vocal": round(gap_vocal, 1),
                }

    # 4. On CPU (no CUDA FA), also confirm second-half cues (>=60s) still align with audio vocals
    if check_second_half:
        tail_cues = [pair for pair in ordered if pair[0] >= 60.0]
        if len(tail_cues) >= 5:
            hits = 0
            for cs, ce in tail_cues:
                dur = max(0.05, ce - cs)
                if _span_overlap(cs, ce, vad_spans) >= min(0.25, dur * 0.25):
                    hits += 1
            tail_ratio = hits / float(len(tail_cues))
            if tail_ratio < 0.40:
                return False, {
                    "reason": "lrc_second_half_drift",
                    "second_half_voiced_ratio": round(tail_ratio, 3),
                }

    return True, {}


def estimate_coarse_lrc_shift(
    cues: list[dict],
    vad_spans: Optional[list[tuple[float, float]]],
    *,
    media_duration: Optional[float] = None,
    max_shift: float = 16.0,
) -> tuple[float, float]:
    """Estimate constant MV intro/outro offset in [-max_shift, +max_shift] using precision+recall F1 (CPU <2ms).

    Returns `(best_shift_seconds, voiced_overlap_ratio)`.
    """
    if not cues or not vad_spans:
        return 0.0, 0.0
    sample = cues[: min(24, len(cues))]
    sample_end = max(float(c["end"]) for c in sample) + max_shift
    ref_vad = [(float(s), float(e)) for s, e in vad_spans if float(s) <= sample_end]
    total_ref_vad = sum(max(0.0, min(sample_end, e) - s) for s, e in ref_vad)
    best_shift = 0.0
    best_score = -1e9
    best_ratio = 0.0
    for step_idx in range(int(-max_shift * 4), int(max_shift * 4) + 1):
        shift = step_idx * 0.25
        voiced = 0.0
        total_d = 0.0
        oob = 0
        shifted_boxes: list[tuple[float, float]] = []
        for cue in sample:
            cs = float(cue["start"]) + shift
            ce = min(cs + 4.5, float(cue["end"]) + shift)
            if cs < -0.35 or (media_duration and cs > media_duration - 0.5):
                oob += 1
                continue
            dur = max(0.2, ce - cs)
            ov = sum(max(0.0, min(ce, ve) - max(cs, vs)) for vs, ve in vad_spans)
            voiced += min(dur, ov)
            total_d += dur
            shifted_boxes.append((max(0.0, cs), ce))
        if total_d <= 0 or oob > max(1, len(sample) // 8):
            continue
        precision = voiced / total_d
        if total_ref_vad > 0.5 and shifted_boxes:
            lo_t = shifted_boxes[0][0]
            hi_t = shifted_boxes[-1][1]
            win_vad = sum(max(0.0, min(hi_t, ve) - max(lo_t, vs)) for vs, ve in ref_vad)
            recall = min(1.0, voiced / max(0.5, win_vad)) if win_vad > 0.5 else precision
            f1 = (2.0 * precision * recall) / max(1e-6, precision + recall)
        else:
            f1 = precision
        score = f1 - 0.003 * abs(shift)
        if score > best_score:
            best_score = score
            best_shift = shift
            best_ratio = precision
    return round(best_shift, 2), round(best_ratio, 3)


def evaluate_lrclib_items(
    song_title_raw: str,
    items: list[dict],
    *,
    effective_query: str = "",
    fetch_reason: str = "ok",
    media_duration: Optional[float] = None,
    wav_path: Optional[str | Path] = None,
    vad_probe_fn=None,
    refine_ends_with_vad: bool = True,
    allow_mv_offset: bool = False,
) -> dict[str, Any]:
    """Score & dual-verify prefetched LRCLIB items (reuses single VAD probe if invoked)."""
    result: dict[str, Any] = {
        "synced_cues": None,
        "spacer_flags": None,
        "plain_lyrics": None,
        "plain_candidates": [],
        "language": None,
        "track_name": "",
        "artist_name": "",
        "verification": {},
        "vad_probe": None,
        "requires_strict_fa": False,
        "coarse_shift": 0.0,
    }
    if not items:
        result["verification"] = {"reason": fetch_reason}
        return result

    match_title = effective_query or song_title_raw
    scored = []
    for item in items[:12]:
        if not isinstance(item, dict) or item.get("instrumental"):
            continue
        s1, d1 = _score_lrclib_candidate(song_title_raw, item, media_duration)
        if match_title != song_title_raw:
            s2, d2 = _score_lrclib_candidate(match_title, item, media_duration)
            score, dur_diff = (s2, d2) if s2 > s1 else (s1, d1)
        else:
            score, dur_diff = s1, d1
        scored.append((score, dur_diff, item))

    if not scored:
        result["verification"] = {"reason": "all_instrumental"}
        return result

    scored.sort(
        key=lambda row: (
            row[0],
            1 if row[2].get("syncedLyrics") else 0,
            -(row[1] if row[1] is not None else 999.0),
        ),
        reverse=True,
    )

    plain_candidates: list[dict[str, Any]] = []
    for score, dur_diff, item in scored:
        if score < 0.30:
            break
        plain = str(item.get("plainLyrics") or "").strip()
        if not plain and item.get("syncedLyrics"):
            parsed_tmp = parse_lrc_text(str(item.get("syncedLyrics") or ""))
            plain = "\n".join(c["text"] for c in parsed_tmp)
        if plain and _script_compatible(song_title_raw, plain):
            plain_candidates.append({
                "plain_lyrics": plain,
                "track_name": str(item.get("trackName") or ""),
                "artist_name": str(item.get("artistName") or ""),
                "score": round(score, 3),
            })
            if not result["plain_lyrics"] and score >= 0.35:
                result["plain_lyrics"] = plain
                result["track_name"] = str(item.get("trackName") or "")
                result["artist_name"] = str(item.get("artistName") or "")
        if len(plain_candidates) >= 5:
            break
    result["plain_candidates"] = plain_candidates

    if _is_derivative_performance(song_title_raw):
        # Covers/remixes/medleys/live/short edits have different timing/arrangement from the studio master.
        # Keep `plain_lyrics` / `plain_candidates` so Whisper ASR snaps wording onto official lyrics cleanly!
        result["verification"] = {"reason": "derivative_performance_skip_synced"}
        return result

    cached_probe = None
    cached_full_spans = None
    cached_strict_spans = None
    max_dur_diff = 16.0 if (allow_mv_offset and wav_path is not None) else 2.0
    # Prefer qualifying (score >= 0.45) exact-duration synced candidates ahead of MV-offset candidates,
    # so unrelated same-duration low-score hits never crowd out a genuine MV match.
    all_synced_scored = [row for row in scored if str(row[2].get("syncedLyrics") or "").strip()]
    synced_scored = [row for row in all_synced_scored if row[0] >= 0.45]
    if not synced_scored and all_synced_scored:
        result["verification"] = {"reason": "low_metadata_score", "score": round(all_synced_scored[0][0], 3)}
    synced_scored.sort(
        key=lambda row: (
            1 if (row[1] is not None and row[1] <= 2.0) else 0,
            row[0],
            -(row[1] if row[1] is not None else 999.0),
        ),
        reverse=True,
    )
    for score, dur_diff, item in synced_scored[:6]:
        synced_raw = str(item.get("syncedLyrics") or "").strip()
        if not synced_raw:
            continue
        if score < 0.45:
            result["verification"] = {"reason": "low_metadata_score", "score": round(score, 3)}
            continue
        if media_duration is None or dur_diff is None or dur_diff > max_dur_diff:
            result["verification"] = {
                "reason": "duration_mismatch",
                "score": round(score, 3),
                "duration_diff": round(dur_diff, 2) if dur_diff is not None else None,
            }
            continue
        parse_dur = (float(media_duration) + 18.0) if dur_diff > 2.0 else media_duration
        cues, spacer_flags = _parse_lrc_with_spacer_flags(synced_raw, media_duration=parse_dur)
        if len(cues) < 3:
            result["verification"] = {"reason": "too_few_parsed_cues"}
            continue
        joined_text = "\n".join(c["text"] for c in cues)
        if not _script_compatible(song_title_raw, joined_text):
            result["verification"] = {"reason": "script_mismatch"}
            continue
        used_mv_coarse = False
        coarse_shift = 0.0
        if wav_path is not None:
            ok = False
            vad_info: dict[str, Any] = {}
            if dur_diff <= 2.0:
                ok, vad_info, cached_probe = verify_synced_cues_against_audio(
                    cues,
                    wav_path,
                    vad_probe_fn=vad_probe_fn,
                    prefetched_probe=cached_probe,
                )
                result["vad_probe"] = cached_probe
            if not ok and allow_mv_offset and vad_probe_fn is None:
                if cached_full_spans is None:
                    cached_full_spans, cached_strict_spans = _full_song_dual_vocal_spans(wav_path)
                coarse_shift, ov_ratio = estimate_coarse_lrc_shift(
                    cues,
                    cached_full_spans,
                    media_duration=media_duration,
                )
                if ov_ratio >= 0.58:
                    shifted_cues = []
                    shifted_spacers = []
                    for c_idx, c_item in enumerate(cues):
                        ns = round(float(c_item["start"]) + coarse_shift, 3)
                        ne = round(float(c_item["end"]) + coarse_shift, 3)
                        if ns >= float(media_duration) - 0.35 or ne <= 0.15:
                            continue
                        ns = max(0.0, ns)
                        ne = min(round(float(media_duration), 3), max(ns + 0.15, ne))
                        shifted_cues.append(dict(c_item, start=ns, end=ne))
                        shifted_spacers.append(bool(spacer_flags[c_idx]) if c_idx < len(spacer_flags) else False)
                    if len(shifted_cues) >= max(3, int(len(cues) * 0.90)):
                        cues = shifted_cues
                        spacer_flags = shifted_spacers
                        ok = True
                        used_mv_coarse = True
                        vad_info = {
                            "verified": True,
                            "reason": "mv_coarse_shifted_for_cuda_fa",
                            "coarse_shift": coarse_shift,
                            "voiced_ratio": ov_ratio,
                        }
            # Full-song vocal-coverage & second-half drift gate using strict VAD (0.48)
            # (computed in the same single ONNX pass when MV coarse shift ran, or lazily once here).
            if ok and vad_probe_fn is None:
                if cached_strict_spans is None:
                    if refine_ends_with_vad and not used_mv_coarse:
                        cached_full_spans, cached_strict_spans = _full_song_dual_vocal_spans(wav_path)
                    else:
                        cached_strict_spans = _full_song_strict_vocal_spans(wav_path)
                cov_ok, cov_diag = _verify_full_song_lrc_coverage(
                    cues,
                    cached_strict_spans,
                    check_second_half=not allow_mv_offset,
                )
                if not cov_ok:
                    ok = False
                    vad_info.update(cov_diag)
                    vad_info["verified"] = False
            vad_info["score"] = round(score, 3)
            vad_info["duration_diff"] = round(dur_diff, 2)
            result["verification"] = vad_info
            if not ok:
                continue
            if vad_probe_fn is None and refine_ends_with_vad and not used_mv_coarse:
                cues = refine_lrc_ends_with_audio(
                    cues,
                    wav_path,
                    media_duration=media_duration,
                    spacer_flags=spacer_flags,
                    vad_spans=cached_full_spans,
                )
        else:
            result["verification"] = {
                "verified": True,
                "reason": "metadata_and_duration_only",
                "score": round(score, 3),
                "duration_diff": round(dur_diff, 2),
            }

        result["synced_cues"] = cues
        result["spacer_flags"] = spacer_flags
        result["language"] = detect_text_language(joined_text)
        result["track_name"] = str(item.get("trackName") or "")
        result["artist_name"] = str(item.get("artistName") or "")
        result["requires_strict_fa"] = used_mv_coarse
        result["coarse_shift"] = coarse_shift
        if not result["plain_lyrics"]:
            result["plain_lyrics"] = joined_text
        return result

    return result


def lookup_lrclib(
    song_title_raw: str,
    media_duration: Optional[float] = None,
    *,
    wav_path: Optional[str | Path] = None,
    timeout: float = 2.2,
    http_get=None,
    vad_probe_fn=None,
) -> dict[str, Any]:
    """Query LRCLIB.net with zero API keys and strict dual verification."""
    items, effective_query, reason = fetch_lrclib_items(
        song_title_raw,
        timeout=timeout,
        http_get=http_get,
    )
    return evaluate_lrclib_items(
        song_title_raw,
        items,
        effective_query=effective_query,
        fetch_reason=reason,
        media_duration=media_duration,
        wav_path=wav_path,
        vad_probe_fn=vad_probe_fn,
    )
