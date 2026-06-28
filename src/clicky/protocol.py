"""Wire protocol for daemon <-> CLI communication.

One request and one response per connection, each a single line of JSON
terminated by a newline. Requests are ``{"cmd": str, ...}``; responses are
``{"ok": bool, "data": <any>}`` or ``{"ok": false, "error": str}``.
"""

from __future__ import annotations

import json
from typing import Any


def encode(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj) + "\n").encode("utf-8")


def decode(line: bytes) -> dict[str, Any]:
    return json.loads(line.decode("utf-8"))


def ok(data: Any = None) -> dict[str, Any]:
    return {"ok": True, "data": data}


def err(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message}
