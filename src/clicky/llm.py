"""LLM abstraction.

A single ``LLMClient`` interface with three backends:

* ``AnthropicClient`` - used when ``ANTHROPIC_API_KEY`` is set and the SDK is installed.
* ``OpenAIClient``    - used when ``OPENAI_API_KEY`` is set and the SDK is installed.
* ``MockClient``      - deterministic offline fallback so the system runs with no keys.

All backends speak the same normalized message/tool-call schema so the agent loop
does not care which provider is behind it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema for the arguments object


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # set when role == "tool"


@dataclass
class Completion:
    """Normalized model output for one step."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient:
    """Backend interface. Implementations must be safe to call from a thread."""

    name = "base"

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Completion:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Anthropic
# --------------------------------------------------------------------------- #
class AnthropicClient(LLMClient):
    name = "anthropic"

    def __init__(self, model: str = "claude-3-5-sonnet-latest") -> None:
        import anthropic  # lazily imported

        self._client = anthropic.Anthropic()
        self._model = model

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Completion:
        system_parts = [m.content for m in messages if m.role == "system"]
        api_messages: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "system":
                continue
            if m.role == "tool":
                api_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": m.tool_call_id,
                                "content": m.content,
                            }
                        ],
                    }
                )
            elif m.role == "assistant" and m.tool_calls:
                blocks: list[dict[str, Any]] = []
                if m.content:
                    blocks.append({"type": "text", "text": m.content})
                for tc in m.tool_calls:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.id,
                            "name": tc.name,
                            "input": tc.arguments,
                        }
                    )
                api_messages.append({"role": "assistant", "content": blocks})
            else:
                api_messages.append({"role": m.role, "content": m.content})

        api_tools = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters}
            for t in tools
        ]
        resp = self._client.messages.create(
            model=self._model,
            max_tokens=2048,
            system="\n\n".join(system_parts) or None,
            messages=api_messages,
            tools=api_tools or None,
        )
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))
        return Completion(text="".join(text_parts), tool_calls=calls)


# --------------------------------------------------------------------------- #
# OpenAI
# --------------------------------------------------------------------------- #
class OpenAIClient(LLMClient):
    name = "openai"

    def __init__(self, model: str = "gpt-4o") -> None:
        import openai  # lazily imported

        self._client = openai.OpenAI()
        self._model = model

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Completion:
        api_messages: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "tool":
                api_messages.append(
                    {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
                )
            elif m.role == "assistant" and m.tool_calls:
                api_messages.append(
                    {
                        "role": "assistant",
                        "content": m.content or None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments),
                                },
                            }
                            for tc in m.tool_calls
                        ],
                    }
                )
            else:
                api_messages.append({"role": m.role, "content": m.content})

        api_tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]
        resp = self._client.chat.completions.create(
            model=self._model,
            messages=api_messages,
            tools=api_tools or None,
        )
        choice = resp.choices[0].message
        calls: list[ToolCall] = []
        for tc in choice.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))
        return Completion(text=choice.content or "", tool_calls=calls)


# --------------------------------------------------------------------------- #
# Mock (offline)
# --------------------------------------------------------------------------- #
class MockClient(LLMClient):
    """Deterministic, no-network backend.

    It inspects the running agent's role and produces a small, sensible sequence
    of tool calls so the whole pipeline can be exercised without API keys. It is
    *not* intelligent - it just demonstrates the control flow end to end.
    """

    name = "mock"

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Completion:
        tool_names = {t.name for t in tools}
        system = "\n".join(m.content for m in messages if m.role == "system")
        task = next((m.content for m in messages if m.role == "user"), "the task")
        already_did = {
            tc.name for m in messages if m.role == "assistant" for tc in m.tool_calls
        }

        is_planner = "planner" in system.lower()

        if is_planner and "save_plan" in tool_names and "save_plan" not in already_did:
            plan = (
                f"# Plan for: {task}\n\n"
                "1. Clarify the goal and constraints.\n"
                "2. Break the work into small, verifiable steps.\n"
                "3. Implement the first step and test it.\n"
                "4. Iterate until the goal is met.\n"
            )
            return Completion(
                text="Drafting a plan.",
                tool_calls=[ToolCall(id="m1", name="save_plan", arguments={"content": plan})],
            )

        if not is_planner and "write_file" in tool_names and "write_file" not in already_did:
            content = (
                '"""Generated by a Clicky coder agent (mock mode)."""\n\n\n'
                "def main() -> None:\n"
                f"    # Task: {task}\n"
                '    print("Hello from a Clicky agent!")\n\n\n'
                'if __name__ == "__main__":\n'
                "    main()\n"
            )
            return Completion(
                text="Writing an initial implementation.",
                tool_calls=[
                    ToolCall(
                        id="m1",
                        name="write_file",
                        arguments={"path": "main.py", "content": content},
                    )
                ],
            )

        summary = (
            "Saved a starting plan." if is_planner else "Created an initial main.py implementation."
        )
        return Completion(
            text="Wrapping up.",
            tool_calls=[ToolCall(id="mfin", name="finish", arguments={"summary": summary})],
        )


def build_client() -> LLMClient:
    """Pick a backend based on environment, preferring real providers."""
    forced = os.environ.get("CLICKY_LLM", "").lower()
    if forced == "mock":
        return MockClient()
    if forced == "anthropic" or (not forced and os.environ.get("ANTHROPIC_API_KEY")):
        try:
            return AnthropicClient()
        except Exception:
            pass
    if forced == "openai" or (not forced and os.environ.get("OPENAI_API_KEY")):
        try:
            return OpenAIClient()
        except Exception:
            pass
    return MockClient()
