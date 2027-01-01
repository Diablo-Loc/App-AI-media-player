"""Studio-grade download engine helpers: Hi-Fi Opus stream sorting, smart cooldown, cookies & live title/download workers."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from PySide6.QtCore import QThread, Signal

from control.worker_lifecycle import OwnedProcesses
from download_core.download_options import ORIGINAL, QUALITIES, build_download_command, download_options
from download_core.utils import clamp_filename_for_dir, sanitize_folder_name
from download_core.yt_dlp import ensure_ytdlp_exists
from paths import asset_dir, project_root, storage_dir

VALID_COOKIE_BROWSERS = ("", "vault", "edge", "chrome", "brave", "firefox")
DEFAULT_UPDATE_COOLDOWN_SEC = 12 * 3600
FILE_PRINT_PREFIX = "BOTUBE_SAVED_FILE:"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_RE_YOUTUBE_HOST = re.compile(r"(?:^|//)(?:[\w-]+\.)?(?:youtube\.com|youtu\.be|youtube-nocookie\.com)(?:/|\?|$)", re.I)
_RE_COOKIE_ERR = re.compile(
    r"(?:could not copy .*cookie|failed to decrypt with dpapi|cookie database|"
    r"permissionerror.*cookies|browser .*cookie|sign in to confirm)",
    re.I,
)
_RE_THUMB_ERR = re.compile(
    r"(?:embedthumbnail|atomicparsley|thumbnail.*(?:failed|error|convert)|"
    r"postprocessing:.*(?:thumb|webp|mutagen|picture))",
    re.I,
)
_RE_FATAL_UNAVAILABLE = re.compile(
    r"(?:private video|video unavailable|this video has been removed|"
    r"members-only|account associated with this video has been terminated|"
    r"copyright claim|not available in your country|premieres in)",
    re.I,
)
_RE_YT_RETRYABLE = re.compile(
    r"(?:http error 403|403:\s*forbidden|requested format is not available|"
    r"nsig|signature extraction|unable to extract|fragment \d+ not found|"
    r"did not get any data blocks|connection reset|timed out|sign in to confirm)",
    re.I,
)
_LOG_PROGRESS_MIN_INTERVAL_SEC = 0.10


def normalize_quality_choice(quality: str) -> str:
    """Repair legacy UTF-8/latin1 mojibake quality labels and return canonical QUALITIES value."""
    raw = str(quality or "").strip()
    if not raw:
        return ORIGINAL
    if raw in QUALITIES:
        return raw
    for attempt in (raw,):
        cur = attempt
        for _ in range(2):
            try:
                cur = cur.encode("latin1").decode("utf-8")
                if cur in QUALITIES:
                    return cur
            except (UnicodeEncodeError, UnicodeDecodeError):
                break
    low = raw.lower()
    if low.startswith("original"):
        return ORIGINAL
    if "opus" in low:
        return "High (Opus)"
    if "standard" in low or "m4a" in low or "acc" in low or "aac" in low:
        return "Standard (M4A-ACC)"
    if "extreme" in low or "320" in low:
        return "Extreme (320k)"
    if "low" in low or "128" in low:
        return "Low (128k)"
    return ORIGINAL


def normalize_cookies_browser(browser: str) -> str:
    clean = str(browser or "").strip().lower()
    return clean if clean in VALID_COOKIE_BROWSERS else ""


def clean_download_url(raw: str) -> str:
    """Strip accidental quotes/brackets/whitespace around pasted URLs."""
    text = str(raw or "").strip()
    while len(text) >= 2 and (
        (text[0] == '"' and text[-1] == '"')
        or (text[0] == "'" and text[-1] == "'")
        or (text[0] == "<" and text[-1] == ">")
    ):
        text = text[1:-1].strip()
    return text


def is_youtube_url(url: str) -> bool:
    return bool(_RE_YOUTUBE_HOST.search(str(url or "").strip()))


def _dir_is_writable(directory: Path) -> bool:
    """Return True if current user can create & remove files in ``directory`` without elevation."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".botube_write_probe_{os.getpid()}.tmp"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _user_override_ytdlp_path() -> Path:
    """Writable user-space yt-dlp.exe path under app_resources/bin (users-modify in Program Files)."""
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else project_root()
    return app_dir / "app_resources" / "bin" / "yt-dlp.exe"


def resolve_ytdlp_executable() -> Path:
    """Resolve active yt-dlp.exe path for both dev and frozen EXE layouts.

    In frozen installs (e.g. Program Files), prefers a newer user-updated binary in
    ``app_resources/bin/yt-dlp.exe`` when present so 1-click updates work without admin rights.
    """
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        portable_exe = app_dir / "yt-dlp.exe"
        user_exe = _user_override_ytdlp_path()
        user_valid = user_exe.is_file() and user_exe.stat().st_size > 1024 * 1024
        portable_valid = portable_exe.is_file() and portable_exe.stat().st_size > 1024 * 1024
        if user_valid and (not portable_valid or user_exe.stat().st_mtime >= portable_exe.stat().st_mtime):
            return user_exe
        if portable_valid:
            return portable_exe
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            for candidate in (
                Path(meipass) / "yt-dlp.exe",
                Path(meipass) / "app" / "download_core" / "yt-dlp.exe",
            ):
                if candidate.is_file() and candidate.stat().st_size > 1024 * 1024:
                    for dest in (portable_exe, user_exe):
                        try:
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            tmp = dest.with_suffix(".exe.tmp")
                            shutil.copy2(candidate, tmp)
                            os.replace(tmp, dest)
                            return dest
                        except OSError:
                            continue
                    return candidate
        return portable_exe if _dir_is_writable(app_dir) else user_exe
    return Path(__file__).resolve().parent / "yt-dlp.exe"


