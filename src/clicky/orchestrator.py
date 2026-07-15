"""Runs and tracks many agents concurrently.

Agents execute in worker threads (their LLM/tool calls are blocking) while the
orchestrator coordinates them on the asyncio event loop. A semaphore bounds how
many run at once; the rest queue as ``pending`` until a slot frees up.
"""

from __future__ import annotations

import asyncio
import logging
import time

from .agent import VALID_ROLES, Agent
from .llm import LLMClient, build_client
from .models import AgentRecord, AgentStatus, new_id
from .paths import agent_workspace
from .store import Store

log = logging.getLogger("clicky.orchestrator")


class Orchestrator:
    def __init__(
        self,
        store: Store | None = None,
        llm: LLMClient | None = None,
        max_concurrency: int = 4,
        save_interval: float = 2.0,
    ) -> None:
        self.store = store or Store()
        self.store.reconcile_interrupted()
        self.llm = llm or build_client()
        self.max_concurrency = max_concurrency
        self._save_interval = save_interval
        self._last_save = 0.0
        self._sem: asyncio.Semaphore | None = None
        self._tasks: dict[str, asyncio.Task] = {}
        self._agents: dict[str, Agent] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach_loop(self) -> None:
        # Loop-bound primitives must be created while the loop is running.
        self._loop = asyncio.get_running_loop()
        self._sem = asyncio.Semaphore(self.max_concurrency)

    # -- public API -------------------------------------------------------- #
    def spawn(self, task: str, role: str = "general", max_steps: int = 12) -> AgentRecord:
        if role not in VALID_ROLES:
            raise ValueError(f"unknown role: {role!r} (expected one of {sorted(VALID_ROLES)})")
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")

        record = AgentRecord(id=new_id(), role=role, task=task, max_steps=max_steps)
        record.workdir = str(agent_workspace(record.id))
        self.store.put(record)
        self.store.save()

        agent = Agent(record, self.llm, on_update=self._on_update)
        self._agents[record.id] = agent
        self._tasks[record.id] = asyncio.create_task(self._run_agent(agent), name=record.id)
        log.info("spawned agent %s (%s)", record.id, role)
        return record

    def list(self) -> list[AgentRecord]:
        return self.store.all()

    def get(self, agent_id: str) -> AgentRecord | None:
        return self.store.get(agent_id)

    def stop(self, agent_id: str) -> bool:
        agent = self._agents.get(agent_id)
        if agent is None:
            return False
        agent.request_stop()
        return True

    async def shutdown(self) -> None:
        for agent in self._agents.values():
            agent.request_stop()
        tasks = [t for t in self._tasks.values() if not t.done()]
        if tasks:
            await asyncio.wait(tasks, timeout=10)
        self.store.save()

    # -- internals --------------------------------------------------------- #
    def _on_update(self, record: AgentRecord) -> None:
        self.store.put(record)
        now = time.time()
        if record.status.is_terminal or now - self._last_save >= self._save_interval:
            self.store.save()
            self._last_save = now

    async def _run_agent(self, agent: Agent) -> None:
        record = agent.record
        assert self._sem is not None, "attach_loop() must run before agents"
        async with self._sem:
            if agent.stop_event.is_set():
                record.set_status(AgentStatus.STOPPED)
            else:
                try:
                    await asyncio.to_thread(agent.run)
                except Exception as exc:  # noqa: BLE001
                    record.set_status(AgentStatus.FAILED)
                    record.error = f"{type(exc).__name__}: {exc}"
                    log.exception("agent %s crashed", record.id)
        self.store.put(record)
        self.store.save()
        self._agents.pop(record.id, None)
        self._tasks.pop(record.id, None)
        log.info("agent %s finished: %s", record.id, record.status.value)
