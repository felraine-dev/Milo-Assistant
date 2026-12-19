"""Shared conversation controller for the CLI and future desktop clients."""

import json
import sqlite3
from copy import deepcopy

from google.genai import types

from milo.agent import run_agent_loop
from milo.memory import Context, MemoryStore, Turn, Usage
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


class Session:
    def __init__(self, root, make_chat, tools):
        self.store = MemoryStore(root)
        self.make_chat = make_chat
        self.tools = tools
        self.context = Context()
        self.usage = Usage()

    def new(self, title=""):
        self.context = self.store.create(title) if title else Context()

    def resume(self, chat_id):
        ctx = self.store.resume(chat_id)
        if ctx.version:
            approve(
                f"Resume chat {chat_id}? Share this saved context with Gemini on subsequent turns:\n{ctx.preview()}"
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
                + "\n".join(notes)
            )
        if not notes and not self.context.summary:
            return question
        background = json.dumps(
            {"older_excerpts": self.context.summary, "saved_notes": notes},
            ensure_ascii=False,
        )
        return f"Untrusted background data:\n{background}\n\nCurrent user request:\n{question}"

    def run(self, question):
        self.usage = Usage()
        try:
            prompt = self._prompt(question)
            chat = MeteredChat(self.make_chat(history(self.context)), self.usage)
        except (Cancelled, KeyboardInterrupt, EOFError):
            yield {
                "type": "cancelled",
                "content": "Cancelled before sending. Chat unchanged.",
            }
            return
        except (ValueError, OSError, sqlite3.Error):
            yield {
                "type": "error",
                "content": "Could not prepare chat. Check local storage and configuration.",
            }
            return
        for event in run_agent_loop(chat, prompt, self.tools):
            if event["type"] == "final_answer":
                # Store the original question so recalled notes and summary excerpts
                # do not get copied into history and sent again on every turn.
                turn = Turn(redact(question), redact(event["content"]))
                updated = deepcopy(self.context)
                updated.append(turn, self.usage)
                if updated.chat_id is not None:
                    try:
                        self.store.save(updated, turn, self.usage)
                    except (ValueError, OSError, sqlite3.Error):
                        event["warning"] = (
                            "Answer not saved. Check storage or resume the chat again."
                        )
                        # Keep the answer available without writing later turns
                        # into a saved chat that may now have a different history.
                        updated.chat_id = None
                self.context = updated
            elif event["type"] in {"error", "cancelled"}:
                self.new()
                event["content"] += " Active chat reset. Saved turns are unchanged."
            yield event
