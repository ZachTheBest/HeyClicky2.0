"""Command-line interface for Clicky.

Typical flow::

    clicky up                      # start the background daemon
    clicky spawn "build a CLI todo app" --role coder
    clicky spawn "plan a rewrite of the API" --role planner
    clicky list                    # see all agents and their status
    clicky logs <id> --follow      # watch an agent work
    clicky down                    # stop the daemon
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

from .agent import VALID_ROLES
from .client import DaemonClient, DaemonError
from .paths import daemon_log_path

ROLES = tuple(sorted(VALID_ROLES))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="clicky", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_up = sub.add_parser("up", help="start the daemon in the background")
    p_up.add_argument("--concurrency", type=int, default=4, help="max agents running at once")

    sub.add_parser("daemon", help="run the daemon in the foreground (debug)").add_argument(
        "--concurrency", type=int, default=4
    )
    sub.add_parser("down", help="stop the daemon")
    sub.add_parser("status", help="show daemon status")
    sub.add_parser("doctor", help="check whether the local installation can run")
    p_ui = sub.add_parser("ui", help="open the desktop dashboard")
    p_ui.add_argument("--no-voice", action="store_true", help="disable voice controls")

    p_spawn = sub.add_parser("spawn", help="start a new background agent")
    p_spawn.add_argument("task", help="natural-language task for the agent")
    p_spawn.add_argument("--role", choices=ROLES, default="general")
    p_spawn.add_argument("--max-steps", type=int, default=12)

    sub.add_parser("list", help="list all agents")

    p_logs = sub.add_parser("logs", help="show an agent's activity log")
    p_logs.add_argument("id")
    p_logs.add_argument("--follow", "-f", action="store_true", help="stream new log entries")

    sub.add_parser("workspace", help="print an agent's workspace path").add_argument("id")

    sub.add_parser("stop", help="request an agent to stop").add_argument("id")

    args = parser.parse_args(argv)

    try:
        return _dispatch(args)
    except DaemonError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "doctor":
        return _cmd_doctor()

    if args.cmd == "daemon":
        from .daemon import run

        run(max_concurrency=args.concurrency)
        return 0

    if args.cmd == "up":
        return _cmd_up(args.concurrency)

    if args.cmd == "ui":
        from .gui import run

        return run(voice_enabled=not args.no_voice)

    client = DaemonClient()

    if args.cmd == "down":
        client.request({"cmd": "shutdown"})
        print("daemon shutting down")
        return 0

    if args.cmd == "status":
        data = client.request({"cmd": "ping"})
        print(f"daemon running  pid={data['pid']}  llm={data['llm']}")
        return 0

    if args.cmd == "spawn":
        data = client.request(
            {
                "cmd": "spawn",
                "task": args.task,
                "role": args.role,
                "max_steps": args.max_steps,
            }
        )
        print(f"spawned {data['id']}  role={data['role']}  status={data['status']}")
        print(f"workspace: {data['workdir']}")
        print(f"follow it with: clicky logs {data['id']} --follow")
        return 0

    if args.cmd == "list":
        return _cmd_list(client)

    if args.cmd == "logs":
        return _cmd_logs(client, args.id, args.follow)

    if args.cmd == "workspace":
        data = client.request({"cmd": "get", "id": args.id})
        print(data["workdir"])
        return 0

    if args.cmd == "stop":
        data = client.request({"cmd": "stop", "id": args.id})
        print("stop requested" if data["stopped"] else "agent not found or already finished")
        return 0

    return 1


def _cmd_doctor() -> int:
    """Run checks that do not require the daemon or an API key."""
    from .llm import build_client
    from .paths import home_dir
    from .transport import description

    checks: list[tuple[str, bool, str]] = [
        ("Python", sys.version_info >= (3, 9), sys.version.split()[0]),
        ("Transport", True, description()),
    ]
    try:
        home = home_dir()
        checks.append(("State directory", os.access(home, os.W_OK), str(home)))
    except OSError as exc:
        checks.append(("State directory", False, str(exc)))
    llm = build_client()
    detail = llm.name
    if llm.name == "mock":
        detail += " (offline demo; no API key required)"
    checks.append(("LLM backend", True, detail))

    failed = False
    for name, ok, detail in checks:
        failed |= not ok
        print(f"{'ok' if ok else 'FAIL':<5} {name:<16} {detail}")
    return 1 if failed else 0


def _cmd_up(concurrency: int) -> int:
    client = DaemonClient()
    if client.is_running():
        print("daemon already running")
        return 0

    log_file = open(daemon_log_path(), "a")
    subprocess.Popen(
        [sys.executable, "-m", "clicky", "daemon", "--concurrency", str(concurrency)],
        stdout=log_file,
        stderr=log_file,
        start_new_session=True,
    )
    for _ in range(50):  # wait up to ~5s for the socket to come up
        if client.is_running():
            data = client.request({"cmd": "ping"})
            print(f"daemon started  pid={data['pid']}  llm={data['llm']}")
            return 0
        time.sleep(0.1)
    print("error: daemon did not start; see log:", daemon_log_path(), file=sys.stderr)
    return 1


def _cmd_list(client: DaemonClient) -> int:
    agents = client.request({"cmd": "list"})
    if not agents:
        print("no agents yet. start one with: clicky spawn \"...\"")
        return 0
    print(f"{'ID':<14}{'ROLE':<10}{'STATUS':<10}{'STEPS':<7}TASK")
    for a in agents:
        steps = f"{a['steps']}/{a['max_steps']}"
        task = a["task"] if len(a["task"]) <= 50 else a["task"][:47] + "..."
        print(f"{a['id']:<14}{a['role']:<10}{a['status']:<10}{steps:<7}{task}")
    return 0


def _cmd_logs(client: DaemonClient, agent_id: str, follow: bool) -> int:
    printed = 0

    def render() -> dict:
        nonlocal printed
        data = client.request({"cmd": "get", "id": agent_id})
        log = data.get("log", [])
        for entry in log[printed:]:
            ts = datetime.fromtimestamp(entry["ts"]).strftime("%H:%M:%S")
            print(f"[{ts}] {entry['kind']:<12} {entry['text']}")
        printed = len(log)
        return data

    data = render()
    if not follow:
        return 0

    terminal = {"done", "failed", "stopped"}
    while data["status"] not in terminal:
        time.sleep(1.0)
        data = render()
    print(f"-- agent {agent_id} {data['status']} --")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
