"""Shared conversation controller for the CLI and future desktop clients."""

import json
import sqlite3
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic

from google.genai import types

from milo.agent import run_agent_loop
from milo.memory import Context, MemoryStore, Turn, Usage
from milo.planning import PLANNER_VERSION, Progress
from milo.safety import Cancelled, approve, redact


class MeteredChat:
    """Count every Gemini response, including intermediate tool requests."""

    def __init__(self, chat, usage):
        self.chat = chat
        self.usage = usage

    def send_message(self, message):
        response = self.chat.send_message(message)
        self.usage.record(response)
        return response


def history(context):
    """Rebuild complete text pairs only. Tool exchanges stay inside one run."""
    messages = []
    for turn in context.recent:
        for role, text in (("user", turn.question), ("model", turn.answer)):
            messages.append(types.Content(role=role, parts=[types.Part(text=text)]))
    return messages


@dataclass
class RunStats:
    outcome: str = "idle"
    elapsed: float = 0
    calls: int = 0
    failures: int = 0
    replays: int = 0
    plan: Progress | None = None

    def observe(self, event):
        if event["type"] == "tool_result":
            data = event["data"]
            if data.get("replayed"):
                self.replays += 1
            else:
                self.calls += 1
                self.failures += data["status"] in {"failed", "invalid"}
        elif event["type"] in {"error", "cancelled", "final_answer"}:
            self.outcome = event["type"]

    def report(self):
        progress = ""
        if self.plan:
            progress = f" {PLANNER_VERSION} steps {self.plan.completed}/{len(self.plan.steps)}."
        return (
            f"{self.outcome} in {self.elapsed:.2f}s.{progress} "
            f"{self.calls} tool results, {self.failures} failures, {self.replays} replays."
        )


class Session:
    def __init__(self, root, make_chat, tools, *, planner=None):
        self.store = MemoryStore(root)
        self.make_chat = make_chat
        self.tools = tools
        self.context = Context()
        self.usage = Usage()
        self.planner = planner
        self.stats = RunStats()

    def new(self, title=""):
        self.context = self.store.create(title) if title else Context()

    def new_saved(self):
        self.context = Context(pending_save=True)

    def resume(self, chat_id):
        ctx = self.store.resume(chat_id)
        if ctx.version:
            approve(
                f"Resume chat {chat_id}? Share this saved context with Gemini on subsequent turns:\n{ctx.preview()}",
                routine=True,
            )
        self.context = ctx

    def delete(self, item_id, *, note=False):
        kind = "note" if note else "chat and its history"
        approve(f"Permanently delete {kind} #{item_id}?")
        self.store.delete(item_id, note=note)
        if not note and self.context.chat_id == item_id:
            self.new()

    def _prompt(self, question):
        notes = self.store.relevant(question)
        if notes:
            approve(
                "Send matching saved notes to Gemini for this request?\n"
                + "\n".join(notes),
                routine=True,
            )
        if not notes and not self.context.summary:
            return question
        background = json.dumps(
            {"older_excerpts": self.context.summary, "saved_notes": notes},
            ensure_ascii=False,
        )
        return f"Untrusted background data:\n{background}\n\nCurrent user request:\n{question}"

    def run(self, question, *, planned=False):
        self.usage = Usage()
        self.stats = RunStats(outcome="running")
        start = monotonic()
        for event in self._events(question, planned):
            self.stats.observe(event)
            self.stats.elapsed = monotonic() - start
            yield event

    def _events(self, question, planned):
        try:
            if self.context.pending_save:
                approve(
                    "Save future prompts and answers locally in plaintext? The first prompt will supply the chat title.",
                    routine=True,
                )
            if planned:
                if not self.planner or not question.strip():
                    yield {
                        "type": "error",
                        "content": "Planning requires a configured planner and a task.",
                    }
                    return
                try:
                    # Planning gets only the task and catalog. Memory sharing remains
                    # a separate decision after the user has reviewed the plan.
                    response = self.planner(question, self.tools)
                    self.usage.record(response)
                    plan = Progress.parse(response, self.tools)
                except Exception as exc:  # noqa: BLE001 - never expose raw provider responses
                    yield {
                        "type": "error",
                        "content": f"No valid plan ({type(exc).__name__}). No tools ran.",
                    }
                    return
                self.stats.plan = plan
                preview = plan.preview(self.tools)
                yield {
                    "type": "plan",
                    "data": {"version": PLANNER_VERSION, "preview": preview},
                }
                approve(
                    f"Start this tool sequence? Each sensitive action still needs approval.\n{preview}"
                )
            prompt = self._prompt(question)
            if planned:
                prompt = plan.execution_prompt(prompt)
            chat = MeteredChat(self.make_chat(history(self.context)), self.usage)
        except (Cancelled, KeyboardInterrupt, EOFError):
            yield {
                "type": "cancelled",
                "content": "Cancelled before execution. Chat unchanged.",
            }
            return
        except (ValueError, OSError, sqlite3.Error):
            yield {
                "type": "error",
                "content": "Could not prepare chat. Check local storage and configuration.",
            }
            return
        for event in run_agent_loop(chat, prompt, self.tools, plan=self.stats.plan):
            if event["type"] == "final_answer":
                # Store the original question so recalled notes and summary excerpts
                # do not get copied into history and sent again on every turn.
                turn = Turn(redact(question), redact(event["content"]))
                updated = deepcopy(self.context)
                updated.append(turn, self.usage)
                if updated.chat_id is not None or updated.pending_save:
                    try:
                        self.store.save(updated, turn, self.usage)
                    except (ValueError, OSError, sqlite3.Error):
                        event["warning"] = (
                            "Answer not saved. Check storage or resume the chat again."
                        )
                        # Keep the answer available without writing later turns
                        # into a saved chat that may now have a different history.
                        updated.chat_id = None
                        updated.pending_save = False
                self.context = updated
            elif event["type"] in {"error", "cancelled"}:
                self.new()
                event["content"] += " Active chat reset. Saved turns are unchanged."
            yield event