def resolve_writable_ytdlp_executable() -> Path:
    """Resolve a writable target path for 1-click yt-dlp.exe updates (safe in Program Files)."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        portable_exe = app_dir / "yt-dlp.exe"
        user_exe = _user_override_ytdlp_path()
        # If a user override is already active, keep updating it so it stays authoritative.
        if user_exe.is_file() and user_exe.stat().st_size > 1024 * 1024:
            if not portable_exe.is_file() or user_exe.stat().st_mtime >= portable_exe.stat().st_mtime:
                return user_exe
        if _dir_is_writable(app_dir):
            return portable_exe
        return user_exe
    return Path(__file__).resolve().parent / "yt-dlp.exe"


def resolve_ffmpeg_dir() -> str:
    """Return directory containing ffmpeg.exe so yt-dlp merges/remuxes cleanly without PATH assumptions."""
    candidates = [
        asset_dir("bin"),
        project_root() / "bin",
        project_root() / "app_resources" / "bin",
    ]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(sys.executable).resolve().parent / "bin")
    seen: set[str] = set()
    for folder in candidates:
        key = str(folder).lower()
        if key in seen:
            continue
        seen.add(key)
        if (folder / "ffmpeg.exe").is_file():
            return str(folder)
    return ""


def resolve_js_runtime_arg() -> str:
    """Detect an installed JS runtime (`deno`, `node`, `bun`, `quickjs`) for yt-dlp YouTube EJS decoding."""
    # Prefer deno (yt-dlp default), then node, bun, quickjs.
    for runtime, binary in (("deno", "deno"), ("node", "node"), ("bun", "bun"), ("quickjs", "qjs")):
        found = shutil.which(binary)
        if found and Path(found).is_file():
            return f"{runtime}:{found}"
    if sys.platform == "win32":
        win_fallbacks = (
            ("deno", Path.home() / ".deno" / "bin" / "deno.exe"),
            ("node", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe"),
            ("node", Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs" / "node.exe"),
            ("bun", Path.home() / ".bun" / "bin" / "bun.exe"),
        )
        for runtime, candidate in win_fallbacks:
            if candidate.is_file():
                return f"{runtime}:{candidate}"
    return ""


@contextmanager
def _ephemeral_vault_cookie_file(enabled: bool = True):
    """Decrypt BoTube's DPAPI cookie vault to a short-lived temp file, merge rotations, and securely shred."""
    if not enabled:
        yield ""
        return
    try:
        from core.youtube_online_client import (
            has_cookie_vault,
            merge_rotated_cookie_bytes,
            read_cookie_vault_bytes,
            secure_wipe_file,
        )
    except Exception:
        yield ""
        return

    if not has_cookie_vault():
        yield ""
        return

    try:
        raw = read_cookie_vault_bytes()
    except Exception:
        yield ""
        return

    fd, tmp_path = tempfile.mkstemp(prefix="botube-dlck-", suffix=".txt")
    try:
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        yield tmp_path
    finally:
        try:
            updated = Path(tmp_path).read_bytes()
            if updated and updated != raw and has_cookie_vault():
                merge_rotated_cookie_bytes(updated)
        except OSError:
            pass
        try:
            secure_wipe_file(tmp_path)
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _has_botube_cookie_vault() -> bool:
    try:
        from core.youtube_online_client import has_cookie_vault
        return bool(has_cookie_vault())
    except Exception:
        return False


