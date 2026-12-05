"""Atomic UTF-8 JSON persistence helpers for BoTube configuration files.

Prevents Windows locale encoding mismatches (e.g. cp1252 failing to decode
UTF-8 Vietnamese paths in ``setting.json``) and protects against partial or
0-byte truncated writes if the process terminates mid-save.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


def read_json_utf8(path: str | Path, default: Any = None) -> Any:
    """Read JSON as UTF-8 (with BOM tolerance and legacy cp1252 fallback)."""
    fallback = {} if default is None else default
    p = Path(path)
    if not p.is_file():
        return fallback
    try:
        raw = p.read_bytes()
    except OSError:
        return fallback
    if not raw.strip():
        return fallback

    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")

    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return fallback


def write_json_atomic(
    path: str | Path,
    payload: Any,
    *,
    indent: int = 4,
    ensure_ascii: bool = False,
    retries: int = 5,
) -> Path:
    """Write JSON payload atomically via same-directory temp file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=indent, ensure_ascii=ensure_ascii)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(serialized)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass

        last_err: OSError | None = None
        attempts = max(1, int(retries))
        for attempt in range(attempts):
            try:
                os.replace(str(tmp_path), str(target))
                return target
            except PermissionError as err:
                last_err = err
                if attempt < attempts - 1:
                    time.sleep(0.04)
        if last_err is not None:
            raise last_err
        return target
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
