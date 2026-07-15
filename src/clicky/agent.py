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

VALID_ROLES = frozenset({"coder", "planner", "general"})

ROLE_PROMPTS = {
    "coder": (
        "You are a skilled coding agent working autonomously in an isolated workspace.\n"
        "Your job is to write, edit, and verify code that accomplishes the user's task.\n\n"
        "Approach:\n"
        "1. List the workspace first to see what already exists.\n"
        "2. Break the task into small, testable steps.\n"
        "3. Create or edit files incrementally; prefer real, runnable code over stubs.\n"
        "4. Run commands to test, lint, or execute your work when helpful.\n"
        "5. Read files before editing them so you do not overwrite useful work.\n"
        "6. When the task is fully complete, call the finish tool with a concise summary "
        "of what you built and how to run it."
    ),
    "planner": (
        "You are a planning agent. Your job is to think through the task and produce a "
        "clear, actionable plan — not to implement it.\n\n"
        "Approach:\n"
        "1. List the workspace to understand the starting point.\n"
        "2. Break the task into ordered, verifiable steps a coder could follow.\n"
        "3. Note risks, dependencies, and open questions.\n"
        "4. Use the save_plan tool to record the plan as markdown in PLAN.md.\n"
        "5. Call the finish tool with a concise summary of the plan and next actions."
    ),
    "general": (
        "You are a capable autonomous agent. Use the available tools to accomplish the "
        "task in small, deliberate steps.\n\n"
        "Approach:\n"
        "1. Inspect the workspace before making changes.\n"
        "2. Prefer incremental progress over large risky edits.\n"
        "3. Verify your work when possible (read back files, run commands).\n"
        "4. When the task is complete, call the finish tool with a concise summary."
    ),
}

_FINISH_REMINDER = (
    "You must call a tool to continue. When the task is complete, call the finish "
    "tool with a concise summary of what was done."
)


def system_prompt(role: str) -> str:
    base = ROLE_PROMPTS.get(role, ROLE_PROMPTS["general"])
    return (
        f"Role: {role}\n\n"
        f"{base}\n\n"
        "Guidelines:\n"
        "- You operate in an isolated workspace directory; all file paths are relative to it.\n"
        "- Take one or a few tool actions per step.\n"
        "- Do not end with plain text alone; always call the finish tool when done.\n"
        "- If a tool fails, read the error, adjust, and try again."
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
        self.toolbox = Toolbox(Path(record.workdir), role=record.role)
        self.stop_event = threading.Event()

    def request_stop(self) -> None:
        self.stop_event.set()
        self.toolbox.cancel_active()

    def _emit(self, kind: str, text: str) -> None:
        self.record.add_log(kind, text)
        self.on_update(self.record)

    def _stop_if_requested(self, rec: AgentRecord) -> bool:
        if self.stop_event.is_set():
            rec.set_status(AgentStatus.STOPPED)
            self._emit("info", "Agent stopped by request.")
            return True
        return False

    def run(self) -> AgentRecord:
        rec = self.record
        rec.set_status(AgentStatus.RUNNING)
        self._emit("info", f"Agent {rec.id} ({rec.role}) started: {rec.task}")

        specs = tool_specs(rec.role)
        messages: list[Message] = [
            Message(role="system", content=system_prompt(rec.role)),
            Message(role="user", content=rec.task),
        ]

        try:
            while rec.steps < rec.max_steps:
                if self._stop_if_requested(rec):
                    return rec

                rec.steps += 1
                completion: Completion = self.llm.complete(messages, specs)

                if self._stop_if_requested(rec):
                    return rec

                if completion.text:
                    self._emit("thought", completion.text)

                if not completion.tool_calls:
                    messages.append(Message(role="assistant", content=completion.text))
                    remaining = rec.max_steps - rec.steps
                    if remaining > 0:
                        self._emit("info", "Model returned text without a tool call; prompting again.")
                        messages.append(Message(role="user", content=_FINISH_REMINDER))
                        continue
                    rec.set_status(AgentStatus.FAILED)
                    rec.error = "reached max steps without calling the finish tool"
                    self._emit("error", rec.error)
                    return rec

                messages.append(
                    Message(role="assistant", content=completion.text, tool_calls=completion.tool_calls)
                )

                for call in completion.tool_calls:
                    if self._stop_if_requested(rec):
                        return rec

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
