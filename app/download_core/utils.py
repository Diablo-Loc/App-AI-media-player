import os
import re

_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
})

# Characters illegal in Windows filenames (ASCII + fullwidth equivalents)
_FORBIDDEN_PATTERN = re.compile(r'[\\/:*?"<>|｜／：＊？＂＜＞]')
# Zero-width, bidi override, BOM, and emoji variation selectors that cause subtle OS/FFmpeg issues
_INVISIBLE_PATTERN = re.compile(r'[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufe00-\ufe0f]')
_WHITESPACE_PATTERN = re.compile(r'[\r\n\t\u00a0]+')


def _truncate_utf8_and_chars(text: str, max_chars: int, max_utf8_bytes: int = 200) -> str:
    if len(text) > max_chars:
        text = text[:max_chars]
    encoded = text.encode("utf-8")
    if len(encoded) > max_utf8_bytes:
        text = encoded[:max_utf8_bytes].decode("utf-8", errors="ignore")
    return text


def sanitize_folder_name(name, *, max_len: int = 150) -> str:
    """Return a clean Windows-safe filename stem preserving readable Unicode/spaces."""
    raw = str(name or "")
    # 1. Normalize line breaks / tabs / NBSP to spaces and drop invisible format chars
    clean_name = _WHITESPACE_PATTERN.sub(" ", raw)
    clean_name = _INVISIBLE_PATTERN.sub("", clean_name)

    # 2. Replace Windows-forbidden characters with '-'
    clean_name = _FORBIDDEN_PATTERN.sub("-", clean_name)

    # 3. Drop remaining control / non-printable characters
    clean_name = "".join(ch for ch in clean_name if ch.isprintable() and ord(ch) >= 32 and ord(ch) != 127)

    # 4. Collapse consecutive hyphens and repeated spaces
    clean_name = re.sub(r"-+", "-", clean_name)
    clean_name = re.sub(r" {2,}", " ", clean_name)

    # 5. Strip leading hyphens/dots/spaces (prevents FFmpeg flag ambiguity) & trailing dots/spaces (illegal on Windows)
    clean_name = clean_name.lstrip("-. ").rstrip(". ")

    # 6. Enforce character & UTF-8 byte ceiling BEFORE final reserved/empty checks
    cap = max(16, int(max_len or 150))
    clean_name = _truncate_utf8_and_chars(clean_name, cap, max_utf8_bytes=max(64, min(200, cap * 3)))
    clean_name = clean_name.lstrip("-. ").rstrip(". ")

    # 7. Handle empty result
    if not clean_name:
        return "Video_Untitled"

    # 8. Guard Windows reserved device names (e.g. CON, NUL, COM1, CON.mp4)
    name_check = clean_name.upper()
    if name_check in _WINDOWS_RESERVED_NAMES or name_check.split(".")[0] in _WINDOWS_RESERVED_NAMES:
        clean_name = f"video_{clean_name}"

    return clean_name


def clamp_filename_for_dir(
    save_path: str,
    name: str,
    *,
    suffix_reserve: int = 52,
    append_suffix: str = "",
) -> str:
    """Ensure ``os.path.join(save_path, name + append_suffix)`` stays safely below Windows MAX_PATH (260 chars)."""
    suffix = str(append_suffix or "")
    base = sanitize_folder_name(name)
    dir_len = len(os.path.abspath(save_path)) if save_path else 0
    # Keep total path + yt-dlp temporary/fragment suffix (.f400.mp4.part-Frag999.part) <= 248 chars
    budget = 248 - dir_len - 1 - max(16, int(suffix_reserve)) - len(suffix)
    max_chars = max(16, min(150 - len(suffix), budget))
    max_utf8 = max(48, 200 - len(suffix.encode("utf-8")))
    if len(base) > max_chars or len(base.encode("utf-8")) > max_utf8:
        base = sanitize_folder_name(base, max_len=max_chars)
        if len(base.encode("utf-8")) > max_utf8:
            base = _truncate_utf8_and_chars(base, max_chars, max_utf8_bytes=max_utf8).lstrip("-. ").rstrip(". ") or "Video_Untitled"
    return f"{base}{suffix}" if suffix else base