def format_download_error(raw_error: str, lang: str | None = None) -> str:
    """Turn a raw yt-dlp/OS error line into a concise, actionable localized message."""
    from ui.i18n import tr_pair

    raw = str(raw_error or "").strip()
    low = raw.lower()
    if not raw:
        return tr_pair(
            "Không tải được tệp (kiểm tra link hoặc mạng).",
            "Download failed (check link or network).",
            lang,
        )
    if "could not copy" in low and "cookie" in low:
        return tr_pair(
            "Cookie trình duyệt đang bị khóa (Chrome/Edge đang mở) — hãy dùng Két Cookie BoTube hoặc tắt Cookie.",
            "Browser cookies are locked (Chrome/Edge open) — use BoTube Cookie Vault or turn Cookies off.",
            lang,
        )
    if "dpapi" in low:
        return tr_pair(
            "Chrome/Edge khóa giải mã cookie trên Windows — hãy dùng Két Cookie BoTube trong ⚙️.",
            "Windows Chromium DPAPI blocked cookie decryption — use BoTube Cookie Vault in ⚙️.",
            lang,
        )
    if "private video" in low:
        return tr_pair("Video đang ở chế độ riêng tư (Private).", "Video is private.", lang)
    if "video unavailable" in low or "has been removed" in low:
        return tr_pair("Video không tồn tại hoặc đã bị gỡ.", "Video is unavailable or has been removed.", lang)
    if "sign in to confirm" in low or "age" in low and "confirm" in low:
        return tr_pair(
            "YouTube yêu cầu xác minh tài khoản/tuổi — bật Két Cookie BoTube trong ⚙️.",
            "YouTube requires account/age verification — enable BoTube Cookie Vault in ⚙️.",
            lang,
        )
    if "requested format is not available" in low:
        return tr_pair(
            "Nguồn không có đúng định dạng/độ phân giải đã chọn — thử Original hoặc độ phân giải khác trong ⚙️.",
            "Requested format/resolution unavailable — try Original or another resolution in ⚙️.",
            lang,
        )
    if "http error 403" in low or "403: forbidden" in low:
        return tr_pair(
            "YouTube từ chối luồng (HTTP 403) — thử cập nhật yt-dlp trong Cài đặt hoặc bật Két Cookie.",
            "YouTube rejected stream (HTTP 403) — update yt-dlp in Settings or enable Cookie Vault.",
            lang,
        )
    if "no space left" in low or "errno 28" in low:
        return tr_pair("Ổ đĩa lưu không còn đủ dung lượng trống.", "Destination disk is full.", lang)
    if "permission denied" in low or "errno 13" in low or "winerror 5" in low:
        return tr_pair("Không có quyền ghi vào thư mục lưu hoặc yt-dlp đang bận.", "Write permission denied or yt-dlp binary busy.", lang)
    if "errno 2" in low or "no such file or directory" in low or "filename" in low or "invalid argument" in low:
        return tr_pair(
            "Lỗi tên tệp hoặc đường dẫn quá dài — hãy rút gọn tên video hoặc chọn thư mục gần ổ đĩa hơn.",
            "Filename or path too long — shorten the title or choose a shorter folder path.",
            lang,
        )
    if "timed out" in low or "getaddrinfo" in low or "unable to download webpage" in low:
        return tr_pair("Lỗi kết nối mạng / hết thời gian chờ.", "Network connection error or timeout.", lang)
    short = raw.replace("ERROR:", "").strip()
    if len(short) > 110:
        short = short[:107].rstrip() + "..."
    return tr_pair(f"Lỗi tải: {short}", f"Download error: {short}", lang)


def _update_stamp_path() -> Path:
    return Path(storage_dir()) / "ytdlp-update-state.json"


def should_check_ytdlp_update(
    stamp_path: Path | str | None = None,
    *,
    exe_path: Path | str | None = None,
    cooldown_sec: float = DEFAULT_UPDATE_COOLDOWN_SEC,
    now_ts: float | None = None,
) -> bool:
    if exe_path is not None:
        p_exe = Path(exe_path)
        if not p_exe.is_file() or p_exe.stat().st_size <= 1024 * 1024:
            return True
    target = Path(stamp_path) if stamp_path is not None else _update_stamp_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        last_ts = float(data.get("last_checked_ts", 0.0))
    except (OSError, ValueError, TypeError):
        return True
    now = time.time() if now_ts is None else float(now_ts)
    if last_ts <= 0 or now < last_ts:
        return True
    return (now - last_ts) >= float(cooldown_sec)


def mark_ytdlp_updated(
    stamp_path: Path | str | None = None,
    *,
    now_ts: float | None = None,
) -> None:
    target = Path(stamp_path) if stamp_path is not None else _update_stamp_path()
    now = time.time() if now_ts is None else float(now_ts)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"last_checked_ts": now}), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def audio_advice_text(format_choice: str, quality_choice: str) -> str:
    """Return accurate Studio guidance for audio fidelity and compatibility."""
    q = normalize_quality_choice(quality_choice)
    fmt = str(format_choice or "Video MP4")
    if "Video MKV" in fmt:
        if "Opus" in q:
            return (
                "Chế độ ưu tiên Opus: chọn video sắc nét kèm luồng Opus 48 kHz và đóng gói thẳng MKV "
                "(0% chuyển mã lại — giữ trọn vẹn chi tiết nguồn)."
            )
        return (
            "Chuẩn Hi-Fi khuyên dùng cho BoTube + USB DAC: ưu tiên Opus 48 kHz cao nhất và "
            "đóng gói thẳng MKV (0% nén lại, tối ưu cho giải mã DSP 64-bit)."
        )
    if "Audio" in fmt:
        if q == ORIGINAL:
            return (
                "Tải thẳng tệp âm thanh gốc từ nguồn (ưu tiên Opus .webm/.opus hoặc AAC .m4a), "
                "0% chuyển mã — nghe hay nhất và giữ đúng phổ tần số gốc."
            )
        if "Opus" in q:
            return "Chỉ nhận luồng Opus 48 kHz nguyên bản (không tự chuyển mã). Nếu nguồn thiếu Opus, hãy chọn Original."
        if "Standard" in q:
            return "Chỉ nhận AAC gốc và đóng gói M4A, có ảnh bìa nhúng. Không tự chuyển mã."
        rate = "320 kbps" if "Extreme" in q else "128 kbps"
        return (
            f"Chuyển mã sang MP3 {rate} để phát trên thiết bị cũ. "
            "Lưu ý: tăng lên 320k không khôi phục chi tiết đã mất từ nguồn lossy."
        )
    if q == ORIGINAL:
        return (
            "MP4 ưu tiên âm thanh chất lượng cao nhất (Opus 48 kHz / Premium / Lossless) và hình gốc. "
            "Nếu mở bằng Windows Media Player đời cũ bị mất tiếng, hãy chọn Standard (M4A-ACC)."
        )
    if "Opus" in q:
        return "MP4 ưu tiên luồng Opus 48 kHz nguyên bản (không chuyển sang AAC), thiếu Opus mới dùng luồng khác."
    if "Low" in q:
        return "MP4 chuyển mã audio xuống AAC 128 kbps để tiết kiệm dung lượng; video giữ nguyên bản."
    return (
        "MP4 ưu tiên AAC (M4A) nguyên bản để tương thích mọi thiết bị (TV, điện thoại, xe hơi) "
        "mà không mã hóa lại gây mất chi tiết."
    )


