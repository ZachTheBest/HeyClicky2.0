# HeyClicky 2.0

Run several coding and planning agents at once from a desktop dashboard or
terminal. Each agent writes to its own folder under `runs/`. Clicky runs
natively on Windows, Linux, macOS, and WSL.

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

Use Python 3.9 or newer. Open PowerShell in the folder containing
`pyproject.toml`. If you already cloned the repository, skip the first two lines.

```powershell
git clone https://github.com/ZachTheBest/HeyClicky2.0.git
Set-Location HeyClicky2.0
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m clicky doctor
```

These commands work without the `py` launcher or WSL. To use the shorter
`clicky` commands below, run `.\.venv\Scripts\Activate.ps1` in each new
PowerShell session. If activation is blocked, replace `clicky` with
`.\.venv\Scripts\python.exe -m clicky` from the project folder.

## Install on Linux, macOS, or WSL

From the project folder, run the following commands in Bash.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## Choose a backend

For an offline demo, set `$env:CLICKY_LLM = "mock"` in PowerShell or
`export CLICKY_LLM=mock` in Bash before starting Clicky. A mock coder writes
a sample `main.py` and a mock planner writes a template `PLAN.md`.

For Gemini, create the local configuration once in PowerShell.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

In Bash, use `cp -n .env.example .env` and open `.env` in your editor.
Set `CLICKY_LLM=gemini` and paste your key after `GEMINI_API_KEY=`.
Save the file and keep it out of Git. Shell variables take precedence over
`.env`. After a mock demo, run `clicky down`, open a fresh terminal, and
activate the environment again before starting Gemini.

## Run your first agent

For the desktop dashboard, run `clicky ui --no-voice`. The dashboard uses
Tkinter and starts the daemon if needed. For a terminal-only run, use the
following commands from the project folder.

```bash
clicky doctor
clicky up
clicky status
clicky spawn "build a small CLI todo app" --role coder
clicky list
```

Check the active backend in `clicky status`. Replace `agt_12345678` below
with the ID printed by `clicky spawn`. Wait for the agent to finish before
stopping the daemon.

```sh
clicky logs agt_12345678 --follow
clicky workspace agt_12345678
clicky down
```

Outputs land in the visible project directory `runs/<id>`. Every agent run gets
its own isolated folder so generated files from different runs never overwrite
one another. Use `--role planner` for a plan or `--role general` for a
general task. Run `deactivate` to leave an activated Python environment.

## Run the offline tests

From the repository root with the virtual environment active, run
`python -m unittest discover -s tests -v`. If Python cannot find `tests`,
check that your current folder contains both `tests` and `src`.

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

## Desktop UI and voice control

Open the dashboard with:

```bash
clicky ui
```

The dashboard starts the local daemon when needed and lets you create, monitor,
inspect, and stop agents. Voice control is optional:

```bash
python -m pip install -e ".[voice]"
clicky ui
```

Say **“Clicky”** followed by a command, for example:

- “Clicky, start a coder agent to build a calculator”
- “Clicky, list agents”
- “Clicky, stop agent agt_1234”
- “Clicky, voice off”

On Windows, Clicky falls back to the built-in System.Speech recognizer when the
optional Python voice packages are unavailable. Speech recognition uses the
default microphone. The Python recognizer sends audio to Google for transcription.
The dashboard still works normally if no recognizer exists.
Use `clicky ui --no-voice` to start without listening.

## Commands

| Command | Description |
| --- | --- |
| `clicky up` | Start the daemon in the background |
| `clicky daemon` | Run the daemon in the foreground for debugging |
| `clicky down` | Stop the daemon |
| `clicky status` | Show daemon PID and active backend |
| `clicky doctor` | Check Python, transport, storage, and backend |
| `clicky ui` | Open the desktop dashboard with optional voice control |
| `clicky spawn TASK --role ROLE` | Start an agent |
| `clicky list` | List agents and statuses |
| `clicky logs ID --follow` | Stream an agent's log |
| `clicky workspace ID` | Print an agent's output directory |
| `clicky stop ID` | Request cooperative cancellation |

## Safety status

The daemon listens locally. Cloud backends receive task text and tool results.
File tools restrict paths to the agent workspace. Shell execution is disabled
by default. Setting `CLICKY_ALLOW_SHELL=1` lets coder and general agents
run commands with your account's permissions, including access outside the
workspace. Enable it only for trusted tasks. Restart the daemon after changing
configuration.

See `NEXT_STEPS.md` for remaining hardening work.
