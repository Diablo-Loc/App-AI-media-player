"""Safe storage & cache inspection/cleanup helper for BoTube Settings Studio.

Safety invariants:
- Pure Python stdlib (`json`, `os`, `pathlib`, `dataclasses`): zero heavy imports.
- NEVER deletes user data: subtitles/, audio-effects.json, setting.json,
  playback-volume.json, win-mixer-volume.json, user_collections.json,
  library_cache.json, or youtube-online-profile.json are strictly read-only/untouched.
- Smart Clean removes ONLY temporary files, 0-byte legacy DB remnants, and orphan
  thumbnails no longer referenced by the user's current media library or collections.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class StorageCacheReport:
    thumbnails_total_bytes: int = 0
    thumbnails_total_files: int = 0
    thumbnails_orphan_bytes: int = 0
    thumbnails_orphan_files: int = 0
    lyrics_cache_bytes: int = 0
    lyrics_cache_files: int = 0
    online_subs_bytes: int = 0
    online_subs_files: int = 0
    temp_bytes: int = 0
    temp_files: int = 0

    @property
    def total_bytes(self) -> int:
        return (
            self.thumbnails_total_bytes
            + self.lyrics_cache_bytes
            + self.online_subs_bytes
            + self.temp_bytes
        )

    @property
    def cleanable_bytes(self) -> int:
        return self.thumbnails_orphan_bytes + self.temp_bytes

    @property
    def cleanable_files(self) -> int:
        return self.thumbnails_orphan_files + self.temp_files


@dataclass(frozen=True)
class CacheCleanupResult:
    removed_files: int
    freed_bytes: int
    after: StorageCacheReport


def format_bytes_human(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024.0:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024.0 * 1024.0):.1f} MB"
    return f"{n / (1024.0 * 1024.0 * 1024.0):.2f} GB"


def _collect_referenced_thumbnail_names(storage_root: Path) -> tuple[set[str], bool]:
    """Read library_cache.json & user_collections.json defensively to find live thumbnail filenames.

    Returns ``(names, library_index_valid)`` where ``library_index_valid`` is True ONLY when
    ``library_cache.json`` exists AND parsed as a valid JSON object — preventing a transient
    read/parse error from wiping 100% of ``storage/thumbnails/``.
    """
    names: set[str] = set()
    library_index_valid = False

    def _add_val(val) -> None:
        if isinstance(val, str) and val.strip():
            try:
                names.add(Path(val).name.lower())
            except Exception:
                pass

    def _walk(obj) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("thumbnail", "thumb", "thumbnail_path", "cover", "cover_path"):
                    _add_val(v)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for it in obj:
                _walk(it)

    collections_file = storage_root / "user_collections.json"
    collections_ok = not collections_file.is_file()
    for fname in ("library_cache.json", "user_collections.json"):
        p = storage_root / fname
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _walk(data)
                if fname == "library_cache.json":
                    library_index_valid = True
                elif fname == "user_collections.json":
                    collections_ok = True
        except Exception:
            if fname == "library_cache.json":
                library_index_valid = False
            elif fname == "user_collections.json":
                collections_ok = False
    return names, (library_index_valid and collections_ok)


def _iter_regular_files(directory: Path):
    if not directory.is_dir():
        return
    try:
        for entry in directory.rglob("*"):
            try:
                if entry.is_file() and not entry.is_symlink():
                    yield entry
            except OSError:
                continue
    except OSError:
        return


def _safe_size(path: Path) -> int:
    try:
        return max(0, int(path.stat().st_size))
    except OSError:
        return 0


def inspect_storage_cache(storage_root: Path) -> StorageCacheReport:
    """Inspect BoTube's storage/ cache footprint without modifying any files."""
    root = Path(storage_root)
    if not root.is_dir():
        return StorageCacheReport()

    referenced, library_index_valid = _collect_referenced_thumbnail_names(root)

    thumb_total_b = 0
    thumb_total_n = 0
    thumb_orphan_b = 0
    thumb_orphan_n = 0
    for f in _iter_regular_files(root / "thumbnails"):
        low_name = f.name.lower()
        if low_name.startswith(".") or ".tmp." in low_name or low_name.endswith(".tmp"):
            continue
        sz = _safe_size(f)
        thumb_total_b += sz
        thumb_total_n += 1
        # Only mark thumbnails as orphan when library_cache.json & user_collections.json parsed cleanly
        if library_index_valid and low_name not in referenced:
            thumb_orphan_b += sz
            thumb_orphan_n += 1

    lyrics_b = 0
    lyrics_n = 0
    lrc_file = root / "lrclib-cache.json"
    if lrc_file.is_file():
        lyrics_b = _safe_size(lrc_file)
        lyrics_n = 1

    online_sub_b = 0
    online_sub_n = 0
    for f in _iter_regular_files(root / "youtube_online_subs"):
        online_sub_b += _safe_size(f)
        online_sub_n += 1

    temp_b = 0
    temp_n = 0
    for sub in ("temp", "audio-playback-cache"):
        for f in _iter_regular_files(root / sub):
            temp_b += _safe_size(f)
            temp_n += 1
    legacy_db = root / "media_library.db"
    if legacy_db.is_file() and _safe_size(legacy_db) == 0:
        temp_n += 1

    return StorageCacheReport(
        thumbnails_total_bytes=thumb_total_b,
        thumbnails_total_files=thumb_total_n,
        thumbnails_orphan_bytes=thumb_orphan_b,
        thumbnails_orphan_files=thumb_orphan_n,
        lyrics_cache_bytes=lyrics_b,
        lyrics_cache_files=lyrics_n,
        online_subs_bytes=online_sub_b,
        online_subs_files=online_sub_n,
        temp_bytes=temp_b,
        temp_files=temp_n,
    )


def cleanup_safe_cache(
    storage_root: Path,
    *,
    include_all_thumbnails: bool = False,
) -> CacheCleanupResult:
    """Safely remove temp files, 0-byte legacy DB remnants, and orphan thumbnails."""
    root = Path(storage_root)
    if not root.is_dir():
        return CacheCleanupResult(0, 0, StorageCacheReport())

    removed = 0
    freed = 0

    def _unlink_file(p: Path) -> None:
        nonlocal removed, freed
        sz = _safe_size(p)
        try:
            p.unlink()
            removed += 1
            freed += sz
        except OSError:
            pass

    # 1. Temp & transient playback cache directories
    for sub in ("temp", "audio-playback-cache"):
        for f in list(_iter_regular_files(root / sub)):
            _unlink_file(f)

    # 2. Legacy 0-byte media_library.db stub (never delete if non-empty!)
    legacy_db = root / "media_library.db"
    if legacy_db.is_file() and _safe_size(legacy_db) == 0:
        _unlink_file(legacy_db)

    # 3. Orphan thumbnails (or all thumbnails if explicitly requested)
    referenced, library_index_valid = _collect_referenced_thumbnail_names(root)
    if include_all_thumbnails or library_index_valid:
        for f in list(_iter_regular_files(root / "thumbnails")):
            low_name = f.name.lower()
            if not include_all_thumbnails and (low_name.startswith(".") or ".tmp." in low_name or low_name.endswith(".tmp")):
                continue
            if include_all_thumbnails or (low_name not in referenced):
                _unlink_file(f)

    return CacheCleanupResult(
        removed_files=removed,
        freed_bytes=freed,
        after=inspect_storage_cache(root),
    )
