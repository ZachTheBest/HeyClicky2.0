"""Synchronous client the CLI uses to talk to the daemon over its socket."""

from __future__ import annotations

import socket
from typing import Any

from . import protocol
from .paths import socket_path


class DaemonError(Exception):
    pass


class DaemonClient:
    def __init__(self, timeout: float = 30.0) -> None:
        self._path = socket_path()
        self._timeout = timeout

    def is_running(self) -> bool:
        if not self._path.exists():
            return False
        try:
            self.request({"cmd": "ping"})
            return True
        except DaemonError:
            return False

    def request(self, payload: dict[str, Any]) -> Any:
        if not self._path.exists():
            raise DaemonError("daemon is not running (no socket). Start it with: clicky daemon")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self._timeout)
                sock.connect(str(self._path))
                sock.sendall(protocol.encode(payload))
                data = self._recv_line(sock)
        except (ConnectionRefusedError, FileNotFoundError):
            raise DaemonError("could not connect to daemon. Is it running?")
        except socket.timeout:
            raise DaemonError("daemon request timed out")

        response = protocol.decode(data)
        if not response.get("ok"):
            raise DaemonError(response.get("error", "unknown daemon error"))
        return response.get("data")

    @staticmethod
    def _recv_line(sock: socket.socket) -> bytes:
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if chunk.endswith(b"\n"):
                break
        return b"".join(chunks)
