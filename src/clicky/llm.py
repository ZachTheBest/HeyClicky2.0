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
import urllib.error
import urllib.request
import uuid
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
    thought_signature: str | None = None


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
# Gemini
# --------------------------------------------------------------------------- #
class GeminiClient(LLMClient):
    """Gemini generateContent client using the standard library only."""

    name = "gemini"

    def __init__(self, model: str | None = None, timeout: float = 120.0) -> None:
        self._api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self._api_key:
            raise RuntimeError("GEMINI_API_KEY is required for the Gemini backend")
        self._model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
        self._base_url = os.environ.get(
            "GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
        self._timeout = timeout

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Completion:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        call_names = {
            call.id: call.name
            for message in messages
            for call in message.tool_calls
        }
        contents: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                name = call_names.get(message.tool_call_id or "")
                if not name:
                    raise RuntimeError("Gemini tool response has no matching function call")
                response: dict[str, Any] = {"output": message.content}
                function_response: dict[str, Any] = {"name": name, "response": response}
                if message.tool_call_id:
                    function_response["id"] = message.tool_call_id
                contents.append(
                    {"role": "user", "parts": [{"functionResponse": function_response}]}
                )
                continue

            parts: list[dict[str, Any]] = []
            if message.content:
                parts.append({"text": message.content})
            for call in message.tool_calls:
                function_call: dict[str, Any] = {
                    "name": call.name,
                    "args": call.arguments,
                }
                if call.id:
                    function_call["id"] = call.id
                call_part: dict[str, Any] = {"functionCall": function_call}
                if call.thought_signature:
                    call_part["thoughtSignature"] = call.thought_signature
                parts.append(call_part)
            if parts:
                contents.append(
                    {"role": "model" if message.role == "assistant" else "user", "parts": parts}
                )

        payload: dict[str, Any] = {
            "contents": contents,
            "tools": [
                {
                    "functionDeclarations": [
                        {
                            "name": tool.name,
                            "description": tool.description,
                            "parameters": tool.parameters,
                        }
                        for tool in tools
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}

        url = f"{self._base_url}/models/{self._model}:generateContent"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(detail).get("error", {}).get("message", detail)
            except json.JSONDecodeError:
                pass
            raise RuntimeError(f"Gemini API error ({exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Gemini connection error: {exc.reason}") from exc

        candidates = body.get("candidates") or []
        if not candidates:
            feedback = body.get("promptFeedback", {})
            raise RuntimeError(f"Gemini returned no candidates: {feedback}")

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for part in candidates[0].get("content", {}).get("parts", []):
            if "text" in part and not part.get("thought"):
                text_parts.append(part["text"])
            function_call = part.get("functionCall")
            if function_call:
                calls.append(
                    ToolCall(
                        id=function_call.get("id") or f"gem_{uuid.uuid4().hex[:12]}",
                        name=function_call["name"],
                        arguments=dict(function_call.get("args") or {}),
                        thought_signature=part.get("thoughtSignature"),
                    )
                )
        return Completion(text="".join(text_parts), tool_calls=calls)


# --------------------------------------------------------------------------- #
# Anthropic
# --------------------------------------------------------------------------- #
class AnthropicClient(LLMClient):
    name = "anthropic"

    def __init__(self, model: str | None = None) -> None:
        import anthropic  # lazily imported

        self._client = anthropic.Anthropic()
        self._model = model or os.environ.get("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")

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

    def __init__(self, model: str | None = None) -> None:
        import openai  # lazily imported

        self._client = openai.OpenAI()
        self._model = model or os.environ.get("OPENAI_MODEL", "gpt-4o")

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
                tool_calls=[ToolCall(id="m_save", name="save_plan", arguments={"content": plan})],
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
                        id="m_write",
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
    from .config import load_project_env

    load_project_env()
    forced = os.environ.get("CLICKY_LLM", "").lower()
    if forced == "mock":
        return MockClient()
    if forced == "gemini" or (not forced and os.environ.get("GEMINI_API_KEY")):
        return GeminiClient()
    if forced == "anthropic" or (not forced and os.environ.get("ANTHROPIC_API_KEY")):
        try:
            return AnthropicClient()
        except Exception:
            if forced:
                raise
    if forced == "openai" or (not forced and os.environ.get("OPENAI_API_KEY")):
        try:
            return OpenAIClient()
        except Exception:
            if forced:
                raise
    if forced:
        raise RuntimeError(f"unknown or unavailable CLICKY_LLM backend: {forced}")
    return MockClient()
