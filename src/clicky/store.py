"""Tiny JSON-backed persistence so agent state survives daemon restarts."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from .models import AgentRecord, AgentStatus
from .paths import state_path

log = logging.getLogger("clicky.store")


class Store:
    """In-memory registry of agents with a JSON snapshot on disk.

    This is intentionally simple (whole-file rewrite under a lock). It is plenty
    for a first draft running a handful of agents on one machine.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or state_path()
        self._lock = threading.Lock()
        self._agents: dict[str, AgentRecord] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text())
        except json.JSONDecodeError as exc:
            log.warning("ignoring corrupt state file %s: %s", self._path, exc)
            return
        except OSError as exc:
            log.warning("could not read state file %s: %s", self._path, exc)
            return
        for item in raw.get("agents", []):
            rec = AgentRecord.from_dict(item)
            self._agents[rec.id] = rec

    def save(self) -> None:
        with self._lock:
            payload = {"agents": [a.to_dict(include_log=True) for a in self._agents.values()]}
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2))
            tmp.replace(self._path)

    def reconcile_interrupted(self) -> int:
        """Mark work left active by an earlier daemon as stopped."""
        changed = 0
        for record in self._agents.values():
            if record.status in (AgentStatus.PENDING, AgentStatus.RUNNING):
                record.set_status(AgentStatus.STOPPED)
                record.add_log("info", "Stopped because the daemon restarted.")
                changed += 1
        if changed:
            self.save()
        return changed

    def put(self, record: AgentRecord) -> None:
        with self._lock:
            self._agents[record.id] = record

    def get(self, agent_id: str) -> AgentRecord | None:
        return self._agents.get(agent_id)

    def all(self) -> list[AgentRecord]:
        return sorted(self._agents.values(), key=lambda a: a.created_at)

    def remove(self, agent_id: str) -> bool:
        with self._lock:
            return self._agents.pop(agent_id, None) is not None
