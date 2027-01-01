"""1-click official GitHub SHA-256 verified updater for BoTube's portable yt-dlp.exe.

Security & startup invariants:
- Pure Python stdlib (`urllib.request`, `hashlib`, `hmac`, `subprocess`): zero eager
  imports of `requests`, `urllib3`, or `yt_dlp` so cold startup stays unaffected.
- Strict HTTPS host allowlist on initial requests AND every HTTP redirect hop.
- Mandatory verification against official `SHA2-256SUMS` + Windows PE (`MZ`) header
  + `--version` execution smoke check before atomic swap with `.bak` rollback.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

YTDLP_LATEST_API_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
ALLOWED_YTDLP_HOSTS: frozenset[str] = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
_USER_AGENT = "BoTube-ytdlp-Updater/1.0 (+https://github.com/yt-dlp/yt-dlp)"
_RE_SHA256_LINE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+[* ]?(.+?)\s*$")
_RE_VER_NUMS = re.compile(r"\d+")
_MIN_REAL_EXE_BYTES = 1024 * 1024  # Official yt-dlp.exe is ~15-22 MB
_MAX_EXE_BYTES = 128 * 1024 * 1024  # Hard safety ceiling against runaway responses
_YTDLP_INSTALL_LOCK = threading.Lock()


@dataclass(frozen=True)
class YtdlpReleaseInfo:
    version: str
    exe_url: str
    sha256sums_url: str
    exe_size: int = 0
    release_url: str = ""


@dataclass(frozen=True)
class YtdlpUpdateResult:
    status: str  # "up_to_date" | "updated" | "error"
    old_version: str = ""
    new_version: str = ""
    target_path: str = ""
    vi_message: str = ""
    en_message: str = ""


def is_allowed_https_url(url: str) -> bool:
    """Strictly allow only HTTPS URLs pointing to official GitHub release hosts."""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in ALLOWED_YTDLP_HOSTS


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject any HTTP redirect pointing outside the official GitHub HTTPS allowlist."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, str(newurl or ""))
        if not is_allowed_https_url(target):
            raise ValueError(f"Blocked redirect to untrusted host: {target}")
        return super().redirect_request(req, fp, code, msg, headers, target)


def _open_allowlisted(url: str, *, accept: str = "*/*", timeout: float = 15.0):
    if not is_allowed_https_url(url):
        raise ValueError(f"Refused non-allowlisted URL: {url}")
    opener = urllib.request.build_opener(_AllowlistedRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": accept,
        },
        method="GET",
    )
    return opener.open(req, timeout=timeout)


def resolve_target_ytdlp_path() -> Path:
    """Resolve the active yt-dlp.exe path used by BoTube Downloader & YouTube Online."""
    from download_core.studio_download_engine import resolve_ytdlp_executable

    return resolve_ytdlp_executable()


def resolve_writable_ytdlp_path() -> Path:
    """Resolve a writable destination for 1-click yt-dlp.exe updates (Program Files safe)."""
    from download_core.studio_download_engine import resolve_writable_ytdlp_executable

    return resolve_writable_ytdlp_executable()


def parse_version_tuple(version_str: str) -> tuple[int, ...]:
    nums = [int(tok) for tok in _RE_VER_NUMS.findall(str(version_str or ""))]
    return tuple(nums) if nums else (0,)


def compare_ytdlp_versions(local_ver: str, latest_ver: str) -> int:
    """Return -1 if local < latest, 0 if equal, 1 if local > latest."""
    a = parse_version_tuple(local_ver)
    b = parse_version_tuple(latest_ver)
    n = max(len(a), len(b))
    a_pad = a + (0,) * (n - len(a))
    b_pad = b + (0,) * (n - len(b))
    if a_pad < b_pad:
        return -1
    if a_pad > b_pad:
        return 1
    return 0


def parse_sha256sums(text: str, filename: str = "yt-dlp.exe") -> str:
    """Extract lowercase 64-hex SHA-256 digest for `filename` from official SHA2-256SUMS."""
    target = str(filename or "yt-dlp.exe").strip().lower()
    for line in str(text or "").splitlines():
        m = _RE_SHA256_LINE.match(line)
        if not m:
            continue
        digest = m.group(1).lower()
        name = Path(m.group(2).strip()).name.lower()
        if name == target:
            return digest
    return ""


def get_local_ytdlp_version(exe_path: Path | None = None, *, timeout: float = 8.0) -> str:
    """Return installed yt-dlp.exe version string (e.g. '2026.03.17'), or '' if missing."""
    path = Path(exe_path) if exe_path is not None else resolve_target_ytdlp_path()
    if not path.is_file():
        return ""
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": max(2.0, float(timeout)),
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.run([str(path), "--version"], **kwargs)
        if proc.returncode == 0:
            first_line = (proc.stdout or "").strip().splitlines()
            return first_line[0].strip() if first_line else ""
    except Exception:
        return ""
    return ""


def fetch_latest_ytdlp_release(*, timeout: float = 12.0) -> YtdlpReleaseInfo:
    """Query official yt-dlp GitHub Releases API for latest yt-dlp.exe & SHA2-256SUMS URLs."""
    with _open_allowlisted(
        YTDLP_LATEST_API_URL,
        accept="application/vnd.github+json",
        timeout=timeout,
    ) as resp:
        raw = resp.read(2 * 1024 * 1024)
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    tag = str(payload.get("tag_name") or "").strip().lstrip("vV")
    release_url = str(payload.get("html_url") or "").strip()
    exe_url = ""
    exe_size = 0
    sums_url = ""
    for asset in payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").strip()
        dl_url = str(asset.get("browser_download_url") or "").strip()
        if name == "yt-dlp.exe" and is_allowed_https_url(dl_url):
            exe_url = dl_url
            exe_size = int(asset.get("size") or 0)
        elif name == "SHA2-256SUMS" and is_allowed_https_url(dl_url):
            sums_url = dl_url
    if not tag or not exe_url or not sums_url:
        raise ValueError("Official yt-dlp release metadata missing yt-dlp.exe or SHA2-256SUMS.")
    return YtdlpReleaseInfo(
        version=tag,
        exe_url=exe_url,
        sha256sums_url=sums_url,
        exe_size=exe_size,
        release_url=release_url,
    )


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with Path(file_path).open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_pe_and_sha256(
    file_path: Path,
    expected_sha256: str,
    *,
    strict_min_size: bool = True,
) -> None:
    """Verify binary size, Windows PE ('MZ') header, and official SHA-256 digest."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Missing staged file: {path}")
    size = path.stat().st_size
    if strict_min_size and size < _MIN_REAL_EXE_BYTES:
        raise ValueError(f"Downloaded yt-dlp.exe is unexpectedly small ({size} bytes).")
    if size > _MAX_EXE_BYTES:
        raise ValueError(f"Downloaded yt-dlp.exe exceeds safety ceiling ({size} bytes).")
    with path.open("rb") as fh:
        magic = fh.read(2)
    if magic != b"MZ":
        raise ValueError("Downloaded yt-dlp.exe failed Windows PE ('MZ') header check.")
    expected = str(expected_sha256 or "").strip().lower()
    if len(expected) != 64:
        raise ValueError("Invalid expected SHA-256 digest.")
    actual = compute_file_sha256(path)
    if not hmac.compare_digest(actual, expected):
        raise ValueError(f"SHA-256 mismatch (expected {expected[:12]}..., got {actual[:12]}...).")


