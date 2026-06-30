"""Small dependency-free environment-file loader.

Real credentials belong in the ignored project ``.env`` file or the process
environment, never in tracked source files.
"""

from __future__ import annotations

import os
from pathlib import Path


def load_project_env() -> Path | None:
    """Load missing values from CLICKY_ENV_FILE or the project-root .env."""
    override = os.environ.get("CLICKY_ENV_FILE")
    path = Path(override).expanduser() if override else Path(__file__).resolve().parents[2] / ".env"
    if not path.is_file():
        return None

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] == value[-1:] and value[:1] in {"'", '"'}:
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
    return path
