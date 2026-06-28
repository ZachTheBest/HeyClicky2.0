"""Core data structures shared across the daemon, orchestrator, and agents."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AgentStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"

    @property
    def is_terminal(self) -> bool:
        return self in (AgentStatus.DONE, AgentStatus.FAILED, AgentStatus.STOPPED)


def new_id(prefix: str = "agt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@dataclass
class LogEntry:
    """A single line in an agent's activity log."""

    ts: float
    kind: str  # "info" | "thought" | "tool" | "tool_result" | "error" | "result"
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"ts": self.ts, "kind": self.kind, "text": self.text}


@dataclass
class AgentRecord:
    """Everything we know about one agent and its task."""

    id: str
    role: str
    task: str
    status: AgentStatus = AgentStatus.PENDING
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    workdir: str = ""
    steps: int = 0
    max_steps: int = 12
    result: str = ""
    error: str = ""
    log: list[LogEntry] = field(default_factory=list)

    def add_log(self, kind: str, text: str) -> LogEntry:
        entry = LogEntry(ts=time.time(), kind=kind, text=text)
        self.log.append(entry)
        self.updated_at = entry.ts
        return entry

    def set_status(self, status: AgentStatus) -> None:
        self.status = status
        self.updated_at = time.time()

    def to_dict(self, include_log: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "role": self.role,
            "task": self.task,
            "status": self.status.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "workdir": self.workdir,
            "steps": self.steps,
            "max_steps": self.max_steps,
            "result": self.result,
            "error": self.error,
        }
        if include_log:
            data["log"] = [e.to_dict() for e in self.log]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentRecord":
        rec = cls(
            id=data["id"],
            role=data["role"],
            task=data["task"],
            status=AgentStatus(data.get("status", "pending")),
            created_at=data.get("created_at", time.time()),
            updated_at=data.get("updated_at", time.time()),
            workdir=data.get("workdir", ""),
            steps=data.get("steps", 0),
            max_steps=data.get("max_steps", 12),
            result=data.get("result", ""),
            error=data.get("error", ""),
        )
        for e in data.get("log", []):
            rec.log.append(LogEntry(ts=e["ts"], kind=e["kind"], text=e["text"]))
        return rec
