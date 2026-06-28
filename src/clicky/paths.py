"""Filesystem locations used by the daemon and CLI.

Everything lives under a single home directory (default: ``~/.clicky``) so the
daemon, its socket, logs, and per-agent workspaces are easy to find and clean up.
"""

from __future__ import annotations

import os
from pathlib import Path


def home_dir() -> Path:
    """Root directory for all Clicky state."""
    override = os.environ.get("CLICKY_HOME")
    base = Path(override).expanduser() if override else Path.home() / ".clicky"
    base.mkdir(parents=True, exist_ok=True)
    return base


def socket_path() -> Path:
    return home_dir() / "daemon.sock"


def pid_path() -> Path:
    return home_dir() / "daemon.pid"


def daemon_log_path() -> Path:
    return home_dir() / "daemon.log"


def state_path() -> Path:
    return home_dir() / "state.json"


def workspaces_dir() -> Path:
    d = home_dir() / "workspaces"
    d.mkdir(parents=True, exist_ok=True)
    return d


def agent_workspace(agent_id: str) -> Path:
    d = workspaces_dir() / agent_id
    d.mkdir(parents=True, exist_ok=True)
    return d
