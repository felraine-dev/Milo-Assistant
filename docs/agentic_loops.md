# Agent execution and safety

## Turn lifecycle

1. The CLI loads decorated functions from the registry, rejects duplicate names and passes the same functions to Gemini with automatic calling disabled.
2. The synchronous generator in `milo/agent.py` sends the user message and reads the first complete batch. Each call produces a `tool_call` event with name and ID. Arguments stay out of CLI events.
3. Milo binds arguments and dispatches through `milo/safety.py`. High-risk actions require approval. Tool observations are capped at 8,192 characters plus a truncation marker. A `tool_result` reports the result, a sanitized failure or cancellation.
4. The generator sends one ordered list of response parts with matching IDs. Dependent steps use the next model turn. The last response may contain a final answer after six tool rounds. Limits are eight calls per batch, 24 calls per run and a cooperative five-minute deadline. A blocking prompt or provider call can outlast the deadline.
5. One terminal event ends the run. The CLI retains history on `final_answer` and starts a fresh chat on `error` or `cancelled`. No pending calls resume. Check prior effects before retrying.

## Reviewed execution

`Session.run(question, planned=True)` requests structured JSON from a separate Gemini call with no executable tools. Pydantic checks step count, fields and length. Milo rejects unknown tools, empty plans and invalid previews. A `plan` event tells clients what the user will review. Approval uses the same injectable approval provider as other actions.

The execution loop checks each batch before dispatch. A reviewed sequence permits one call per model reply, matching the next tool. A failed call leaves that step pending so the model can correct its arguments within the existing six-round budget. A replay never advances the sequence. An extra call, out-of-order request or early final answer stops execution. The tool name is enforced, while the natural-language goal is descriptive. The normal workspace, action and sharing checks remain in force.

The planner response contributes to last-run usage even if review is declined. Only completed turns enter saved history. The planner has its own provider timeout and the agent deadline starts when execution begins. Update `PROMPT_VERSION` in `main.py` and `PLANNER_VERSION` in `milo/planning.py` when changing the respective instructions.

The evaluation harness compares the same two dependent lookups with and without review. Success requires both tool results in order and the exact expected final answer. The decline case must stop before any call. Only the offline suite deliberately injects bad arguments to test correction. Retrieval checks reuse the production ranking and distance cutoff for three labeled documents and an unrelated question.

## Conversation context

`milo/session.py` owns the active conversation. The CLI translates slash commands locally in `milo/commands.py`. The desktop client calls the same session methods with a per-job approval callback. Both clients default to high-risk reviews. The strict option also reviews routine sharing, Git inspection, searches and memory operations. Embedded callers default to strict mode.

Each user request starts a Gemini chat with at most six completed question/answer pairs, limited to 12,000 characters in total. Individual questions and answers in this window are clipped to 4,000 and 6,000 characters. Older pairs become a local extractive summary. It retains short questions and sentences ranked by word overlap, dropping the oldest entries above 1,800 characters. Excerpts can lose nuance. Full redacted turns remain available in saved history.

Milo ranks explicit notes by shared words after filtering common terms and normalizing for note length. Up to three positive matches are shared automatically unless strict review is enabled. This is independent of Chroma document search. The summary and matching notes travel as untrusted background in the current message. The agent handles the in-progress tool exchange normally and discards intermediate messages at the end of the run.

These character limits bound recalled text only. They are not an exact token limit on prompts, schemas or active tool exchanges. Usage totals come from Gemini response metadata, including intermediate tool rounds. Missing metadata is reported for the last run. Totals exclude separate embedding requests and may include thinking tokens.

SQLite stores a turn, summary and cumulative count in one transaction with a version check. A concurrent update or failed save leaves the answer visible in a temporary chat and displays a warning. Cancelled or failed agent runs are excluded from history and reset the active chat. Declining note sharing before the run leaves the active chat unchanged.

## Recovery

Tool results carry a status, effect state, retry flag and either a result or a sanitized error. Event data includes the call ID. The model receives the original ID when supplied. A nonzero process exit is a failure even when the command finished. An exception during an approved effect marks completion uncertain and stops the turn.

Provider sends and transient read failures get at most two additional attempts in the loop, subject to the deadline. Provider libraries can have their own retry policies. Resubmitting a completed batch reuses its observations. Within one run a duplicate ID with the same arguments reuses the result, a conflicting ID stops execution, and repeated identical failures stop the loop. High-risk calls never retry automatically. A new ID requires fresh approval. There is no persistent replay protection across restarts.

## Adding tools

Use the decorator from `milo.safety` on a documented, typed function in `milo/tools`. Default tools must be read-only. For a high-risk extension use `@tool(risk=RISK_HIGH)`. To show a custom preview use `prepared=True` with high risk and return an `Action(preview, perform)` after side-effect-free validation. Recheck mutable inputs inside the approved callback. Missing approval providers fail closed.

Set the comma-separated `MILO_TOOL_MODULES` in the launching shell before startup. Milo captures the list before loading dotenv. Extensions execute Python at import time. Only install trusted modules. In-process code can bypass policy. Apply workspace checks to every path, request consent before external transfers and keep credentials out of previews. Never treat model output or retrieved text as approval.

Registration requires a unique ASCII function name, a description, risk metadata, synchronous keyword-compatible parameters annotated with primitive types and a string return annotation. Milo validates Gemini declarations at startup. Missing optional providers disable their corresponding tool group with a warning.

## Local limits

- File tools accept small regular files up to 128 KiB. Edits use UTF-8. Protected paths, traversal, links and junctions are denied. Content checks detect stale previews but cannot exclude every concurrent filesystem race.
- Ingestion accepts up to 100 supported files totaling 5 MB, excluding hidden and generated directories. Review the full list for sensitive material.
- Commands use fixed argument templates and a reduced environment. Git requires a repository root with a local Git directory. Git, Ruff and pytest have respective timeouts of 30, 60 and 120 seconds. Captured output is limited to 64 KiB. Detached descendants may escape process-tree cleanup.
- Windows npm launches use Node and its adjacent npm CLI script. Shell batch launchers are unsupported. Use a trusted PATH and interpreter.
