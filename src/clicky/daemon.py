"""The background daemon.

Hosts an :class:`~clicky.orchestrator.Orchestrator` behind a Unix-domain-socket
server. The CLI connects to this socket to spawn agents, query status, stream
logs, and shut things down. The daemon keeps running (and agents keep working)
after the CLI command that started a task returns.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from typing import Any

from . import protocol
from .orchestrator import Orchestrator
from .paths import daemon_log_path, pid_path, socket_path

log = logging.getLogger("clicky.daemon")


class Daemon:
    def __init__(self, max_concurrency: int = 4) -> None:
        self.orchestrator = Orchestrator(max_concurrency=max_concurrency)
        self._server: asyncio.AbstractServer | None = None
        self._stop: asyncio.Event | None = None

    async def serve(self) -> None:
        sock = socket_path()
        if sock.exists():
            sock.unlink()

        self._stop = asyncio.Event()
        self.orchestrator.attach_loop()
        self._server = await asyncio.start_unix_server(self._handle, path=str(sock))
        pid_path().write_text(str(os.getpid()))
        log.info("daemon listening on %s (llm=%s)", sock, self.orchestrator.llm.name)

        loop = asyncio.get_running_loop()
        for s in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(s, self._stop.set)
            except NotImplementedError:  # pragma: no cover - non-unix
                pass

        async with self._server:
            await self._stop.wait()

        log.info("daemon shutting down")
        await self.orchestrator.shutdown()
        self._cleanup()

    def _cleanup(self) -> None:
        for path in (socket_path(), pid_path()):
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if not line:
                return
            request = protocol.decode(line)
            response = await self._dispatch(request)
        except Exception as exc:  # noqa: BLE001
            response = protocol.err(f"{type(exc).__name__}: {exc}")
        try:
            writer.write(protocol.encode(response))
            await writer.drain()
        finally:
            writer.close()

    async def _dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        cmd = request.get("cmd")
        orch = self.orchestrator

        if cmd == "ping":
            return protocol.ok({"llm": orch.llm.name, "pid": os.getpid()})

        if cmd == "spawn":
            task = request.get("task", "").strip()
            if not task:
                return protocol.err("task is required")
            try:
                record = orch.spawn(
                    task=task,
                    role=request.get("role", "general"),
                    max_steps=int(request.get("max_steps", 12)),
                )
            except ValueError as exc:
                return protocol.err(str(exc))
            return protocol.ok(record.to_dict())

        if cmd == "list":
            return protocol.ok([r.to_dict() for r in orch.list()])

        if cmd == "get":
            record = orch.get(request.get("id", ""))
            if record is None:
                return protocol.err("agent not found")
            return protocol.ok(record.to_dict(include_log=True))

        if cmd == "stop":
            return protocol.ok({"stopped": orch.stop(request.get("id", ""))})

        if cmd == "shutdown":
            self._stop.set()
            return protocol.ok({"shutting_down": True})

        return protocol.err(f"unknown command: {cmd}")


def run(max_concurrency: int = 4) -> None:
    """Entry point for the daemon process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(daemon_log_path()), logging.StreamHandler()],
    )
    asyncio.run(Daemon(max_concurrency=max_concurrency).serve())