def install_verified_ytdlp(
    staged_file: Path,
    target_exe: Path,
    *,
    expected_sha256: str,
    verify_exec: bool = True,
    strict_min_size: bool = True,
) -> str:
    """Verify staged binary and atomically replace `target_exe` with `.bak` rollback safety."""
    staged = Path(staged_file)
    target = Path(target_exe)
    verify_pe_and_sha256(staged, expected_sha256, strict_min_size=strict_min_size)

    verified_ver = ""
    if verify_exec:
        verified_ver = get_local_ytdlp_version(staged, timeout=10.0)
        if not verified_ver:
            raise RuntimeError("Staged yt-dlp.exe failed --version smoke verification.")

    target.parent.mkdir(parents=True, exist_ok=True)
    tid = threading.get_ident()
    same_dir_tmp = target.parent / f".{target.name}.new.{os.getpid()}.{tid}"
    backup_path = target.parent / f".{target.name}.bak.{os.getpid()}.{tid}"
    with _YTDLP_INSTALL_LOCK:
        had_existing = target.is_file()
        try:
            shutil.copy2(staged, same_dir_tmp)
            if had_existing:
                try:
                    if backup_path.exists():
                        backup_path.unlink(missing_ok=True)
                    shutil.copy2(target, backup_path)
                except OSError:
                    pass
            os.replace(same_dir_tmp, target)
        except Exception:
            same_dir_tmp.unlink(missing_ok=True)
            if had_existing and not target.is_file() and backup_path.is_file():
                try:
                    os.replace(backup_path, target)
                except OSError:
                    pass
            raise
        finally:
            same_dir_tmp.unlink(missing_ok=True)
            if target.is_file() and backup_path.is_file():
                backup_path.unlink(missing_ok=True)
    return verified_ver


