"""Workspace-local chat history and explicit notes. No provider dependencies."""

import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from milo.safety import redact

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS turns (
    chat INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    number INTEGER NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
    prompt INTEGER, output INTEGER, total INTEGER,
    PRIMARY KEY(chat,number)
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE
);
"""
_STOP = set(
    "a an and are as at be can do does for from i in is it me my of on or please tell that the this to use what which with you your".split()
)


def _terms(text):
    return set(re.findall(r"[\w+#]+", text.casefold())) - _STOP


@dataclass
class Usage:
    """Gemini's reported totals can include thinking and other non-output tokens."""

    prompt: int = 0
    output: int = 0
    total: int = 0
    responses: int = 0
    missing: int = 0

    def record(self, response):
        meta = getattr(response, "usage_metadata", None)
        self.responses += 1
        if getattr(meta, "total_token_count", None) is None:
            self.missing += 1
            return
        self.prompt += meta.prompt_token_count or 0
        self.output += meta.candidates_token_count or 0
        self.total += meta.total_token_count

    def __str__(self):
        return (
            f"{self.total} reported tokens ({self.prompt} prompt, {self.output} candidate). "
            f"{self.responses} responses, {self.missing} missing usage."
        )


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


def _clip(text, limit):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _excerpt(turn):
    """Prefer a sentence answering the question over introductory filler."""
    question = " ".join(turn.question.split())
    keywords = _terms(question)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", turn.answer.strip())

    def score(sentence):
        terms = _terms(sentence)
        return len(terms & keywords) / max(1, len(terms)) ** 0.5

    answer = max(sentences, key=score)
    return f"Q {_clip(question, 140)} | A {_clip(' '.join(answer.split()), 220)}"


def chat_title(question):
    """Use the first request as a local title without another model call."""
    text = " ".join(redact(question).split())
    text = re.sub(
        r"^(?:(?:hi|hey|hello)(?: milo)?[,! ]+)?(?:(?:can|could|would) you )?(?:please )?(?:help me (?:with )?)?",
        "",
        text,
        flags=re.I,
    ).strip(" .?!")
    if not text:
        return "Saved chat"
    if len(text) > 52:
        text = (text[:52].rsplit(" ", 1)[0] or text[:52]) + "…"
    return text[:1].upper() + text[1:]


@dataclass
class Context:
    """Bound prior text independently of the active tool exchange."""

    summary: str = ""
    recent: list[Turn] = field(default_factory=list)
    version: int = 0
    chat_id: int | None = None
    total: int = 0
    pending_save: bool = False

    def append(self, turn, usage):
        self.version += 1
        self.total += usage.total
        self.recent.append(Turn(_clip(turn.question, 4000), _clip(turn.answer, 6000)))
        while len(self.recent) > 6 or self.size > 12000:
            old = self.recent.pop(0)
            # Local extractive summary. Drop whole entries, never half a turn.
            entry = _excerpt(old)
            lines = [*self.summary.splitlines(), entry]
            while len("\n".join(lines)) > 1800:
                lines.pop(0)
            self.summary = "\n".join(lines)

    @property
    def size(self):
        return sum(len(t.question) + len(t.answer) for t in self.recent)

    def preview(self):
        return "\n".join(
            [
                self.summary,
                *[f"You: {t.question}\nMilo: {t.answer}" for t in self.recent],
            ]
        ).strip()