def _format_sort_arg(format_choice: str, quality_choice: str) -> str:
    q = normalize_quality_choice(quality_choice)
    fmt = str(format_choice or "Video MP4")
    if "Audio" in fmt:
        if q == ORIGINAL:
            return "quality,acodec,asr,abr"
        return ""
    if "Opus" in q:
        return "res,acodec:opus,asr,abr"
    if q == ORIGINAL:
        return "res,quality,acodec,asr,abr"
    return ""


def build_studio_download_command(
    executable: str,
    save_path: str,
    name: str,
    link: str,
    options: dict | None = None,
    *,
    auto_title: bool = False,
    cookies_browser: str = "",
    cookies_file: str = "",
    ffmpeg_dir: str = "",
    js_runtime: str | None = None,
    no_embed_thumbnail: bool = False,
    extra_args: list[str] | None = None,
) -> list[str]:
    """Build yt-dlp CLI command on top of DownloadOptions policy with Hi-Fi Opus sorting and safe filenames."""
    raw_opts = dict(options) if isinstance(options, dict) else {}
    dl = dict(download_options(raw_opts))
    fmt = str(dl.get("format", "Video MP4"))
    quality = normalize_quality_choice(dl.get("quality", ORIGINAL))
    res = str(dl.get("resolution", "1080p"))
    normalized_payload = {"download": {"format": fmt, "quality": quality, "resolution": res}}

    base_name = (
        "download"
        if auto_title
        else clamp_filename_for_dir(save_path, str(name or "").strip() or "download")
    )
    cmd = list(build_download_command(executable, save_path, base_name, link, normalized_payload))
    if no_embed_thumbnail:
        cmd = [tok for tok in cmd if tok != "--embed-thumbnail"]

    out_idx = cmd.index("-o")
    prefix = cmd[:out_idx]
    out_tmpl = cmd[out_idx + 1]
    suffix = cmd[out_idx + 2:]

    extras: list[str] = []
    if ffmpeg_dir:
        extras += ["--ffmpeg-location", str(ffmpeg_dir)]
    extras += [
        "--windows-filenames",
        "--concurrent-fragments", "4",
        "--retries", "3",
        "--fragment-retries", "3",
        "--socket-timeout", "20",
        "--newline",
    ]

    rt = resolve_js_runtime_arg() if js_runtime is None else str(js_runtime or "").strip()
    if rt:
        extras += ["--js-runtimes", rt]

    sort_spec = _format_sort_arg(fmt, quality)
    if sort_spec:
        extras += ["-S", sort_spec]

    c_file = str(cookies_file or "").strip()
    if c_file:
        extras += ["--cookies", c_file]
    else:
        browser = normalize_cookies_browser(cookies_browser)
        if browser and browser != "vault":
            extras += ["--cookies-from-browser", browser]

    if extra_args:
        extras += list(extra_args)

    if auto_title:
        # Keep 150B for normal folder paths; tighten only when save_path is deep so Win32 MAX_PATH never trips
        save_len = len(os.path.abspath(save_path)) if save_path and os.path.isabs(save_path) else len(str(save_path or ""))
        title_bytes = 150 if save_len <= 95 else max(48, min(150, 240 - save_len - 48))
        extras += [
            "--no-simulate",
            "--no-quiet",
            "--progress",
            "--encoding",
            "utf-8",
            "--print",
            f"after_move:{FILE_PRINT_PREFIX}%(filepath)s",
        ]
        out_tmpl = os.path.join(save_path, f"%(title).{title_bytes}B.%(ext)s")

    return prefix + extras + ["-o", out_tmpl] + suffix


def _popen_with_lock_retry(cmd: list[str], *, stderr=subprocess.STDOUT, retry_sec: float = 2.4):
    """Spawn yt-dlp.exe cleanly, tolerating transient Windows binary lock immediately after self-update."""
    deadline = time.monotonic() + max(0.0, float(retry_sec))
    while True:
        try:
            return subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=stderr,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def _wait_process_safely(proc, *, stopping: bool = False) -> int:
    try:
        if proc.stdout is not None:
            proc.stdout.close()
    except OSError:
        pass
    try:
        if stopping:
            try:
                return proc.wait(timeout=3)
            except TypeError:
                return proc.wait()
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    return proc.wait(timeout=2)
                except TypeError:
                    return proc.wait()
        return proc.wait()
    except Exception:
        return -1


