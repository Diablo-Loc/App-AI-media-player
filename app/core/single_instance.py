"""Single-instance IPC guard & CLI file-argument helper for BoTube.

Prevents launching duplicate BoTube windows (which would contend over WASAPI
Exclusive/Shared devices and JSON storage) while enabling seamless Windows
"Open with BoTube" / double-click file opening via ``QLocalServer``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Iterable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

DEFAULT_SERVER_NAME = "BoTube.MediaPlayer.1.SingleInstance"
_MAX_IPC_PAYLOAD_BYTES = 65536


def extract_cli_media_paths(
    argv: Iterable[str],
    *,
    supported_exts: Iterable[str] | None = None,
) -> list[str]:
    """Return deduplicated existing local media files or directories from CLI argv[1:]."""
    if supported_exts is None:
        from core.media_library import SUPPORTED_EXTS
        exts = {str(e).lower() for e in SUPPORTED_EXTS}
    else:
        exts = {str(e).lower() for e in supported_exts}

    args = list(argv)
    if len(args) <= 1:
        return []

    seen: set[str] = set()
    resolved: list[str] = []
    for raw in args[1:]:
        arg = str(raw or "").strip().strip('"')
        if not arg or arg.startswith("-"):
            continue
        try:
            p = Path(arg).expanduser()
            if not p.exists():
                continue
            abs_str = str(p.resolve())
        except OSError:
            continue
        if p.is_file() and p.suffix.lower() not in exts:
            continue
        if not (p.is_dir() or p.is_file()):
            continue
        key = os.path.normcase(abs_str)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(abs_str)
    return resolved


class SingleInstanceBridge(QObject):
    """Coordinates single-instance activation and external file handoff over Qt local IPC."""

    activation_requested = Signal(list)

    def __init__(self, server_name: str = DEFAULT_SERVER_NAME, parent: QObject | None = None):
        super().__init__(parent)
        self.server_name = str(server_name or DEFAULT_SERVER_NAME).strip() or DEFAULT_SERVER_NAME
        self._server: QLocalServer | None = None
        self._win_mutex_handle: int | None = None
        self._pending_clients: set[QLocalSocket] = set()
        self._closing: bool = False

    @property
    def is_listening(self) -> bool:
        return self._server is not None and self._server.isListening()

    def try_handoff(self, paths: list[str] | None = None, *, timeout_ms: int = 600) -> bool:
        """If an instance is already running, forward paths + activation and return True."""
        sock = QLocalSocket(self)
        try:
            sock.connectToServer(self.server_name)
            if not sock.waitForConnected(max(50, int(timeout_ms))):
                return False
            payload = {
                "activate": True,
                "paths": [str(p) for p in (paths or []) if str(p or "").strip()],
            }
            encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            if sock.write(encoded) <= 0:
                return False
            wait_ms = max(150, int(timeout_ms))
            # Do NOT call sock.flush() before waitForBytesWritten on Windows QWindowsPipeWriter:
            # waitForBytesWritten starts & awaits the overlapped pipe write cleanly on its own.
            sock.waitForBytesWritten(wait_ms)
            ack = bytes(sock.readAll())
            deadline = time.monotonic() + (wait_ms / 1000.0)
            while b"OK" not in ack:
                rem_ms = int((deadline - time.monotonic()) * 1000.0)
                if rem_ms <= 0:
                    break
                if sock.waitForReadyRead(min(rem_ms, 150)):
                    ack += bytes(sock.readAll())
                else:
                    ack += bytes(sock.readAll())
                    if b"OK" in ack or sock.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                        break
            if b"OK" in ack:
                sock.disconnectFromServer()
                return True
            still_ok = sock.bytesToWrite() == 0 and sock.state() == QLocalSocket.LocalSocketState.ConnectedState
            sock.disconnectFromServer()
            return still_ok
        except Exception:
            return False
        finally:
            try:
                sock.abort()
            except Exception:
                pass
            sock.deleteLater()

    def _acquire_win_mutex(self) -> bool:
        if os.name != "nt":
            return True
        if self._win_mutex_handle is not None:
            return True
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            mutex_name = f"Local\\{self.server_name}.Mutex"
            handle = kernel32.CreateMutexW(None, False, mutex_name)
            if not handle:
                return True
            err = ctypes.get_last_error()
            if err == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                return False
            self._win_mutex_handle = int(handle)
            return True
        except Exception:
            return True

    def _release_win_mutex(self) -> None:
        handle = self._win_mutex_handle
        self._win_mutex_handle = None
        if handle is not None and os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(wintypes.HANDLE(handle))
            except Exception:
                pass

    def start_listening(self) -> bool:
        """Bind the single-instance local IPC server, guarded by a Windows Named Mutex."""
        if self.is_listening:
            return True
        if not self._acquire_win_mutex():
            return False
        try:
            QLocalServer.removeServer(self.server_name)
        except Exception:
            pass
        server = QLocalServer(self)
        try:
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        except Exception:
            pass
        if not server.listen(self.server_name):
            server.deleteLater()
            self._release_win_mutex()
            return False
        server.newConnection.connect(self._handle_new_connection)
        self._server = server
        return True

    def _handle_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            if client is None:
                continue
            self._pending_clients.add(client)
            buf = bytearray()
            done = [False]
            timer = QTimer(client)
            timer.setSingleShot(True)
            timer.setInterval(500)

            def _finalize(c=client, b=buf, flag=done, t=timer) -> None:
                if flag[0]:
                    return
                flag[0] = True
                try:
                    t.stop()
                except RuntimeError:
                    pass
                self._pending_clients.discard(c)
                try:
                    if c.bytesAvailable() > 0 and len(b) < _MAX_IPC_PAYLOAD_BYTES:
                        b.extend(bytes(c.read(_MAX_IPC_PAYLOAD_BYTES - len(b))))
                except Exception:
                    pass
                if self._closing:
                    try:
                        c.abort()
                    except Exception:
                        pass
                    c.deleteLater()
                    return
                parsed = self._parse_payload(bytes(b))
                if parsed is not None:
                    try:
                        c.write(b"OK\n")
                        c.flush()
                    except Exception:
                        pass
                    self.activation_requested.emit(parsed)
                try:
                    c.disconnectFromServer()
                except Exception:
                    pass
                c.deleteLater()

            def _on_ready(c=client, b=buf, flag=done, fin=_finalize) -> None:
                if flag[0]:
                    return
                try:
                    rem = _MAX_IPC_PAYLOAD_BYTES - len(b)
                    if rem > 0:
                        b.extend(bytes(c.read(rem)))
                    if b"\n" in b or len(b) >= _MAX_IPC_PAYLOAD_BYTES:
                        fin()
                except Exception:
                    fin()

            timer.timeout.connect(_finalize)
            client.readyRead.connect(_on_ready)
            client.disconnected.connect(_finalize)
            if client.bytesAvailable() > 0:
                _on_ready()
            if not done[0]:
                timer.start()

    @staticmethod
    def _parse_payload(raw: bytes) -> list[str] | None:
        if not raw or not raw.strip():
            return None
        line = raw.splitlines()[0] if raw.splitlines() else raw
        try:
            data = json.loads(line.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            return None
        if not isinstance(data, dict):
            return None
        items = data.get("paths")
        if not isinstance(items, list):
            return [] if data.get("activate") else None
        return [str(p) for p in items if isinstance(p, str) and p.strip()]

    def close(self) -> None:
        self._closing = True
        for c in list(self._pending_clients):
            try:
                c.blockSignals(True)
                c.abort()
                c.deleteLater()
            except Exception:
                pass
        self._pending_clients.clear()
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
            try:
                QLocalServer.removeServer(self.server_name)
            except Exception:
                pass
            server.deleteLater()
        self._release_win_mutex()