class MemoryStore:
    def __init__(self, root: Path):
        self.folder = root / ".milo_memory"
        self.path = self.folder / "history.sqlite3"

    @contextmanager
    def _db(self, *, create=False):
        for path in (
            self.folder,
            self.path,
            *(Path(str(self.path) + s) for s in ("-wal", "-shm", "-journal")),
        ):
            if (
                path.is_symlink()
                or os.path.isjunction(path)
                or (path.is_file() and path.stat().st_nlink > 1)
            ):
                raise ValueError("Linked memory storage refused")
        if create:
            self.folder.mkdir(exist_ok=True)
            # Other workspaces may not include Milo's repository ignore rules.
            ignore = self.folder / ".gitignore"
            if not ignore.exists():
                with ignore.open("x", encoding="utf-8") as handle:
                    handle.write("*\n")
        elif not self.path.exists():
            yield None
            return
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            if create:
                db.executescript(_SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def create(self, title):
        title = redact(title.strip())
        if not 1 <= len(title) <= 100:
            raise ValueError("Use a title of 1–100 characters")
        with self._db(create=True) as db:
            chat_id = db.execute(
                "INSERT INTO chats(title) VALUES (?)", (title,)
            ).lastrowid
        return Context(chat_id=chat_id)

    def chats(self):
        with self._db() as db:
            return (
                []
                if db is None
                else db.execute(
                    "SELECT id,title,version FROM chats ORDER BY id DESC"
                ).fetchall()
            )

    def resume(self, chat_id):
        with self._db() as db:
            if db is None:
                raise ValueError("Unknown chat")
            db.execute("BEGIN")
            row = db.execute(
                "SELECT summary,version,total FROM chats WHERE id=?", (chat_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown chat")
            summary, version, total = row
            recent = db.execute(
                "SELECT question,answer FROM turns WHERE chat=? ORDER BY number DESC LIMIT 6",
                (chat_id,),
            ).fetchall()
        ctx = Context(chat_id=chat_id)
        # Replay only the newest pairs to apply the same size limits as a live chat.
        # The stored summary and totals also cover turns outside this window.
        for q, a in reversed(recent):
            ctx.append(Turn(redact(q), redact(a)), Usage())
        ctx.summary, ctx.version, ctx.total = redact(summary), version, total
        return ctx

    def save(self, ctx, turn, usage):
        """Commit the turn and its updated summary in one SQLite transaction."""
        chat_id = ctx.chat_id
        with self._db(create=ctx.pending_save) as db:
            if ctx.pending_save:
                chat_id = db.execute(
                    "INSERT INTO chats(title) VALUES (?)", (chat_title(turn.question),)
                ).lastrowid
            # A version mismatch means another session advanced or deleted the chat.
            # Stop before inserting a turn based on stale history.
            if (
                db is None
                or not db.execute(
                    "UPDATE chats SET summary=?,version=?,total=? WHERE id=? AND version=?",
                    (ctx.summary, ctx.version, ctx.total, chat_id, ctx.version - 1),
                ).rowcount
            ):
                raise ValueError("Chat changed or was deleted. Resume again.")
            db.execute(
                "INSERT INTO turns VALUES (?,?,?,?,?,?,?)",
                (
                    chat_id,
                    ctx.version,
                    turn.question,
                    turn.answer,
                    usage.prompt,
                    usage.output,
                    usage.total,
                ),
            )

        ctx.chat_id = chat_id
        ctx.pending_save = False

    def history(self, chat_id, page=1):
        if page < 1:
            raise ValueError("Invalid page")
        with self._db() as db:
            return (
                []
                if db is None
                else db.execute(
                    "SELECT number,question,answer FROM turns WHERE chat=? ORDER BY number DESC LIMIT 5 OFFSET ?",
                    (chat_id, (page - 1) * 5),
                ).fetchall()
            )

    def remember(self, text):
        text = redact(text.strip())
        if not 1 <= len(text) <= 500:
            raise ValueError("Use a note of 1–500 characters")
        with self._db(create=True) as db:
            db.execute("INSERT OR IGNORE INTO notes(text) VALUES (?)", (text,))
            return db.execute("SELECT id FROM notes WHERE text=?", (text,)).fetchone()[
                0
            ]

    def notes(self):
        with self._db() as db:
            return (
                []
                if db is None
                else db.execute("SELECT id,text FROM notes ORDER BY id DESC").fetchall()
            )

    def relevant(self, question):
        terms = _terms(question)
        ranked = []
        for note_id, text in self.notes():
            keys = _terms(text)
            overlap = len(keys & terms)
            if overlap:
                # Discount long notes that match more words simply because of their size.
                ranked.append((overlap / len(keys) ** 0.5, note_id, text))
        return [redact(text) for _, _, text in sorted(ranked, reverse=True)[:3]]

    def delete(self, item_id, *, note=False):
        statement = (
            "DELETE FROM notes WHERE id=?" if note else "DELETE FROM chats WHERE id=?"
        )
        with self._db() as db:
            if db is None or not db.execute(statement, (item_id,)).rowcount:
                raise ValueError("Unknown ID")
