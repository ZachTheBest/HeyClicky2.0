"""Tools an agent can call.

Each tool is sandboxed to the agent's own workspace directory. Paths are
resolved and checked so an agent cannot read or write outside its sandbox, and
shell commands run with the workspace as the working directory.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .llm import ToolSpec


class ToolError(Exception):
    """Raised when a tool is called with bad arguments or hits a safety limit."""


@dataclass
class ToolResult:
    output: str
    finished: bool = False  # set by the ``finish`` tool to end the run


ToolFn = Callable[[dict[str, Any]], ToolResult]

# Tools exposed per role. ``None`` means all tools.
ROLE_TOOLS: dict[str, list[str] | None] = {
    "coder": ["read_file", "write_file", "list_dir", "run_shell", "finish"],
    "planner": ["read_file", "list_dir", "save_plan", "finish"],
    "general": None,
}


def shell_enabled() -> bool:
    from .config import load_project_env

    load_project_env()
    return os.environ.get("CLICKY_ALLOW_SHELL", "").strip().lower() in ("1", "true", "yes")


class Toolbox:
    """Holds the tool implementations bound to a single agent's sandbox."""

    def __init__(
        self,
        workdir: Path,
        *,
        role: str = "general",
        shell_timeout: int = 60,
    ) -> None:
        self.workdir = workdir.resolve()
        self.shell_timeout = shell_timeout
        self._shell_enabled = shell_enabled()
        self._active_proc: subprocess.Popen[str] | None = None
        self._proc_lock = threading.Lock()

        allowed = ROLE_TOOLS.get(role)
        all_fns: dict[str, ToolFn] = {
            "read_file": self._read_file,
            "write_file": self._write_file,
            "list_dir": self._list_dir,
            "run_shell": self._run_shell,
            "save_plan": self._save_plan,
            "finish": self._finish,
        }
        if allowed is None:
            self._fns = all_fns
        else:
            self._fns = {name: all_fns[name] for name in allowed if name in all_fns}

    # -- dispatch ---------------------------------------------------------- #
    def names(self) -> list[str]:
        return list(self._fns)

    def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        fn = self._fns.get(name)
        if fn is None:
            raise ToolError(f"unknown tool: {name}")
        return fn(arguments or {})

    def cancel_active(self) -> None:
        with self._proc_lock:
            proc = self._active_proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    # -- helpers ----------------------------------------------------------- #
    def _resolve(self, rel: str) -> Path:
        target = (self.workdir / rel).resolve()
        if target != self.workdir and self.workdir not in target.parents:
            raise ToolError(f"path escapes workspace: {rel}")
        return target

    # -- tool implementations --------------------------------------------- #
    def _read_file(self, args: dict[str, Any]) -> ToolResult:
        path = self._resolve(_require(args, "path"))
        if not path.exists():
            raise ToolError(f"file not found: {args['path']}")
        text = path.read_text(errors="replace")
        if len(text) > 20_000:
            text = text[:20_000] + "\n... [truncated]"
        return ToolResult(output=text)

    def _write_file(self, args: dict[str, Any]) -> ToolResult:
        path = self._resolve(_require(args, "path"))
        content = str(args.get("content", ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return ToolResult(output=f"wrote {len(content)} bytes to {args['path']}")

    def _list_dir(self, args: dict[str, Any]) -> ToolResult:
        path = self._resolve(args.get("path", "."))
        if not path.exists():
            raise ToolError(f"directory not found: {args.get('path', '.')}")
        entries = []
        for child in sorted(path.iterdir()):
            suffix = "/" if child.is_dir() else ""
            entries.append(f"{child.name}{suffix}")
        return ToolResult(output="\n".join(entries) or "(empty)")

    def _run_shell(self, args: dict[str, Any]) -> ToolResult:
        if not self._shell_enabled:
            raise ToolError(
                "run_shell is disabled for safety; set CLICKY_ALLOW_SHELL=1 to enable"
            )
        command = _require(args, "command")
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(self.workdir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        with self._proc_lock:
            self._active_proc = proc
        try:
            try:
                stdout, stderr = proc.communicate(timeout=self.shell_timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise ToolError(f"command timed out after {self.shell_timeout}s")
        finally:
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None

        out = (stdout or "") + (stderr or "")
        if len(out) > 20_000:
            out = out[:20_000] + "\n... [truncated]"
        return ToolResult(output=f"exit={proc.returncode}\n{out}".strip())

    def _save_plan(self, args: dict[str, Any]) -> ToolResult:
        content = _require(args, "content")
        path = self.workdir / "PLAN.md"
        path.write_text(content)
        return ToolResult(output=f"saved plan ({len(content)} bytes) to PLAN.md")

    def _finish(self, args: dict[str, Any]) -> ToolResult:
        summary = str(args.get("summary", "done"))
        return ToolResult(output=summary, finished=True)


def _require(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if value is None or value == "":
        raise ToolError(f"missing required argument: {key}")
    return str(value)


_ALL_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="read_file",
        description="Read a UTF-8 text file from the workspace.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="write_file",
        description="Create or overwrite a text file in the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    ),
    ToolSpec(
        name="list_dir",
        description="List the contents of a directory in the workspace.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "default": "."}},
        },
    ),
    ToolSpec(
        name="run_shell",
        description="Run a shell command with the workspace as the working directory.",
        parameters={
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    ),
    ToolSpec(
        name="save_plan",
        description="Save a markdown plan to PLAN.md in the workspace.",
        parameters={
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
    ),
    ToolSpec(
        name="finish",
        description="Finish the task and report a short summary of what was done.",
        parameters={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
        },
    ),
]


def tool_specs(role: str = "general") -> list[ToolSpec]:
    """JSON-schema descriptions handed to the LLM, filtered by agent role."""
    allowed = ROLE_TOOLS.get(role)
    if allowed is None:
        return list(_ALL_TOOL_SPECS)
    names = set(allowed)
    return [spec for spec in _ALL_TOOL_SPECS if spec.name in names]
