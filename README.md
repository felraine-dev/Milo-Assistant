# Milo Assistant

I built Milo as a personal mini project to learn how AI assistants use tools, remember conversations, and find relevant information in documents.

Milo is a personal developer assistant for Windows. Ask it to inspect a project, explain a Git diff, find a decision in your notes, or propose a file edit. The desktop app uses Python and PySide6.

![Milo desktop in dark mode with system health, workspace and Git shortcuts](docs/desktop.png)

**Before you start** — Milo runs tools locally and uses the Gemini API for chat. By default, it can also send file contents, Git diffs and matching notes to Gemini without a separate prompt. Use a trusted workspace and review [approvals and privacy](#approvals-and-privacy) before opening sensitive projects.

## Quick start on Windows

Use PowerShell from the repository root. Milo has been tested with Python 3.14 on Windows. You need a Gemini API key for chat and document embeddings.

### 1. Install dependencies

Skip the first command if you already have a `venv` directory.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
```

### 2. Configure Gemini

Create a private `.env` file beside `main.py` with this line, replacing the placeholder with your key. You can also set `GEMINI_API_KEY` in the Windows environment. Keep the key out of Git and chat messages.

```dotenv
GEMINI_API_KEY=your_key_here
```

### 3. Launch Milo

Double-click **Milo.pyw** if Windows associates `.pyw` files with Python, or launch the desktop app from PowerShell without a console window.

```powershell
.\venv\Scripts\pythonw.exe .\Milo.pyw
```

If no window appears, run the desktop module directly to see startup errors.

```powershell
.\venv\Scripts\python.exe -m milo.desktop
```

### Choose a workspace

Check the folder shown in Milo before asking it to work. The desktop launcher starts in the repository directory unless you selected a workspace in **Settings**. To override the saved workspace for a PowerShell session, set `$env:MILO_WORKSPACE` to an absolute local folder before launching. Restart Milo to switch projects.

## Try a first task

| Goal | Ask Milo |
| --- | --- |
| Check system health | “Summarize CPU, RAM, battery and free disk space.” |
| Explore a project | “Inspect this workspace and tell me which development tools it uses.” |
| Review changes | “Summarize the unstaged diff and draft a conventional commit message.” |
| Search documents | After indexing a folder in **Knowledge**, ask “Which database did we pick? Cite the source and chunk.” |

A commit draft is only text. Milo leaves committing and pushing to you.

## Desktop guide

- **Saved chat** is the desktop default at startup and when you click **New chat** (Ctrl+N). Click the chat type in the top bar to switch to **Temporary chat**. Switching starts a fresh conversation and keeps your unsent draft. A saved chat appears in the sidebar after its first completed turn. Milo shortens the first prompt locally to create the title. Select a title to resume or use the trash button to delete the active saved chat.
- **Enter** sends a message and **Shift+Enter** adds a line. While Milo works, **Cancel** replaces Send. Click it or press Escape to stop.
- **Plan** requests an ordered sequence before execution. High-risk steps still need separate approval. Closing a review or pressing Escape declines it. Cancel stops pending work. If a network call is in progress, cancellation takes effect when the call returns. Completed actions stay in effect.
- **Memory** manages personal notes. **Knowledge** accepts one workspace file or folder per drop. You can also browse, sync a directory, remove a selected source or rebuild the workspace index. File policies and approval prompts apply here too.
- **Analytics** shows usage, elapsed time, per-tool call counts, active context and the registered tools. **Settings** switches themes, stops launched servers and changes the model or workspace. Changing workspace or model restarts Milo and closes the temporary chat. An explicit `MILO_WORKSPACE` takes precedence over the saved desktop workspace at startup.

The desktop app runs locally without a web server. Desktop preferences live in Qt's Windows settings store. Chats, notes and knowledge stay in their respective workspace directories.

## Approvals and privacy

| Action | High risk only (default) | Ask every time |
| --- | --- | --- |
| Send a chat message to Gemini | On send | On send |
| Share tool results, including file contents and diffs | Automatic | Review first |
| Use matching notes or resume saved context | Automatic | Review first |
| Inspect Git, send web searches or request embeddings for a query | Automatic | Review first |
| Save a chat or note you explicitly requested | Save locally | Review first |
| Start a proposed plan, change files, run project code, index documents or permanently delete chats or notes | Review first | Review first |

Enable **Settings → Approvals → Ask every time**. The chat footer shows the active mode.

### Where data goes

- Gemini receives chat messages, shared results and embedding requests. Web searches go to DuckDuckGo. Redaction is best effort.
- Document ingestion shows the file list and total size before sending extracted text to Gemini. Chroma stores text, embeddings and paths under `.milo_brain`. Deleting an original file leaves indexed text searchable until you [update the index](#working-with-the-knowledge-base).
- Saved conversations and notes live in `.milo_memory`. Keep both workspace directories private.

### Running local code

- Only inspect trusted Git repositories. Local configuration can invoke helpers even on read operations. Tests and development servers can run arbitrary project code with your user privileges and can read local files independently of Milo. Workspace checks and a reduced child environment do not sandbox project code.
- Use **Settings → Stop launched servers** to stop servers started by Milo. A process ID alone does not confirm that a server is ready.

## Conversation memory

Saved chats and notes are **plaintext** in `.milo_memory/history.sqlite3` under the workspace. Keep that directory private. Redaction is best effort. Do not enter secrets. No raw tool transcripts are saved, but answers can contain details from tool results or notes. Forgetting a note does not remove references in chat history. Delete those chats separately if needed. Deletion does not recall data already shared with a provider.

Temporary chats can still use workspace notes. In Ask every time mode Milo previews matching notes before sharing them with Gemini. Declining stops that request. Milo manages notes locally.

## Review a multi-step task

Use ordinary chat for simple requests. For a task that needs multiple tools, enable **Plan** in Chat and send this message.

```text
Inspect my workspace, then check disk usage for the workspace. Summarize both results.
```

1. Gemini receives the task and tool descriptions to draft up to five ordered steps. This extra API call happens before the review prompt. Use a self-contained task because the planner does not receive chat history or saved notes.
2. Check the goals, tool names and risk labels. Approve the plan to start the sequence or decline to stop before any tool runs. The selected approval mode still applies.
3. Milo enforces tool order. The model chooses arguments as results arrive. Check actual paths and changes at each approval prompt. Earlier completed actions remain if a later step stops.
4. Open **Analytics** to review elapsed time, tool calls and Gemini usage. Check the final result against your goal.

## Working with the knowledge base

Milo tracks active sources in `.milo_brain/active.json` per workspace. An older Chroma collection is preserved on disk and excluded from new queries. To use older notes, ask Milo to ingest the original files again. This sends their text for embedding after approval and can incur API charges. Keep the old directory if you no longer have the originals.

Ask Milo to use `ingest_documents` with one of these modes. Review the path list before approving.

| Mode | Example request | Effect |
| --- | --- | --- |
| `update` | Index my notes directory | Skip unchanged files and replace changed ones. Empty text retires prior passages. |
| `sync` | Sync only the notes directory | Also retire missing files within that directory. |
| `remove` | Remove notes/draft.md from the index | Forget active passages without deleting the source file or uploading text. |
| `rebuild` | Rebuild the entire workspace index | Re-embed every eligible document under the root and replace the active index only if all succeed. |

Queries return source paths and chunk numbers. Weak matches can yield no answer. Listing sources returns 25 entries per page. A failed update preserves the previous version of the affected file and reports the failure. Sync and removal update search visibility. Inactive data may remain on disk after interruption, so these operations cannot guarantee secure erasure.

## Developer workflows

Use `read_file` to inspect UTF-8 text before a patch. Reads return up to 6,000 characters, starting at a one-based line number. Patches require a single match. Binary files and unsupported encodings are rejected. To check search availability, ask for a public query. A provider error means the search could not be verified. Milo does not automatically send it to a different provider.

For terminal setup and slash commands, see the [CLI guide](docs/cli.md).

## How Milo works

Gemini proposes tool calls. Milo disables the SDK’s automatic function calling and runs its own loop so it can validate each request, enforce plan order, ask for approval and handle failures before sending results back to the model.

| Component | Responsibility |
| --- | --- |
| [Session](milo/session.py) | Shares conversation context, planning and usage tracking across both interfaces. |
| [Agent loop](milo/agent.py) | Executes tool calls across multiple rounds, limits retries and handles duplicate calls. |
| [Registry](milo/registry.py) and [safety checks](milo/safety.py) | Register tools, enforce risk classifications and prepare results for sharing. |
| [Knowledge tools](milo/tools/knowledge.py) | Retrieve relevant document passages from Chroma for retrieval-augmented generation (RAG). |
| [Desktop](milo/desktop/) | Runs jobs in the background and handles review dialogs and cancellation. |

See [agent execution and safety](docs/agentic_loops.md) for execution limits and instructions for adding tools.

## Evaluate Milo

Run these checks from the repository root with workspace overrides unset. Install the desktop requirements to include the Qt tests. Tests mock Gemini and embeddings and run short-lived local processes.

```powershell
.\venv\Scripts\python.exe evaluate.py
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\ruff.exe check main.py Milo.pyw evaluate.py milo tests
```

The default evaluation uses scripted chat responses, synthetic tools and keyword vectors in an ephemeral Chroma collection. It prints JSON and exits with status 1 if a case fails. It does not read your notes, personal index or project files as test data. Passing these checks demonstrates orchestration and retrieval behavior on fixed inputs. It does not establish real-world model accuracy.

For an optional comparison with Gemini, run `.\venv\Scripts\python.exe evaluate.py --live`. This sends the built-in synthetic tasks and documents to Gemini and may incur API charges. Only two synthetic lookup tools are available. To estimate chat costs, add `--rates INPUT OUTPUT` using your USD rates per million tokens. The estimate applies the output rate to all non-prompt tokens and excludes embeddings, caching discounts and any unreported usage.

Compare the direct and planned runs for correctness, latency and token use. The report includes prompt versions, workflow pass rate, retrieval hit rate at rank one and an unrelated-query abstention check. Use repeated runs before drawing conclusions from this small sample.