def _run_ytdlp_update_step(
    ytdlp_exe: Path,
    processes: OwnedProcesses,
    status_signal,
    log_signal,
    *,
    force: bool = False,
    is_running_cb=lambda: True,
    cooldown_sec: float = DEFAULT_UPDATE_COOLDOWN_SEC,
) -> bool:
    if not force and not should_check_ytdlp_update(exe_path=ytdlp_exe, cooldown_sec=cooldown_sec):
        log_signal.emit("ℹ️ Bộ máy yt-dlp đã kiểm tra cập nhật gần đây; bỏ qua bước chờ mạng.")
        return True

    target_exe = ytdlp_exe if _dir_is_writable(ytdlp_exe.parent) else resolve_writable_ytdlp_executable()
    if not _dir_is_writable(target_exe.parent):
        log_signal.emit("ℹ️ Thư mục chứa yt-dlp chỉ đọc (Program Files); bỏ qua tự cập nhật tại chỗ.")
        mark_ytdlp_updated()
        return True

    status_signal.emit("Đang kiểm tra cập nhật yt-dlp...")
    log_signal.emit("🔄 [HỆ THỐNG] Đang kiểm tra cập nhật yt-dlp...")
    # Prefer BoTube's atomic SHA-256 in-process updater (eliminates Windows -U detached binary lock races!)
    try:
        from core.ytdlp_updater import update_ytdlp_one_click

        extra_kw = {"active_exe": ytdlp_exe} if target_exe != ytdlp_exe else {}
        try:
            res = update_ytdlp_one_click(
                target_exe=target_exe,
                progress_cb=lambda vi_msg, _en_msg: log_signal.emit(vi_msg),
                cancel_cb=lambda: not is_running_cb(),
                **extra_kw,
            )
        except TypeError:
            res = update_ytdlp_one_click(
                target_exe=target_exe,
                progress_cb=lambda vi_msg, _en_msg: log_signal.emit(vi_msg),
                cancel_cb=lambda: not is_running_cb(),
            )
        if res.status == "cancelled":
            if res.vi_message:
                log_signal.emit(f"⏹️ {res.vi_message}")
            return False
        if res.status in ("up_to_date", "updated"):
            if is_running_cb():
                mark_ytdlp_updated()
            if res.vi_message:
                log_signal.emit(res.vi_message)
            return True
        if res.vi_message:
            log_signal.emit(f"⚠️ [CẬP NHẬT] {res.vi_message}")
        # Stamp cooldown even on transient offline check failure so every click doesn't stall 15s
        if is_running_cb():
            mark_ytdlp_updated()
        return False
    except Exception as exc:
        log_signal.emit(f"⚠️ [LỖI CẬP NHẬT] {exc}")
        return False


