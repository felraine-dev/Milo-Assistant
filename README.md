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

## Development

Run `python -m pytest -q` and `ruff check main.py milo tests` from the repository root with the virtual environment active and workspace overrides unset. Tests mock Gemini and embeddings. They run Ruff and short-lived local child processes.

See [agent execution and safety](docs/agentic_loops.md) for limits and extension contracts.
