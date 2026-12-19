# Milo Assistant

Milo is a local developer CLI that sends your conversation to Gemini. Use a trusted project and a dedicated virtual environment. The current Windows test environment uses Python 3.14.

## Run in PowerShell

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Set `GEMINI_API_KEY` in your environment or a private local `.env` before starting. Do not commit it. The workspace defaults to the launch directory. To select a different trusted root, set `$env:MILO_WORKSPACE` to its absolute local directory before starting Python. Confirm the displayed directory. Use one workspace per process. Restart to change roots.

## Approvals

- User chat goes directly to Gemini. Never paste credentials into chat.
- Review local action prompts separately from requests to share tool output with Gemini. Only `y` or `yes` approves. A refusal ends the run and clears chat history. Completed effects remain, including actions whose results you decline to share.
- Search and embedding queries require approval. Document ingestion shows the file list and total size before sending extracted text to Gemini. Chroma stores text, embeddings and paths under `.milo_brain`. Treat the index as sensitive. Removing a source file does not remove existing indexed text.
- Output redaction is best effort. Read previews carefully. Git inspection prompts because repository configuration can invoke helpers. Tests and development servers can run arbitrary project code with your user privileges and can read local files independently of Milo. Workspace checks and a reduced child environment do not sandbox project code.
- Ctrl+C during a run cancels it. Use `/stop` at the next CLI prompt to stop servers started by this session. Exiting also requests cleanup. A started PID does not prove the server is healthy.

## Conversation memory

Milo starts in a temporary chat. Type `/help` for local commands. To try persistence, enter `/new Aurora`, approve local saving, and ask a question. Restart Milo in the same workspace, run `/chats`, then use `/resume 1` with the ID shown. Check the context preview before approving its use in future Gemini requests.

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

Saved chats and notes are **plaintext** in `.milo_memory/history.sqlite3` under the workspace. Keep that directory private. Redaction is best effort. Do not enter secrets. No raw tool transcripts are saved, but answers can contain details from approved results or notes. Forgetting a note does not remove references in chat history. Delete those chats separately if needed. Deletion does not recall data already shared with a provider.

Temporary chats can still use workspace notes. Milo previews matching notes before sharing them with Gemini. Declining stops that request. Memory management commands run locally.

## Review a multi-step task

Use ordinary chat for simple requests. For a task that needs multiple tools, try this at the Milo prompt.

```text
/plan Inspect my workspace, then check disk usage for the workspace. Summarize both results.
```

1. Gemini receives the task and tool descriptions to draft up to five ordered steps. This extra API call happens before the review prompt. Use a self-contained task because the planner does not receive chat history or saved notes.
2. Check the goals, tool names and risk labels. Enter `n` to stop before any tool runs. Enter `y` to start the sequence. Review individual actions and outbound sharing separately.
3. Milo enforces tool order. The model chooses arguments as results arrive. Check actual paths and changes at each approval prompt. Earlier completed actions remain if a later step stops.
4. Run `/stats` to see the last outcome, elapsed time including approvals, tool results, failures, replays and Gemini usage. Completed steps count successful tool responses. Check the final result against your goal.

## Evaluate Milo

Run these commands from PowerShell in the activated environment.

```powershell
python evaluate.py
python -m pytest -q
ruff check main.py evaluate.py milo tests
```

The default evaluation uses scripted chat responses, synthetic tools and keyword vectors in an ephemeral Chroma collection. It prints JSON and exits with status 1 if a case fails. It does not read your notes, personal index or project files as test data. Passing these checks demonstrates orchestration and retrieval behavior on fixed inputs. It does not establish real-world model accuracy.

For an optional comparison with Gemini, run `python evaluate.py --live`. This sends the built-in synthetic tasks and documents to Gemini and may incur API charges. Only two synthetic lookup tools are available. To estimate chat costs, add `--rates INPUT OUTPUT` using your USD rates per million tokens. The estimate applies the output rate to all non-prompt tokens and excludes embeddings, caching discounts and any unreported usage.

Compare the direct and planned runs for correctness, latency and token use. The report includes prompt versions, workflow pass rate, retrieval hit rate at rank one and an unrelated-query abstention check. Use repeated runs before drawing conclusions from this small sample.

## Working with the knowledge base

Milo now tracks active sources in `.milo_brain/active.json` per workspace. An older Chroma collection is preserved on disk and excluded from new queries. To use older notes, ask Milo to ingest the original files again. This sends their text for embedding after approval and can incur API charges. Keep the old directory if you no longer have the originals.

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

## Development

Run `python -m pytest -q` and `ruff check main.py milo tests` from the repository root with the virtual environment active and workspace overrides unset. Tests mock Gemini and embeddings. They run Ruff and short-lived local child processes.

See [agent execution and safety](docs/agentic_loops.md) for limits and extension contracts.
