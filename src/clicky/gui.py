"""Native desktop dashboard for Clicky."""

from __future__ import annotations

import queue
import os
import subprocess
import sys
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from .agent import VALID_ROLES
from .client import DaemonClient, DaemonError
from .voice import VoiceCommand, VoiceController


class ClickyApp:
    def __init__(self, root: tk.Tk, voice_enabled: bool = True) -> None:
        self.root = root
        self.client = DaemonClient(timeout=3)
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.voice = VoiceController(
            lambda cmd: self.events.put(("voice_command", cmd)),
            lambda state: self.events.put(("voice_state", state)),
        )
        self._selected_id = ""
        self._last_log_signature: tuple[str, int] | None = None
        self._build()
        self.root.after(100, self._drain_events)
        self.root.after(200, self._ensure_daemon)
        self.root.after(500, self.refresh)
        if voice_enabled:
            self.root.after(800, self.voice.start)

    def _build(self) -> None:
        self.root.title("Clicky — Agent Control Center")
        self.root.geometry("1060x700")
        self.root.minsize(820, 560)
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")

        header = ttk.Frame(self.root, padding=(18, 14))
        header.pack(fill="x")
        ttk.Label(header, text="Clicky", font=("Segoe UI", 22, "bold")).pack(side="left")
        ttk.Label(header, text="Agent Control Center", font=("Segoe UI", 11)).pack(side="left", padx=12)
        self.daemon_label = ttk.Label(header, text="● Connecting…")
        self.daemon_label.pack(side="right", padx=(12, 0))
        self.voice_button = ttk.Button(header, text="🎙 Voice", command=self.toggle_voice)
        self.voice_button.pack(side="right")

        composer = ttk.LabelFrame(self.root, text="New task", padding=12)
        composer.pack(fill="x", padx=18, pady=(0, 12))
        self.task_entry = ttk.Entry(composer, font=("Segoe UI", 11))
        self.task_entry.pack(side="left", fill="x", expand=True)
        self.task_entry.bind("<Return>", lambda _e: self.spawn())
        self.role = tk.StringVar(value="general")
        ttk.Combobox(
            composer, textvariable=self.role, values=sorted(VALID_ROLES),
            width=10, state="readonly",
        ).pack(side="left", padx=8)
        ttk.Button(composer, text="Start agent", command=self.spawn).pack(side="left")

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=18)
        left = ttk.Frame(body)
        right = ttk.Frame(body)
        body.add(left, weight=3)
        body.add(right, weight=2)

        columns = ("role", "status", "steps", "task")
        self.tree = ttk.Treeview(left, columns=columns, show="headings", selectmode="browse")
        for key, title, width in (
            ("role", "Role", 80), ("status", "Status", 90),
            ("steps", "Steps", 70), ("task", "Task", 360),
        ):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._select)
        actions = ttk.Frame(left, padding=(0, 8, 0, 0))
        actions.pack(fill="x")
        ttk.Button(actions, text="Refresh", command=self.refresh).pack(side="left")
        ttk.Button(actions, text="Stop selected", command=self.stop_selected).pack(side="left", padx=8)
        ttk.Button(actions, text="Open run folder", command=self.open_selected).pack(side="left")

        ttk.Label(right, text="Activity", font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=(12, 0))
        self.log = tk.Text(
            right, wrap="word", state="disabled", font=("Consolas", 9),
            background="#111827", foreground="#e5e7eb", insertbackground="white",
        )
        self.log.pack(fill="both", expand=True, padx=(12, 0), pady=(8, 0))

        self.status = tk.StringVar(value="Ready")
        ttk.Label(self.root, textvariable=self.status, padding=(18, 10)).pack(fill="x")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _ensure_daemon(self) -> None:
        if self.client.is_running():
            self.daemon_label.configure(text="● Daemon online")
            return
        self.daemon_label.configure(text="● Starting daemon…")
        subprocess.Popen(
            [sys.executable, "-m", "clicky", "daemon"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=True,
        )

    def spawn(self, task: str | None = None, role: str | None = None) -> None:
        task = (task if task is not None else self.task_entry.get()).strip()
        if not task:
            self.status.set("Enter a task first")
            return
        try:
            data = self.client.request({
                "cmd": "spawn", "task": task, "role": role or self.role.get(), "max_steps": 12,
            })
        except DaemonError as exc:
            messagebox.showerror("Could not start agent", str(exc))
            return
        self.task_entry.delete(0, "end")
        self.status.set(f"Started {data['id']}: {task}")
        self.voice.speak("Agent started")
        self.refresh()

    def refresh(self) -> None:
        try:
            agents = self.client.request({"cmd": "list"})
            self.daemon_label.configure(text="● Daemon online")
        except DaemonError:
            self.daemon_label.configure(text="● Daemon offline")
            self.root.after(1500, self.refresh)
            return
        selected = self._selected_id
        seen = set()
        for agent in agents:
            agent_id = agent["id"]
            seen.add(agent_id)
            values = (agent["role"], agent["status"], f"{agent['steps']}/{agent['max_steps']}", agent["task"])
            if self.tree.exists(agent_id):
                self.tree.item(agent_id, values=values)
            else:
                self.tree.insert("", "end", iid=agent_id, values=values)
        for item in self.tree.get_children():
            if item not in seen:
                self.tree.delete(item)
        if selected and self.tree.exists(selected):
            self._load_log(selected)
        self.root.after(1500, self.refresh)

    def _select(self, _event=None) -> None:
        selected = self.tree.selection()
        if selected:
            self._selected_id = selected[0]
            self._load_log(selected[0], force=True)

    def _load_log(self, agent_id: str, force: bool = False) -> None:
        try:
            data = self.client.request({"cmd": "get", "id": agent_id})
        except DaemonError:
            return
        signature = (agent_id, len(data.get("log", [])))
        if not force and signature == self._last_log_signature:
            return
        lines = []
        for entry in data.get("log", []):
            stamp = datetime.fromtimestamp(entry["ts"]).strftime("%H:%M:%S")
            lines.append(f"[{stamp}] {entry['kind'].upper()}\n{entry['text']}\n")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("end", "\n".join(lines) or "No activity yet.")
        self.log.see("end")
        self.log.configure(state="disabled")
        self._last_log_signature = signature

    def stop_selected(self, agent_id: str | None = None) -> None:
        target = agent_id or self._selected_id
        if not target:
            self.status.set("Select an agent to stop")
            return
        try:
            data = self.client.request({"cmd": "stop", "id": target})
            self.status.set("Stop requested" if data["stopped"] else "Agent already finished or not found")
        except DaemonError as exc:
            self.status.set(str(exc))

    def open_selected(self) -> None:
        if not self._selected_id:
            self.status.set("Select a run first")
            return
        try:
            data = self.client.request({"cmd": "get", "id": self._selected_id})
            path = data["workdir"]
            if os.name == "nt":
                os.startfile(path)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
            self.status.set(f"Opened {path}")
        except (DaemonError, OSError) as exc:
            self.status.set(f"Could not open run folder: {exc}")

    def toggle_voice(self) -> None:
        if self.voice.running:
            self.voice.stop()
        else:
            self.voice.start()

    def _drain_events(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "voice_state":
                self.status.set(str(value))
                self.voice_button.configure(text="🎙 Voice on" if self.voice.running else "🎙 Voice")
            elif kind == "voice_command":
                self._handle_voice(value)
        self.root.after(100, self._drain_events)

    def _handle_voice(self, command: object) -> None:
        if not isinstance(command, VoiceCommand):
            return
        if command.action == "spawn":
            self.spawn(command.value, command.role)
        elif command.action == "list":
            self.refresh()
            count = len(self.tree.get_children())
            self.voice.speak(f"There are {count} agents")
        elif command.action == "stop":
            target = command.value
            matches = [i for i in self.tree.get_children() if i == target or i.endswith(target)]
            self.stop_selected(matches[0] if matches else target)
        elif command.action == "voice_off":
            self.voice.stop()

    def close(self) -> None:
        self.voice.stop()
        self.root.destroy()


def run(voice_enabled: bool = True) -> int:
    root = tk.Tk()
    ClickyApp(root, voice_enabled=voice_enabled)
    root.mainloop()
    return 0
