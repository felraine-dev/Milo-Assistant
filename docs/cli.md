# Milo CLI for Windows

The CLI runs the same agent as the [desktop app](../README.md). It starts with a temporary chat and uses the current directory as its workspace.

## Setup

Open PowerShell in the repository root. If you already installed the desktop dependencies, skip the installation step.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Set `GEMINI_API_KEY` in the environment or in a private `.env` file beside `main.py`. Keep the key out of Git.

## Workspace and approvals

Use a trusted workspace. The default **High risk only** mode can share tool results, including file contents and Git diffs, with Gemini automatically. Review [approvals and privacy](../README.md#approvals-and-privacy) before using sensitive projects.

Optionally set either variable in PowerShell before launching. Replace the example path with an existing project directory.

```powershell
$env:MILO_WORKSPACE = "C:\Projects\Aurora"
$env:MILO_APPROVALS = "all"
```

The second setting enables **Ask every time** for the CLI. Only `y` or `yes` approves a confirmation prompt. Declining stops the request. Completed actions remain in effect.

## Start Milo

```powershell
.\venv\Scripts\python.exe .\main.py
```

Check the workspace shown at startup. Type `exit` to quit. Press Ctrl+C during a run to cancel it. Use `/stop` at the next prompt to stop servers started by this session. Exiting also requests cleanup.

## Chats and notes

The CLI starts in a temporary chat. Type `/help` for local commands. To try persistence, enter `/new Aurora` and ask a question. Restart Milo in the same workspace, run `/chats`, then use `/resume ID` with the listed chat ID. Resuming makes saved context available for future Gemini requests.

| Command | What it does |
| --- | --- |
| `/new` | Switch to an empty temporary chat. Unsaved turns are discarded. |
| `/new TITLE` | Start a saved chat. Only future completed turns are saved. |
| `/chats`, `/resume ID` | List or continue a saved chat. |
| `/history 1` | Inspect five saved turns, newest first. Increase the page number for older turns. |
| `/context` | Inspect the rolling summary and recent messages. |
| `/tokens` | See Gemini-reported usage for the last run and completed turns in the active chat. |
| `/remember My preferred editor is VS Code` | Save a short note shared across chats in this workspace. |
| `/memories`, `/forget ID` | List or delete notes. |
| `/delete ID` | Delete a saved chat, including its summary and turns. |

Saved chats and notes are stored in plaintext in the workspace. See [conversation memory](../README.md#conversation-memory) for storage and privacy details.

## Review a multi-step task

Use ordinary chat for simple requests. For a task that needs multiple tools, try this at the Milo prompt.

```text
/plan Inspect my workspace, then check disk usage for the workspace. Summarize both results.
```

1. Gemini receives the task and tool descriptions to draft up to five ordered steps. This extra API call happens before the review prompt. Use a self-contained task because the planner does not receive chat history or saved notes.
2. Check the goals, tool names and risk labels. Enter `n` to stop before any tool runs. Enter `y` to start the sequence. The selected approval mode still applies.
3. Milo enforces tool order. The model chooses arguments as results arrive. Check actual paths and changes at each approval prompt. Earlier completed actions remain if a later step stops.
4. Run `/stats` to see the last outcome, elapsed time including approvals, tool results, failures, replays and Gemini usage. Completed steps count successful tool responses. Check the final result against your goal.