class StudioTitleWorker(QThread):
    """Fetch clean Windows-safe titles via standalone yt-dlp.exe + optional cookies & timeout guard."""

    title_ready_signal = Signal(str)
    row_title_signal = Signal(int, str, bool)
    finished_signal = Signal(int, int)
    status_signal = Signal(str)
    log_signal = Signal(str)
    progress_signal = Signal(int, int)

    def __init__(self, links: list[str], cookies_browser: str = "", force_update: bool = False):
        super().__init__()
        self._processes = OwnedProcesses()
        self.links = [clean_download_url(l) for l in list(links) if clean_download_url(l)]
        self.cookies_browser = normalize_cookies_browser(cookies_browser)
        self.force_update = bool(force_update)
        self.is_running = True
        self.ytdlp_exe = resolve_ytdlp_executable()

    def run(self):
        ok_count = 0
        total = len(self.links)
        try:
            ok_count, total = self._run_titles()
        except Exception as exc:
            self.log_signal.emit(f"🧨 Lỗi bất ngờ khi lấy tên: {exc}")
            self.status_signal.emit(f"❌ Lỗi lấy tên: {exc}")
        finally:
            self._processes.stop()
            self._processes.wait()
            self.finished_signal.emit(ok_count, total)

    def _fetch_single_title(self, link: str, *, cookies_browser: str, cookies_file: str, js_rt: str) -> tuple[int, str, str]:
        cmd = [
            str(self.ytdlp_exe),
            "--no-playlist",
            "--no-warnings",
            "--flat-playlist",
            "--socket-timeout",
            "15",
            "--encoding",
            "utf-8",
            "--print",
            "%(title)s",
        ]
        if js_rt:
            cmd += ["--js-runtimes", js_rt]
        if cookies_file:
            cmd += ["--cookies", cookies_file]
        elif cookies_browser and cookies_browser != "vault":
            cmd += ["--cookies-from-browser", cookies_browser]
        cmd += ["--", link]

        proc = self._processes.track(_popen_with_lock_retry(cmd, stderr=subprocess.PIPE))
        try:
            try:
                stdout_txt, stderr_txt = proc.communicate(timeout=25)
            except TypeError:
                stdout_txt, stderr_txt = proc.communicate()
            return proc.returncode, stdout_txt or "", stderr_txt or ""
        except subprocess.TimeoutExpired:
            self._processes.terminate_process(proc)
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.communicate(timeout=2)
            except Exception:
                pass
            return -1, "", "Hết thời gian chờ lấy tiêu đề (timeout 25s)"
        finally:
            self._processes.release(proc)

    def _run_titles(self):
        if not ensure_ytdlp_exists(
            str(self.ytdlp_exe),
            self.status_signal,
            self.log_signal,
            None,  # Never emit raw byte counts into row progress bar
            cancel_cb=lambda: not self.is_running,
        ):
            self.status_signal.emit("❌ Không thể khởi tạo bộ máy yt-dlp!")
            return 0, len(self.links)

        if self.is_running:
            default_before = resolve_ytdlp_executable()
            updated_ok = _run_ytdlp_update_step(
                self.ytdlp_exe,
                self._processes,
                self.status_signal,
                self.log_signal,
                force=self.force_update,
                is_running_cb=lambda: self.is_running,
            )
            if updated_ok and self.ytdlp_exe == default_before:
                self.ytdlp_exe = resolve_ytdlp_executable()

        js_rt = resolve_js_runtime_arg()
        ok_count = 0
        total = len(self.links)

        with _ephemeral_vault_cookie_file(enabled=(self.cookies_browser == "vault")) as primary_vault_file:
            use_vault = self.cookies_browser == "vault" and bool(primary_vault_file)
            for idx, link in enumerate(self.links):
                if not self.is_running:
                    break
                self.status_signal.emit(f"🔍 Đang lấy tên video {idx + 1}/{total}...")
                try:
                    rc, stdout_txt, stderr_txt = self._fetch_single_title(
                        link,
                        cookies_browser="" if use_vault else self.cookies_browser,
                        cookies_file=primary_vault_file if use_vault else "",
                        js_rt=js_rt,
                    )
                    # If browser cookies failed (Windows Chrome/Edge DPAPI/DB lock), auto-fallback to vault/anonymous!
                    if (
                        rc != 0
                        and self.is_running
                        and self.cookies_browser
                        and self.cookies_browser != "vault"
                        and _RE_COOKIE_ERR.search(stderr_txt or stdout_txt or "")
                    ):
                        self.log_signal.emit("⚠️ Cookie trình duyệt bị khóa trên Windows — tự thử lại không dùng cookie trình duyệt...")
                        with _ephemeral_vault_cookie_file(enabled=True) as fallback_vault_file:
                            rc, stdout_txt, stderr_txt = self._fetch_single_title(
                                link,
                                cookies_browser="",
                                cookies_file=fallback_vault_file or "",
                                js_rt=js_rt,
                            )

                    if rc == 0 and self.is_running:
                        raw_line = next((l.strip() for l in stdout_txt.splitlines() if l.strip()), "")
                        if raw_line:
                            safe_title = sanitize_folder_name(raw_line)
                            self.row_title_signal.emit(idx, safe_title, True)
                            self.title_ready_signal.emit(safe_title)
                            self.log_signal.emit(f"✅ {safe_title}")
                            ok_count += 1
                            continue
                    err_line = next(
                        (l.strip() for l in (stderr_txt or stdout_txt).splitlines() if l.strip()),
                        "Không lấy được tiêu đề",
                    )
                    self.row_title_signal.emit(idx, "", False)
                    self.log_signal.emit(f"❌ Lỗi lấy tên link {idx + 1}: {err_line}")
                except Exception as exc:
                    self.row_title_signal.emit(idx, "", False)
                    self.log_signal.emit(f"❌ Lỗi lấy tên link {idx + 1}: {exc}")

        if self.is_running:
            if ok_count == total:
                self.status_signal.emit(f"✅ Đã lấy xong {ok_count}/{total} tên video.")
            else:
                self.status_signal.emit(
                    f"⚠️ Lấy được {ok_count}/{total} tên (bỏ qua link lỗi — kiểm tra URL hoặc bật Két Cookie trong ⚙️)."
                )
        return ok_count, total

    def stop(self):
        self.is_running = False
        self.requestInterruption()
        self._processes.stop()


