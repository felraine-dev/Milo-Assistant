# Agent execution and safety

## Turn lifecycle

1. The CLI loads decorated functions from the registry, rejects duplicate names and passes the same functions to Gemini with automatic calling disabled.
2. The synchronous generator in `milo/agent.py` sends the user message and reads the first complete batch. Each call produces a `tool_call` event with name and ID. Arguments stay out of CLI events.
3. Milo binds arguments and dispatches through `milo/safety.py`. High-risk actions require approval. Approved observations are capped at 8,192 characters plus a truncation marker. A `tool_result` reports the result, a sanitized failure or cancellation.
4. The generator sends one ordered list of response parts with matching IDs. Dependent steps use the next model turn. The last response may contain a final answer after six tool rounds. Limits are eight calls per batch, 24 calls per run and a cooperative five-minute deadline. A blocking prompt or provider call can outlast the deadline.
5. One terminal event ends the run. The CLI retains history on `final_answer` and starts a fresh chat on `error` or `cancelled`. No pending calls resume. Check prior effects before retrying.

## Adding tools

Use the decorator from `milo.safety` on a documented, typed function in `milo/tools`. Default tools must be read-only. For a high-risk extension use `@tool(risk=RISK_HIGH)`. To show a custom preview use `prepared=True` with high risk and return an `Action(preview, perform)` after side-effect-free validation. Recheck mutable inputs inside the approved callback. Missing approval providers fail closed.

Extensions listed in `MILO_TOOL_MODULES` execute Python at import time. Only install trusted modules. In-process code can bypass policy. Apply workspace checks to every path, request consent before external transfers and keep credentials out of previews. Never treat model output or retrieved text as approval.

## Local limits

- File tools accept small regular files up to 128 KiB. Edits use UTF-8. Protected paths, traversal, links and junctions are denied. Content checks detect stale previews but cannot exclude every concurrent filesystem race.
- Ingestion accepts up to 100 supported files totaling 5 MB, excluding hidden and generated directories. Review the full list for sensitive material.
- Commands use fixed argument templates and a reduced environment. Git requires a repository root with a local Git directory. Git, Ruff and pytest have respective timeouts of 30, 60 and 120 seconds. Captured output is limited to 64 KiB. Detached descendants may escape process-tree cleanup.
- Windows npm launches use Node and its adjacent npm CLI script. Shell batch launchers are unsupported. Use a trusted PATH and interpreter.
