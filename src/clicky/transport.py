"""Cross-platform daemon transport selection.

Linux and macOS use a Unix-domain socket. Native Windows uses a TCP socket
bound only to loopback, so the daemon is never exposed to the local network.
"""

from __future__ import annotations

import os

from .config import load_project_env


def uses_unix_socket() -> bool:
    return os.name != "nt"


def tcp_host() -> str:
    # Deliberately not configurable: the control protocol has no authentication
    # and must never be exposed beyond this machine.
    return "127.0.0.1"


def tcp_port() -> int:
    load_project_env()
    raw = os.environ.get("CLICKY_PORT", "8766")
    try:
        port = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"CLICKY_PORT must be an integer, got: {raw!r}") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError(f"CLICKY_PORT must be between 1 and 65535, got: {port}")
    return port


def description() -> str:
    if uses_unix_socket():
        from .paths import socket_path

        return f"unix:{socket_path()}"
    return f"tcp:{tcp_host()}:{tcp_port()}"