def _download_to_file(
    url: str,
    dest: Path,
    *,
    timeout: float = 45.0,
    expected_total: int = 0,
    progress_cb: Callable[[str, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> int:
    total_written = 0
    last_reported_mb = -1
    with _open_allowlisted(url, timeout=timeout) as resp:
        hdr_len = resp.headers.get("Content-Length")
        total_bytes = int(hdr_len) if (hdr_len and hdr_len.isdigit()) else int(expected_total or 0)
        with Path(dest).open("wb") as fh:
            while True:
                if cancel_cb is not None and cancel_cb():
                    raise InterruptedError("yt-dlp update cancelled.")
                chunk = resp.read(65536)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > _MAX_EXE_BYTES:
                    raise ValueError("Download exceeded maximum allowed size.")
                fh.write(chunk)
                if progress_cb is not None:
                    mb_now = total_written // (1024 * 1024)
                    if mb_now != last_reported_mb:
                        last_reported_mb = mb_now
                        if total_bytes > 0:
                            pct = min(99, int(round((total_written * 100.0) / total_bytes)))
                            progress_cb(
                                f"Đang tải yt-dlp.exe… {pct}% ({total_written / (1024 * 1024):.1f} MB)",
                                f"Downloading yt-dlp.exe… {pct}% ({total_written / (1024 * 1024):.1f} MB)",
                            )
                        else:
                            progress_cb(
                                f"Đang tải yt-dlp.exe… {total_written / (1024 * 1024):.1f} MB",
                                f"Downloading yt-dlp.exe… {total_written / (1024 * 1024):.1f} MB",
                            )
    return total_written


def update_ytdlp_one_click(
    target_exe: Path | None = None,
    *,
    active_exe: Path | None = None,
    progress_cb: Callable[[str, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> YtdlpUpdateResult:
    """Check, download, SHA-256 verify, and atomically update BoTube's portable yt-dlp.exe."""
    resolved_active = (
        Path(active_exe)
        if active_exe is not None
        else (Path(target_exe) if target_exe is not None else resolve_target_ytdlp_path())
    )
    target = Path(target_exe) if target_exe is not None else resolve_writable_ytdlp_path()
    old_ver = get_local_ytdlp_version(resolved_active)

    if cancel_cb is not None and cancel_cb():
        return YtdlpUpdateResult(
            status="cancelled",
            old_version=old_ver,
            target_path=str(target),
            vi_message="Đã hủy cập nhật yt-dlp.",
            en_message="yt-dlp update cancelled.",
        )

    if progress_cb is not None:
        progress_cb(
            "Đang kiểm tra phiên bản yt-dlp chính thức trên GitHub…",
            "Checking official yt-dlp release on GitHub…",
        )
    try:
        release = fetch_latest_ytdlp_release(timeout=14.0)
    except Exception as err:
        return YtdlpUpdateResult(
            status="error",
            old_version=old_ver,
            target_path=str(target),
            vi_message=f"Không thể kiểm tra bản yt-dlp mới: {err}",
            en_message=f"Could not check latest yt-dlp release: {err}",
        )

    if cancel_cb is not None and cancel_cb():
        return YtdlpUpdateResult(
            status="cancelled",
            old_version=old_ver,
            target_path=str(target),
            vi_message="Đã hủy cập nhật yt-dlp.",
            en_message="yt-dlp update cancelled.",
        )

    if old_ver and compare_ytdlp_versions(old_ver, release.version) >= 0:
        return YtdlpUpdateResult(
            status="up_to_date",
            old_version=old_ver,
            new_version=old_ver,
            target_path=str(target),
            vi_message=f"yt-dlp đã là bản mới nhất ({old_ver}).",
            en_message=f"yt-dlp is already up to date ({old_ver}).",
        )

    if progress_cb is not None:
        progress_cb(
            f"Đã thấy yt-dlp {release.version} · Đang tải mã kiểm tra SHA-256…",
            f"Found yt-dlp {release.version} · Fetching official SHA-256 checksum…",
        )

    tmp_dir = Path(tempfile.mkdtemp(prefix="botube_ytdlp_upd_"))
    try:
        with _open_allowlisted(release.sha256sums_url, timeout=15.0) as resp:
            sums_text = resp.read(512 * 1024).decode("utf-8", errors="replace")
        expected_sha = parse_sha256sums(sums_text, "yt-dlp.exe")
        if not expected_sha:
            raise ValueError("Official SHA2-256SUMS did not contain yt-dlp.exe checksum.")

        staged_exe = tmp_dir / "yt-dlp.exe"
        _download_to_file(
            release.exe_url,
            staged_exe,
            timeout=90.0,
            expected_total=release.exe_size,
            progress_cb=progress_cb,
            cancel_cb=cancel_cb,
        )
        if cancel_cb is not None and cancel_cb():
            raise InterruptedError("yt-dlp update cancelled.")

        if progress_cb is not None:
            progress_cb(
                "Đang xác thực chữ ký SHA-256 và cài đặt an toàn…",
                "Verifying SHA-256 checksum and installing safely…",
            )
        verified_ver = install_verified_ytdlp(
            staged_exe,
            target,
            expected_sha256=expected_sha,
            verify_exec=True,
            strict_min_size=True,
        )
        final_ver = verified_ver or release.version
        old_tag = f"{old_ver} → " if old_ver else ""
        return YtdlpUpdateResult(
            status="updated",
            old_version=old_ver,
            new_version=final_ver,
            target_path=str(target),
            vi_message=f"Đã cập nhật yt-dlp thành công ({old_tag}{final_ver} · SHA-256 hợp lệ).",
            en_message=f"Updated yt-dlp successfully ({old_tag}{final_ver} · SHA-256 verified).",
        )
    except InterruptedError:
        return YtdlpUpdateResult(
            status="cancelled",
            old_version=old_ver,
            new_version=release.version,
            target_path=str(target),
            vi_message="Đã hủy cập nhật yt-dlp.",
            en_message="yt-dlp update cancelled.",
        )
    except PermissionError:
        return YtdlpUpdateResult(
            status="error",
            old_version=old_ver,
            new_version=release.version,
            target_path=str(target),
            vi_message="yt-dlp.exe đang bận (đang tải hoặc phát YouTube). Vui lòng dừng thao tác YouTube rồi thử lại.",
            en_message="yt-dlp.exe is currently busy (active download/stream). Stop YouTube activity and try again.",
        )
    except Exception as err:
        return YtdlpUpdateResult(
            status="error",
            old_version=old_ver,
            new_version=release.version,
            target_path=str(target),
            vi_message=f"Cập nhật yt-dlp thất bại (đã giữ nguyên bản cũ): {err}",
            en_message=f"yt-dlp update failed (previous version preserved): {err}",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
