# HeyClicky 2.0

A local daemon that runs multiple background agents concurrently to write code,
make plans, and perform general tasks. Clicky runs on Windows, Linux, macOS, and
WSL.

## Architecture

```text
CLI -- local socket --> Daemon --> Orchestrator --> concurrent agents
```

- **Daemon**: a persistent local process using loopback TCP on Windows or a Unix
  socket on Linux/macOS.
- **Orchestrator**: schedules agents with a configurable concurrency limit.
- **Agent**: a bounded tool-using loop connected to Gemini, OpenAI, Anthropic,
  or the offline mock backend.
- **Workspace**: every agent receives a separate output directory.
- **Tools**: file reading/writing, directory listing, shell execution, plan
  saving, and task completion. File tools reject paths outside the workspace.

## Install on Windows

Open PowerShell in the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
Copy-Item .env.example .env   # skip if .env already exists
```

Set `GEMINI_API_KEY` in `.env`. WSL is not required.

## Install on Linux, macOS, or WSL

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env         # skip if .env already exists
```

## Quickstart

```bash
clicky doctor
clicky up
clicky spawn "build a small CLI todo app" --role coder
clicky list
clicky logs <agent-id> --follow
clicky workspace <agent-id>
clicky down
```

Outputs land under `%USERPROFILE%\.clicky\workspaces\<id>` on Windows and
`~/.clicky/workspaces/<id>` elsewhere.

## Configuration

The ignored project `.env` file is loaded automatically:

```dotenv
CLICKY_LLM=gemini
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.5-flash

# Windows transport default; the host is fixed to loopback for safety.
CLICKY_PORT=8766
```

Never commit `.env`. Copy `.env.example` when setting up another machine.

OpenAI and Anthropic are prepared but inactive while `CLICKY_LLM=gemini`.
Install their optional SDK only when switching providers:

```bash
python -m pip install -e ".[openai]"
python -m pip install -e ".[anthropic]"
```

Available backends: `mock`, `gemini`, `openai`, and `anthropic`.

## Commands

| Command | Description |
| --- | --- |
| `clicky up` | Start the daemon in the background |
| `clicky daemon` | Run the daemon in the foreground for debugging |
| `clicky down` | Stop the daemon |
| `clicky status` | Show daemon PID and active backend |
| `clicky doctor` | Check Python, transport, storage, and backend |
| `clicky spawn TASK --role ROLE` | Start an agent |
| `clicky list` | List agents and statuses |
| `clicky logs ID --follow` | Stream an agent's log |
| `clicky workspace ID` | Print an agent's output directory |
| `clicky stop ID` | Request cooperative cancellation |

## Safety status

The daemon listens only locally. File tools enforce workspace paths, but
`run_shell` is not a strong operating-system sandbox: commands run with the
permissions of the current user. Do not give untrusted users access to Clicky.

See `NEXT_STEPS.md` for remaining hardening work.
