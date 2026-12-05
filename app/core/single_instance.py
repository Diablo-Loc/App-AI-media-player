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

from PySide6.QtCore import QObject, Signal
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

    def start_listening(self) -> bool:
        """Bind the single-instance local IPC server, clearing any crashed stale socket."""
        if self.is_listening:
            return True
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
            try:
                if client.bytesAvailable() <= 0:
                    client.waitForReadyRead(500)
                raw = bytes(client.read(_MAX_IPC_PAYLOAD_BYTES))
                try:
                    client.write(b"OK\n")
                    client.waitForBytesWritten(300)
                    # Let the peer read ACK and disconnect cleanly before closing Windows named pipe.
                    client.waitForDisconnected(150)
                except Exception:
                    pass
                paths = self._parse_payload(raw)
                self.activation_requested.emit(paths)
            except Exception:
                pass
            finally:
                try:
                    client.disconnectFromServer()
                except Exception:
                    pass
                client.deleteLater()

    @staticmethod
    def _parse_payload(raw: bytes) -> list[str]:
        if not raw:
            return []
        line = raw.splitlines()[0] if raw.splitlines() else raw
        try:
            data = json.loads(line.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            return []
        if not isinstance(data, dict):
            return []
        items = data.get("paths")
        if not isinstance(items, list):
            return []
        return [str(p) for p in items if isinstance(p, str) and p.strip()]

    def close(self) -> None:
        server = self._server
        self._server = None
        if server is None:
            return
        try:
            server.close()
        except Exception:
            pass
        try:
            QLocalServer.removeServer(self.server_name)
        except Exception:
            pass
        server.deleteLater()
