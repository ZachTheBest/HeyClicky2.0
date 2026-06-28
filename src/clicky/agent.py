"""The Agent: a bounded ReAct-style loop over an LLM and a sandboxed toolbox.

``Agent.run`` is synchronous and blocking (the provider SDKs are blocking). The
orchestrator runs each agent in its own worker thread so many can make progress
concurrently. Cooperative cancellation is done via a ``threading.Event``.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from .llm import Completion, LLMClient, Message
from .models import AgentRecord, AgentStatus
from .tools import Toolbox, ToolError, tool_specs

UpdateFn = Callable[[AgentRecord], None]

ROLE_PROMPTS = {
    "coder": (
        "You are a coding agent. You write, edit, and run code to accomplish the task. "
        "Work in small steps. Prefer creating real, runnable files in the workspace. "
        "When the task is complete, call the finish tool with a concise summary."
    ),
    "planner": (
        "You are a planning agent. You think through the task and produce a clear, "
        "actionable plan. Use the save_plan tool to record the plan as markdown, then "
        "call the finish tool with a concise summary."
    ),
    "general": (
        "You are a capable autonomous agent. Use the available tools to accomplish the "
        "task in small steps, then call the finish tool with a concise summary."
    ),
}


def system_prompt(role: str) -> str:
    base = ROLE_PROMPTS.get(role, ROLE_PROMPTS["general"])
    return (
        f"Role: {role}\n\n"
        f"{base}\n\n"
        "Guidelines:\n"
        "- You operate in an isolated workspace directory; all file paths are relative to it.\n"
        "- Take one or a few tool actions per step.\n"
        "- Always end by calling the finish tool."
    )


class Agent:
    def __init__(
        self,
        record: AgentRecord,
        llm: LLMClient,
        on_update: UpdateFn | None = None,
    ) -> None:
        self.record = record
        self.llm = llm
        self.on_update = on_update or (lambda _r: None)
        self.toolbox = Toolbox(Path(record.workdir))
        self.stop_event = threading.Event()

    def request_stop(self) -> None:
        self.stop_event.set()

    def _emit(self, kind: str, text: str) -> None:
        self.record.add_log(kind, text)
        self.on_update(self.record)

    def run(self) -> AgentRecord:
        rec = self.record
        rec.set_status(AgentStatus.RUNNING)
        self._emit("info", f"Agent {rec.id} ({rec.role}) started: {rec.task}")

        specs = tool_specs()
        messages: list[Message] = [
            Message(role="system", content=system_prompt(rec.role)),
            Message(role="user", content=rec.task),
        ]

        try:
            while rec.steps < rec.max_steps:
                if self.stop_event.is_set():
                    rec.set_status(AgentStatus.STOPPED)
                    self._emit("info", "Agent stopped by request.")
                    return rec

                rec.steps += 1
                completion: Completion = self.llm.complete(messages, specs)

                if completion.text:
                    self._emit("thought", completion.text)

                if not completion.tool_calls:
                    # No tool call: treat any final text as the result.
                    rec.result = completion.text or "(no output)"
                    rec.set_status(AgentStatus.DONE)
                    self._emit("result", rec.result)
                    return rec

                messages.append(
                    Message(role="assistant", content=completion.text, tool_calls=completion.tool_calls)
                )

                for call in completion.tool_calls:
                    self._emit("tool", f"{call.name}({_short_args(call.arguments)})")
                    try:
                        result = self.toolbox.call(call.name, call.arguments)
                    except ToolError as exc:
                        msg = f"error: {exc}"
                        self._emit("error", msg)
                        messages.append(Message(role="tool", content=msg, tool_call_id=call.id))
                        continue

                    self._emit("tool_result", _truncate(result.output))
                    messages.append(
                        Message(role="tool", content=result.output, tool_call_id=call.id)
                    )

                    if result.finished:
                        rec.result = result.output
                        rec.set_status(AgentStatus.DONE)
                        self._emit("result", rec.result)
                        return rec

            rec.set_status(AgentStatus.FAILED)
            rec.error = f"reached max steps ({rec.max_steps}) without finishing"
            self._emit("error", rec.error)
            return rec

        except Exception as exc:  # noqa: BLE001 - surface any failure to the user
            rec.set_status(AgentStatus.FAILED)
            rec.error = f"{type(exc).__name__}: {exc}"
            self._emit("error", rec.error)
            return rec


def _short_args(args: dict, limit: int = 120) -> str:
    parts = []
    for key, value in args.items():
        text = str(value).replace("\n", " ")
        if len(text) > 40:
            text = text[:40] + "..."
        parts.append(f"{key}={text}")
    joined = ", ".join(parts)
    return joined[:limit]


def _truncate(text: str, limit: int = 400) -> str:
    return text if len(text) <= limit else text[:limit] + " ... [truncated]"
