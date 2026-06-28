# HeyClicky 2.0

A local daemon that runs **multiple agents in the background at the same time** to
do things like write code and make plans.

Clicky runs entirely on your machine. A long-lived daemon hosts an orchestrator
that spawns agents, each working concurrently in its own sandboxed workspace.
You drive it from a small CLI.

## Architecture

```
 CLI  ──unix socket──►  Daemon  ──►  Orchestrator  ──►  Agent (coder)   ─┐
 (clicky ...)                                      ├──►  Agent (planner) ─┤  run
                                                   └──►  Agent (general) ─┘  concurrently
```

- **Daemon** (`clicky daemon`): a background process exposing the orchestrator
  over a Unix domain socket at `~/.clicky/daemon.sock`.
- **Orchestrator**: spawns and tracks agents, running them concurrently in worker
  threads with a bounded concurrency limit.
- **Agent**: a bounded ReAct-style loop over an LLM and a sandboxed toolbox. Each
  agent gets its own workspace under `~/.clicky/workspaces/<id>/`.
- **Tools**: `read_file`, `write_file`, `list_dir`, `run_shell`, `save_plan`,
  `finish` — all sandboxed to the agent's workspace.
- **LLM layer**: auto-detects Anthropic / OpenAI keys, and falls back to an
  offline **mock** backend so the whole system runs with no API key.

## Install

```bash
pip install -e .
```

## Quickstart (no API key required)

The mock backend lets you see the full pipeline immediately:

```bash
clicky up                                            # start the background daemon
clicky spawn "build a small CLI todo app" --role coder
clicky spawn "plan a rewrite of the billing API" --role planner
clicky list                                          # watch multiple agents run at once
clicky logs <agent-id> --follow                      # stream one agent's activity
clicky down                                          # stop the daemon
```

Outputs land in each agent's workspace, e.g. `~/.clicky/workspaces/<id>/main.py`
or `PLAN.md`.

## Using a real model

Set one of these before `clicky up` and the daemon will use it automatically:

```bash
export ANTHROPIC_API_KEY=...     # pip install -e ".[anthropic]"
# or
export OPENAI_API_KEY=...        # pip install -e ".[openai]"
```

Force a backend with `CLICKY_LLM=mock|anthropic|openai`.

## Commands

| Command | Description |
| --- | --- |
| `clicky up` | Start the daemon in the background |
| `clicky daemon` | Run the daemon in the foreground (debug) |
| `clicky status` | Show daemon pid + active LLM backend |
| `clicky spawn TASK --role {coder,planner,general}` | Start a background agent |
| `clicky list` | List all agents and their status |
| `clicky logs ID [--follow]` | Show / stream an agent's activity log |
| `clicky stop ID` | Ask an agent to stop |
| `clicky down` | Stop the daemon |

## Status

First draft. Agents, concurrency, sandboxing, persistence, and the CLI/daemon
are working end to end. Intentionally simple in places (whole-file JSON state,
heuristic mock backend) — see inline notes for where to extend.