class StudioDownloadWorker(QThread):
    """Multi-fragment, audio-preserving downloader with auto-title, smart retries & deterministic cancellation."""

    progress_signal = Signal(int, int)
    fail_signal = Signal(int, int)
    row_result_signal = Signal(int, bool)
    row_error_signal = Signal(int, str)
    resolved_title_signal = Signal(int, str)
    status_signal = Signal(str)
    finished_signal = Signal(int)
    log_signal = Signal(str)

    def __init__(
        self,
        links: list[str],
        names: list[str] | None,
        save_path: str,
        options: dict | None = None,
        *,
        auto_title: bool = False,
        cookies_browser: str = "",
        force_update: bool = False,
    ):
        super().__init__()
        self._processes = OwnedProcesses()
        self.links = [clean_download_url(l) for l in list(links) if clean_download_url(l)]
        self.names = list(names or [])
        self.save_path = save_path
        self.options = options if isinstance(options, dict) else {}
        self.auto_title = bool(auto_title or not self.names)
        self.cookies_browser = normalize_cookies_browser(
            cookies_browser or download_options(self.options).get("cookies_browser", "")
        )
        self.force_update = bool(force_update)
        self.is_running = True
        self.ytdlp_exe = resolve_ytdlp_executable()
        self.ffmpeg_dir = resolve_ffmpeg_dir()

    def run(self):
        success_count = 0
        try:
            success_count = int(self._run_download() or 0)
        except Exception as exc:
            self.log_signal.emit(f"🧨 Ngoại lệ tiến trình tải: {exc}")
            self.status_signal.emit(f"❌ Lỗi tải xuống: {exc}")
        finally:
            self._processes.stop()
            self._processes.wait()
            self.finished_signal.emit(success_count)

    def _exec_ytdlp_attempt(self, idx: int, cmd: list[str]) -> tuple[int, str, str]:
        """Run a single yt-dlp invocation, throttling rapid progress lines and returning (rc, last_error, full_tail)."""
        proc = self._processes.track(_popen_with_lock_retry(cmd, stderr=subprocess.STDOUT))
        last_error = ""
        error_lines: list[str] = []
        last_progress_emit = 0.0
        try:
            for line in iter(proc.stdout.readline, ""):
                if not self.is_running:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
                clean = line.strip()
                if not clean:
                    continue
                if clean.startswith(FILE_PRINT_PREFIX):
                    saved_path = clean[len(FILE_PRINT_PREFIX):].strip()
                    if saved_path:
                        self.resolved_title_signal.emit(idx, Path(saved_path).stem)
                    continue
                if "ERROR:" in clean or "PermissionError" in clean or "Failed to decrypt" in clean:
                    last_error = clean
                    error_lines.append(clean)
                    self.log_signal.emit(clean)
                    continue
                if "[download]" in clean and "%" in clean and "100%" not in clean:
                    now = time.monotonic()
                    if (now - last_progress_emit) < _LOG_PROGRESS_MIN_INTERVAL_SEC:
                        continue
                    last_progress_emit = now
                self.log_signal.emit(clean)
            rc = _wait_process_safely(proc, stopping=not self.is_running)
        finally:
            self._processes.release(proc)
        return rc, last_error, "\n".join(error_lines[-8:])

    def _run_download(self):
        if not ensure_ytdlp_exists(
            str(self.ytdlp_exe),
            self.status_signal,
            self.log_signal,
            None,  # Never feed raw byte counts into video-count progress bar!
            cancel_cb=lambda: not self.is_running,
        ):
            self.status_signal.emit("❌ Không thể tải bộ máy yt-dlp!")
            return 0

        self.progress_signal.emit(0, max(1, len(self.links)))
        dl_opts = download_options(self.options)
        if self.force_update or bool(dl_opts.get("auto_update", True)):
            default_before = resolve_ytdlp_executable()
            updated_ok = _run_ytdlp_update_step(
                self.ytdlp_exe,
                self._processes,
                self.status_signal,
                self.log_signal,
                force=self.force_update,
                is_running_cb=lambda: self.is_running,
            )
            if updated_ok and self.ytdlp_exe == default_before:
                self.ytdlp_exe = resolve_ytdlp_executable()
        if not self.is_running:
            return 0

        fmt_choice = str(dl_opts.get("format", "Video MP4"))
        res_choice = str(dl_opts.get("resolution", "1080p"))
        quality_choice = normalize_quality_choice(dl_opts.get("quality", ORIGINAL))
        js_rt = resolve_js_runtime_arg()

        success_count = 0
        fail_count = 0
        total = len(self.links)
        seen_names: dict[str, int] = {}

        with _ephemeral_vault_cookie_file(enabled=(self.cookies_browser == "vault")) as primary_vault_file:
            use_vault_primary = self.cookies_browser == "vault" and bool(primary_vault_file)
            for idx, link in enumerate(self.links):
                if not self.is_running:
                    break
                raw_name = "" if self.auto_title else (self.names[idx].strip() if idx < len(self.names) else "")
                item_auto_title = self.auto_title or not raw_name
                custom_name = ""
                if not item_auto_title:
                    sanitized = clamp_filename_for_dir(self.save_path, raw_name)
                    key = sanitized.casefold()
                    count = seen_names.get(key, 0) + 1
                    seen_names[key] = count
                    custom_name = clamp_filename_for_dir(
                        self.save_path,
                        sanitized,
                        append_suffix=f" ({count})" if count > 1 else "",
                    )

                display_name = custom_name or f"Link #{idx + 1} (Tự lấy tiêu đề gốc)"
                self.status_signal.emit(f"Đang tải ({idx + 1}/{total}): {display_name}")
                self.log_signal.emit(f"\n📥 BẮT ĐẦU TẢI {idx + 1}/{total}: {display_name}")
                self.log_signal.emit(f"⚙️ Cấu hình: {fmt_choice} | {res_choice} | {quality_choice}")

                def _make_cmd(*, ck_browser: str, ck_file: str, no_thumb: bool = False, extra: list[str] | None = None):
                    return build_studio_download_command(
                        str(self.ytdlp_exe),
                        self.save_path,
                        custom_name,
                        link,
                        self.options,
                        auto_title=item_auto_title,
                        cookies_browser=ck_browser,
                        cookies_file=ck_file,
                        ffmpeg_dir=self.ffmpeg_dir,
                        js_runtime=js_rt,
                        no_embed_thumbnail=no_thumb,
                        extra_args=extra,
                    )

                active_ck_browser = "" if use_vault_primary else self.cookies_browser
                active_ck_file = primary_vault_file if use_vault_primary else ""
                cmd = _make_cmd(ck_browser=active_ck_browser, ck_file=active_ck_file)

                try:
                    rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)

                    # Smart Retry 1: Browser cookie DPAPI / locked Chrome-Edge DB -> lazily try Vault or anonymous
                    if (
                        rc != 0
                        and self.is_running
                        and active_ck_browser
                        and active_ck_browser != "vault"
                        and _RE_COOKIE_ERR.search(err_blob)
                    ):
                        self.status_signal.emit(
                            f"⚠️ Cookie {active_ck_browser} bị khóa — đang thử lại ({idx + 1}/{total})..."
                        )
                        self.log_signal.emit(
                            "⚠️ Cookie trình duyệt bị khóa trên Windows (DPAPI/DB lock) — tự chuyển sang Két Cookie / tải ẩn danh..."
                        )
                        active_ck_browser = ""
                        active_ck_file = ""
                        with _ephemeral_vault_cookie_file(enabled=True) as fallback_vault:
                            cmd = _make_cmd(ck_browser="", ck_file=fallback_vault or "")
                            rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)

                    # Smart Retry 2: Thumbnail embedding postprocess failed -> keep exact audio/video quality, skip embed-thumbnail
                    if (
                        rc != 0
                        and self.is_running
                        and "--embed-thumbnail" in cmd
                        and _RE_THUMB_ERR.search(err_blob)
                    ):
                        self.status_signal.emit(
                            f"🔄 Lỗi nhúng ảnh bìa — đang thử lại không nhúng ảnh ({idx + 1}/{total})..."
                        )
                        self.log_signal.emit("⚠️ Lỗi nhúng thumbnail — tự thử lại giữ nguyên chất lượng gốc...")
                        cmd = _make_cmd(ck_browser=active_ck_browser, ck_file=active_ck_file, no_thumb=True)
                        rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)

                    # Smart Retry 3: YouTube transient 403 / format / client extraction failure (skip truly private/deleted)
                    if (
                        rc != 0
                        and self.is_running
                        and is_youtube_url(link)
                        and not _RE_FATAL_UNAVAILABLE.search(err_blob)
                        and _RE_YT_RETRYABLE.search(err_blob)
                    ):
                        self.status_signal.emit(
                            f"🔄 YouTube phản hồi lỗi tạm thời — đang thử luồng dự phòng ({idx + 1}/{total})..."
                        )
                        self.log_signal.emit("🔄 Thử lại YouTube bằng client dự phòng (android_vr/web_safari)...")
                        # On 'sign in' errors try vault if available; on 403/format stripping try anonymous!
                        if "sign in" in err_blob.lower():
                            if active_ck_file:
                                cmd = _make_cmd(
                                    ck_browser="",
                                    ck_file=active_ck_file,
                                    no_thumb=bool(_RE_THUMB_ERR.search(err_blob)),
                                    extra=["--extractor-args", "youtube:player_client=android_vr,web_safari,web"],
                                )
                                rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)
                            else:
                                with _ephemeral_vault_cookie_file(enabled=True) as retry_vault:
                                    cmd = _make_cmd(
                                        ck_browser="",
                                        ck_file=retry_vault or "",
                                        no_thumb=bool(_RE_THUMB_ERR.search(err_blob)),
                                        extra=["--extractor-args", "youtube:player_client=android_vr,web_safari,web"],
                                    )
                                    rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)
                        else:
                            cmd = _make_cmd(
                                ck_browser="",
                                ck_file="",
                                no_thumb=bool(_RE_THUMB_ERR.search(err_blob)),
                                extra=["--extractor-args", "youtube:player_client=android_vr,web_safari,web"],
                            )
                            rc, last_err, err_blob = self._exec_ytdlp_attempt(idx, cmd)

                    if rc == 0 and self.is_running:
                        success_count += 1
                        self.progress_signal.emit(success_count, total)
                        self.row_result_signal.emit(idx, True)
                        self.log_signal.emit(f"✅ THÀNH CÔNG: {display_name}")
                    elif self.is_running:
                        fail_count += 1
                        err_text = last_err or f"exit {rc}"
                        self.fail_signal.emit(fail_count, total)
                        self.row_result_signal.emit(idx, False)
                        self.row_error_signal.emit(idx, err_text)
                        self.log_signal.emit(f"❌ THẤT BẠI: {display_name} ({err_text})")
                except Exception as exc:
                    fail_count += 1
                    self.fail_signal.emit(fail_count, total)
                    self.row_result_signal.emit(idx, False)
                    self.row_error_signal.emit(idx, str(exc))
                    self.log_signal.emit(f"🧨 NGOẠI LỆ: {exc}")

        return success_count

    def stop(self):
        self.is_running = False
        self.requestInterruption()
        self._processes.stop()
