"""Native Milo desktop shell. Session mutations run serially on background jobs."""

import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from dotenv import dotenv_values
from google import genai
from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
)

from main import MODEL, create_session
from milo.commands import command
from milo.policy import ROOT, workspace
from milo.process import stop_session
from milo.registry import load_tools
from milo.safety import redact

from .art import Landscape, mark_pixmap
from .jobs import Job
from .style import button, icon, label, theme
from .widgets import Composer, Documents, Review, message, panel


def setup(model, extras):
    tools = load_tools(extras)
    key = os.getenv("GEMINI_API_KEY")
    client = genai.Client(api_key=key, http_options={"timeout": 30000}) if key else None
    return create_session(tools, client, model), client


class Window(QMainWindow):
    def __init__(self, prefs, *, backend=setup):
        super().__init__()
        self.prefs = prefs
        self.strict = prefs.value("approvals", "high") != "high"
        self.model = prefs.value("model", MODEL)
        self.light = prefs.value("theme", "dark") == "light"
        self.session = self.client = self.job = self.review = None
        self.closing = False
        self.calls = Counter()
        self.chats = {}
        self.setWindowTitle("Milo")
        self.setWindowIcon(QIcon(mark_pixmap()))
        self.resize(1160, 790)
        self.setMinimumSize(900, 650)
        shell, layout = panel(row=True, gap=0)
        self.setCentralWidget(shell)
        self.side, nav = panel("side", padding=16, gap=6)
        self.side.setFixedWidth(238)
        layout.addWidget(self.side)
        logo, row = panel(row=True, gap=10)
        mark = label()
        mark.setPixmap(mark_pixmap().scaledToWidth(40, Qt.SmoothTransformation))
        row.addWidget(mark)
        row.addWidget(label("Milo", "brand"))
        row.addStretch()
        nav.addWidget(logo)
        nav.addSpacing(14)
        self.new = button(
            "  New chat", lambda: self.local("/new", saved=True), "plus", "primary"
        )
        self.new.setFixedHeight(42)
        nav.addWidget(self.new)
        nav.addSpacing(12)
        self.tabs = []
        for i, (name, glyph) in enumerate(
            [
                ("Chat", "chat"),
                ("Memory", "memory"),
                ("Knowledge", "books"),
                ("Analytics", "chart"),
                ("Settings", "settings"),
            ]
        ):
            b = button("  " + name, lambda i=i: self.page(i), glyph, "nav")
            b.setCheckable(True)
            self.tabs.append(b)
            if i < 4:
                nav.addWidget(b)
        nav.addSpacing(20)
        nav.addWidget(label("  SAVED CHATS", "eyebrow"))
        self.saved = QListWidget()
        self.saved.setObjectName("saved")
        self.saved.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.saved.setTextElideMode(Qt.ElideRight)
        self.saved.itemClicked.connect(self.resume)
        nav.addWidget(self.saved, 1)
        nav.addWidget(self.tabs[-1])
        self.workspace_btn = button(
            "  " + (ROOT.name or str(ROOT)),
            lambda: self.page(4),
            "folder",
            "recent",
            str(ROOT),
        )
        nav.addWidget(self.workspace_btn)
        main, body = panel(gap=0)
        layout.addWidget(main, 1)
        bar, top = panel("bar", row=True, padding=14)
        self.mode = button(
            "Saved chat  ▾",
            self.choose_chat,
            kind="mode",
            tip="Choose how to save a new conversation",
        )
        top.addWidget(self.mode)
        self.chat_menu = QMenu(self)
        self.chat_menu.addAction("Saved chat", lambda: self.switch_mode(True))
        self.chat_menu.addAction("Temporary chat", lambda: self.switch_mode(False))
        for action in self.chat_menu.actions():
            action.setCheckable(True)
        self.caption = label("", "bold")
        top.addWidget(self.caption, 1)
        self.delete = button(
            "", self.delete_chat, "trash", tip="Delete current saved chat"
        )
        self.status = label("Starting…", "dim")
        self.page_cancel = button("  Cancel", self.cancel_job, "stop", "danger")
        for w in (self.delete, self.status, self.page_cancel):
            top.addWidget(w)
        body.addWidget(bar)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.setFixedHeight(3)
        body.addWidget(self.busy)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.chat_page()
        self.memory_page()
        self.knowledge_page()
        self.analytics_page()
        self.settings_page()
        self.page(0)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new.click)
        QShortcut(QKeySequence("Escape"), self, activated=self.cancel_job)
        extras = os.getenv("MILO_TOOL_MODULES", "").split(",")
        # Only read the key. A desktop restart must never promote dotenv tool
        # modules to trusted shell configuration in the child process.
        key = dotenv_values(Path(__file__).resolve().parents[2] / ".env").get(
            "GEMINI_API_KEY"
        )
        if key:
            os.environ.setdefault("GEMINI_API_KEY", key)
        self.start(
            lambda emit: backend(self.model, extras), self.ready, "Starting Milo…"
        )

    def chat_page(self):
        page, col = panel(padding=22)
        self.pages.addWidget(page)
        center, row = panel(row=True)
        col.addWidget(center, 1)
        inner, content = panel(gap=12)
        inner.setMaximumWidth(800)
        row.addWidget(inner, 1)
        self.chat_stack = QStackedWidget()
        content.addWidget(self.chat_stack, 1)
        home, welcome = panel(gap=10)
        self.chat_stack.addWidget(home)
        self.landscape = Landscape()
        heading = QVBoxLayout(self.landscape)
        heading.setContentsMargins(30, 4, 0, 34)
        heading.addStretch()
        heading.addWidget(label("Where to next?", "hero"))
        heading.addWidget(label("Pick a shortcut or write a message."))
        heading.addStretch()
        welcome.addWidget(self.landscape, 3)
        welcome.addSpacing(4)
        welcome.addWidget(label("  SHORTCUTS", "eyebrow"))
        tiles, actions = panel(gap=0)
        self.suggestions = []
        for title, sub, glyph, prompt in [
            (
                "System health",
                "CPU, RAM and battery",
                "pulse",
                "Check my CPU, RAM and battery usage.",
            ),
            (
                "Workspace",
                "Inspect this project",
                "folder",
                "Inspect this workspace and summarize its project structure.",
            ),
            (
                "Git changes",
                "Review the latest diff",
                "git",
                "Review my Git status and summarize unstaged changes.",
            ),
        ]:
            card = button(
                "", lambda text=prompt: self.suggest(text), kind="card", tip=prompt
            )
            card.setFixedHeight(52)
            v = QHBoxLayout(card)
            v.setContentsMargins(12, 0, 14, 0)
            v.setSpacing(16)
            glyph_label = label()
            glyph_label.setProperty("symbol", glyph)
            self.suggestions.append(glyph_label)
            v.addWidget(glyph_label)
            v.addWidget(label(title, "bold"))
            v.addWidget(label(sub, "dim"))
            v.addStretch()
            arrow = label()
            arrow.setPixmap(icon("next", "#56ae99").pixmap(18, 18))
            v.addWidget(arrow)
            for child in card.findChildren(type(glyph_label)):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            actions.addWidget(card, 1)
        welcome.addWidget(tiles)
        welcome.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_stack.addWidget(self.scroll)
        self.clear_chat()
        self.notice = label("", "dim")
        self.notice.setWordWrap(True)
        content.addWidget(self.notice)
        box, compose = panel("composer", padding=12, gap=5)
        content.addWidget(box)
        self.input = Composer()
        self.input.setPlaceholderText("Ask Milo anything…")
        self.input.setFixedHeight(62)
        self.input.submit.connect(self.send)
        compose.addWidget(self.input)
        controls, buttons = panel(row=True, gap=4)
        self.plan = button(
            "  Plan",
            lambda: None,
            "plan",
            tip="Review an ordered plan before execution",
        )
        self.plan.setCheckable(True)
        self.plan.toggled.connect(self.plan_changed)
        buttons.addWidget(self.plan)
        buttons.addStretch()
        self.model_label = label(self.model, "dim")
        buttons.addWidget(self.model_label)
        buttons.addSpacing(8)
        self.send_btn = button(
            "", self.send, "arrow", "primary", "Send message (Enter)"
        )
        self.send_btn.setFixedSize(40, 38)
        buttons.addWidget(self.send_btn)
        self.cancel = button(
            "", self.cancel_job, "stop", "primary", "Cancel response (Esc)"
        )
        self.cancel.setFixedSize(self.send_btn.size())
        buttons.addWidget(self.cancel)
        compose.addWidget(controls)
        self.sharing = label("", "dim")
        self.sharing.setAlignment(Qt.AlignCenter)
        content.addWidget(self.sharing)
        self.input.setToolTip("Enter to send · Shift + Enter for a new line")

    def plan_changed(self, checked):
        self.input.setPlaceholderText(
            "Describe a task to plan…" if checked else "Ask Milo anything…"
        )

    def suggest(self, text):
        self.input.setPlainText(text)
        self.input.setFocus()

    def clear_chat(self):
        frame, self.feed = panel(gap=8)
        self.feed.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(frame)
        self.chat_stack.setCurrentIndex(0)

    def add(self, widget):
        self.chat_stack.setCurrentIndex(1)
        self.feed.addWidget(widget)
        QTimer.singleShot(30, self.bottom)

    def bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def section(self, title, subtitle):
        frame, col = panel(padding=32, gap=14)
        if title == "Settings":
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(frame)
            self.pages.addWidget(scroll)
        else:
            self.pages.addWidget(frame)
        col.addWidget(label(title, "title"))
        info = label(subtitle, "dim")
        info.setWordWrap(True)
        col.addWidget(info)
        col.addSpacing(8)
        return col

    def memory_page(self):
        col = self.section(
            "Personal memory",
            "Notes apply across this workspace. Relevant notes go to Gemini automatically unless Ask every time is enabled.",
        )
        entry, row = panel(row=True)
        self.note = QLineEdit()
        self.note.setMaxLength(500)
        self.note.setPlaceholderText("Something Milo should remember…")
        self.note.returnPressed.connect(self.remember)
        row.addWidget(self.note, 1)
        row.addWidget(button("Save note", self.remember, kind="primary"))
        col.addWidget(entry)
        self.notes = QListWidget()
        self.notes.setWordWrap(True)
        col.addWidget(self.notes, 1)
        col.addWidget(
            button("  Forget selected note", self.forget, "trash", "outline"),
            0,
            Qt.AlignRight,
        )

    def knowledge_page(self):
        col = self.section(
            "Knowledge base",
            "Drop a workspace document or folder below. Indexing sends extracted text to Gemini after review. Removing a source leaves the original file intact.",
        )
        actions, row = panel(row=True)
        row.addWidget(
            button("  Add file", lambda: self.pick(False), "upload", "primary")
        )
        row.addWidget(
            button("  Add folder", lambda: self.pick(True), "folder", "outline")
        )
        row.addWidget(
            button("Sync folder", lambda: self.pick(True, "sync"), kind="outline")
        )
        row.addStretch()
        col.addWidget(actions)
        self.docs = Documents()
        self.docs.dropped.connect(self.ingest)
        col.addWidget(self.docs, 1)
        self.index_info = label("", "dim")
        self.index_info.setWordWrap(True)
        col.addWidget(self.index_info)
        actions, row = panel(row=True)
        row.addWidget(
            button(
                "Rebuild workspace",
                lambda: self.ingest(str(ROOT), "rebuild"),
                kind="outline",
            )
        )
        row.addStretch()
        row.addWidget(
            button("  Remove selected", self.remove_source, "trash", "outline")
        )
        col.addWidget(actions)

    def analytics_page(self):
        col = self.section(
            "Analytics",
            "Gemini usage for the active chat and the most recent request. Embedding requests are separate.",
        )
        cards, row = panel(row=True, gap=12)
        self.values = []
        for name in ["Chat tokens", "Last run tokens", "Elapsed time"]:
            card, layout = panel("box", padding=16)
            layout.addWidget(label(name, "dim"))
            value = label("—", "title")
            self.values.append(value)
            layout.addWidget(value)
            row.addWidget(card, 1)
        col.addWidget(cards)
        self.report = label()
        self.report.setWordWrap(True)
        col.addWidget(self.report)
        col.addWidget(label("Tool calls since launch", "bold"))
        self.counts = QListWidget()
        col.addWidget(self.counts, 1)
        actions, row = panel(row=True)
        row.addWidget(
            button(
                "Inspect chat context",
                lambda: self.inspect_text(
                    "Chat context", command(self.session, "/context")
                ),
                kind="outline",
            )
        )
        row.addWidget(button("Registered tools", self.show_tools, kind="outline"))
        row.addStretch()
        col.addWidget(actions)

    def show_tools(self):
        details = "\n\n".join(
            f"{name}  ·  {fn._milo_risk} risk\n{fn.__doc__}"
            for name, fn in self.session.tools.items()
        )
        self.inspect_text(f"{len(self.session.tools)} registered tools", details)

    def inspect_text(self, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(660, 485)
        layout = QVBoxLayout(dialog)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setObjectName("preview")
        view.setPlainText(text)
        layout.addWidget(view)
        layout.addWidget(
            button("Close", dialog.accept, kind="primary"), 0, Qt.AlignRight
        )
        dialog.exec()
        dialog.deleteLater()

    def settings_page(self):
        col = self.section(
            "Settings",
            "Workspace and model changes take effect on restart. Save any work first. Temporary chats will be lost.",
        )
        col.addWidget(label("Approvals", "bold"))
        self.ask_all = QCheckBox("Ask every time")
        self.ask_all.setChecked(self.strict)
        self.ask_all.toggled.connect(self.set_approvals)
        col.addWidget(self.ask_all)
        hint = label(
            "Off means high risk only. File contents, diffs, tool results, resumed chats and matching notes can go to Gemini automatically. Web searches go to DuckDuckGo. Plans, file changes, code execution and indexing still require review.",
            "dim",
        )
        hint.setWordWrap(True)
        col.addWidget(hint)
        self.set_approvals(self.strict)
        col.addWidget(label("Workspace", "bold"))
        path = label(str(ROOT), "dim")
        path.setWordWrap(True)
        col.addWidget(path)
        col.addWidget(
            button(
                "  Choose workspace and restart",
                self.change_workspace,
                "folder",
                "outline",
            ),
            0,
            Qt.AlignLeft,
        )
        col.addWidget(label("Gemini model", "bold"))
        controls, row = panel(row=True)
        self.model_edit = QLineEdit(self.model)
        row.addWidget(self.model_edit)
        row.addWidget(button("Apply and restart", self.change_model, kind="outline"))
        col.addWidget(controls)
        col.addWidget(label("Appearance", "bold"))
        self.toggle = button("Switch theme", self.toggle_theme, kind="outline")
        col.addWidget(self.toggle, 0, Qt.AlignLeft)
        col.addWidget(label("Session controls", "bold"))
        col.addWidget(
            button(
                "Stop launched servers",
                lambda: self.start(
                    lambda emit: stop_session(),
                    lambda _: self.notify("Servers stopped."),
                ),
                kind="outline",
            ),
            0,
            Qt.AlignLeft,
        )
        hint = label(
            "Set GEMINI_API_KEY in the project .env file or Windows environment before starting Milo. Saved chats and notes are stored locally in plaintext.",
            "dim",
        )
        hint.setWordWrap(True)
        col.addWidget(hint)
        col.addStretch()

    def set_approvals(self, strict):
        self.strict = strict
        self.prefs.setValue("approvals", "all" if strict else "high")
        self.sharing.setText(
            "Ask every time  ·  Review tool results before sharing with Gemini"
            if strict
            else "High risk only  ·  Tool results and matching notes go to Gemini automatically"
        )

    def change_workspace(self):
        selected = QFileDialog.getExistingDirectory(
            self, "Select trusted workspace", str(ROOT)
        )
        if selected:
            self.restart("workspace", str(Path(selected).resolve()))

    def change_model(self):
        value = self.model_edit.text().strip()
        if value and all(c.isalnum() or c in "._-" for c in value):
            self.restart("model", value)
        else:
            self.notify("Enter a model ID such as " + MODEL)

    def restart(self, key, value):
        if (
            QMessageBox.question(
                self,
                "Restart Milo",
                f"Use {value} and restart? Temporary chats will close and launched servers will stop.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.prefs.setValue(key, value)
        self.prefs.sync()
        if key == "workspace":
            os.environ["MILO_WORKSPACE"] = value
        ok, _ = QProcess.startDetached(
            sys.executable,
            ["-m", "milo.desktop"],
            str(Path(__file__).resolve().parents[2]),
        )
        if ok:
            self.close()
        else:
            self.notify("Restart failed. Close and reopen Milo.")

    def toggle_theme(self):
        self.light = not self.light
        self.prefs.setValue("theme", "light" if self.light else "dark")
        self.apply_theme()

    def apply_theme(self):
        theme(self, self.light)
        self.landscape.light = self.light
        self.landscape.update()
        self.toggle.setText("Use dark theme" if self.light else "Use light theme")
        for w, color in zip(
            self.suggestions,
            (
                ("#ab4320", "#146659", "#816207")
                if self.light
                else ("#ff9874", "#6bd2bb", "#f5cc83")
            ),
            strict=True,
        ):
            w.setPixmap(icon(w.property("symbol"), color).pixmap(23, 23))

    def page(self, i):
        self.pages.setCurrentIndex(i)
        for j, tab in enumerate(self.tabs):
            tab.setChecked(j == i)
        self.apply_theme()
        self.header()
        if self.session is not None and not self.job:
            if i == 2:
                self.load_index()
            elif i == 3:
                self.update_stats()

    def header(self):
        i = self.pages.currentIndex()
        active = self.session.context.chat_id if self.session else None
        saved = (
            not self.session or active is not None or self.session.context.pending_save
        )
        self.mode.setVisible(i == 0)
        self.mode.setText("Saved chat  ▾" if saved else "Temporary chat  ▾")
        for action, checked in zip(
            self.chat_menu.actions(), (saved, not saved), strict=True
        ):
            action.setChecked(checked)
        title = self.tabs[i].text().strip() if i else self.chats.get(active, "")
        self.caption.setToolTip(title)
        self.caption.setText(
            self.caption.fontMetrics().elidedText(title, Qt.ElideRight, 255)
        )
        self.delete.setVisible(i == 0 and active is not None)

    def notify(self, text):
        if self.pages.currentIndex() == 0:
            self.notice.setText(text)
        else:
            box = QMessageBox(self)
            box.setTextFormat(Qt.PlainText)
            box.setWindowTitle("Milo")
            box.setText(text)
            box.exec()

    def set_busy(self, busy):
        self.side.setEnabled(not busy)
        self.mode.setEnabled(not busy)
        # The composer must remain enabled so its stop button receives clicks.
        chat = self.pages.currentIndex() == 0
        self.pages.setEnabled(chat or not busy)
        for control in (self.chat_stack, self.input, self.plan):
            control.setEnabled(not busy)
        self.delete.setEnabled(not busy)
        stopping = busy and self.session is not None
        self.page_cancel.setVisible(stopping and not chat)
        self.page_cancel.setEnabled(True)
        self.send_btn.setVisible(not stopping)
        self.cancel.setVisible(stopping and chat)
        self.cancel.setEnabled(True)
        self.busy.setVisible(busy)
        if busy:
            self.busy.setRange(0, 0)
        if not busy:
            self.status.setText("●  Ready" if self.client else "No API key")
            if self.pages.currentIndex() == 0:
                self.input.setFocus()

    def start(self, operation, done, caption="Working…"):
        if self.job:
            return
        self.notice.clear()
        self.status.setText(caption)
        self.set_busy(True)
        self.done = done
        self.job = Job(operation, self, strict=self.strict)
        self.job.review.connect(self.ask)
        self.job.progress.connect(self.event_received)
        self.job.finished.connect(self.finished)
        self.job.start()

    def ask(self, decision):
        if self.closing or not self.job or self.job.stop.is_set():
            decision.answer(False)
            return
        try:
            self.review = Review(decision.preview, self)
            decision.answer(self.review.exec() == QDialog.Accepted)
        finally:
            if not decision.ready.is_set():
                decision.answer(False)
            if self.review:
                self.review.deleteLater()
            self.review = None

    def cancel_job(self):
        if self.job:
            self.status.setText("Stopping…")
            self.job.stop.set()
            self.cancel.setEnabled(False)
            self.page_cancel.setEnabled(False)
            if self.review:
                self.review.reject()

    def finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        if self.closing:
            self.close()
            return
        self.set_busy(False)
        if job.error:
            if not self.session:
                QMessageBox.critical(self, "Milo startup failed", job.error)
                self.close()
            else:
                self.refresh()
                self.notify(job.error)
        else:
            self.done(job.result)
        self.header()

    def ready(self, result):
        self.session, self.client = result
        self.session.new_saved()
        self.refresh()
        self.set_busy(False)
        if not self.client:
            self.notice.setText("No Gemini API key found. See Settings to connect.")
        self.send_btn.setEnabled(bool(self.client))

    def refresh(self):
        try:
            self.chats = {i: title for i, title, _ in self.session.store.chats()}
            self.saved.clear()
            for i, title in self.chats.items():
                item = QListWidgetItem(title)
                item.setData(Qt.UserRole, i)
                self.saved.addItem(item)
                if i == self.session.context.chat_id:
                    self.saved.setCurrentItem(item)
            if not self.chats:
                empty = QListWidgetItem("No saved chats yet")
                empty.setFlags(Qt.NoItemFlags)
                self.saved.addItem(empty)
            self.notes.clear()
            for i, text in self.session.store.notes():
                item = QListWidgetItem(text)
                item.setData(Qt.UserRole, i)
                self.notes.addItem(item)
        except (ValueError, OSError, sqlite3.Error):
            self.notify("Unable to read local memory. Check the workspace.")
        self.header()

    def local(self, line, *, saved=False, keep_draft=False):
        if line.startswith(("/new", "/resume")) and not self.confirm_chat_switch(
            keep_draft
        ):
            # Clicking a sidebar item selects it before we can ask for consent.
            self.saved.setCurrentRow(-1)
            return

        def execute(emit):
            if saved:
                self.session.new_saved()
                return "Your first message will name this chat. Completed turns are saved locally."
            return command(self.session, line)

        def done(result):
            if line.startswith(("/new", "/resume", "/delete")):
                self.clear_chat()
                if not keep_draft:
                    self.input.clear()
                self.page(0)
                self.history_page = 1
                self.load_history()
                self.notice.setText(result)
            elif line.startswith("/remember"):
                self.note.clear()
            self.refresh()

        self.start(execute, done)

    def load_history(self):
        ctx = self.session.context
        if ctx.chat_id is None or not ctx.version:
            return
        try:
            rows = self.session.store.history(ctx.chat_id, self.history_page)
        except (OSError, ValueError, sqlite3.Error):
            self.notify("Could not load older messages.")
            return
        for _, q, a in rows:
            self.feed.insertWidget(0, message("Milo", a))
            self.feed.insertWidget(0, message("You", q))
        self.chat_stack.setCurrentIndex(1)
        if rows and rows[-1][0] > 1:
            more = button("Load earlier messages", self.earlier, kind="outline")
            self.feed.insertWidget(0, more)
        if self.history_page == 1:
            QTimer.singleShot(40, self.bottom)

    def earlier(self):
        self.feed.takeAt(0).widget().deleteLater()
        self.history_page += 1
        self.load_history()

    def choose_chat(self):
        self.chat_menu.setMinimumWidth(self.mode.width())
        self.chat_menu.popup(self.mode.mapToGlobal(self.mode.rect().bottomLeft()))

    def switch_mode(self, saved):
        ctx = self.session.context
        self.header()
        if saved == (ctx.pending_save or ctx.chat_id is not None):
            return
        self.local("/new", saved=saved, keep_draft=True)

    def confirm_chat_switch(self, keep_draft):
        ctx = self.session.context
        if ctx.chat_id is not None or ctx.pending_save:
            return True
        losses = []
        if ctx.version:
            losses.append("this temporary conversation")
        if not keep_draft and self.input.toPlainText().strip():
            losses.append("your unsent draft")
        if not losses:
            return True
        return (
            QMessageBox.question(
                self,
                "Leave temporary chat?",
                "Discard " + " and ".join(losses) + "?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def resume(self, item):
        chat_id = item.data(Qt.UserRole)
        if chat_id and self.session.context.chat_id != chat_id:
            self.local(f"/resume {chat_id}")
        elif chat_id:
            self.page(0)

    def delete_chat(self):
        self.local(f"/delete {self.session.context.chat_id}")

    def remember(self):
        text = self.note.text().strip()
        if text:
            self.local("/remember " + text)

    def forget(self):
        item = self.notes.currentItem()
        if item:
            self.local(f"/forget {item.data(Qt.UserRole)}")

    def load_index(self):
        def sources(emit):
            from milo import index

            state = index.load(ROOT)
            return state["sources"] if state else {}

        def done(sources):
            self.docs.clear()
            for name in sorted(sources):
                item = QListWidgetItem(
                    f"{name}    ·    {sources[name]['count']} chunks"
                )
                item.setData(Qt.UserRole, name)
                self.docs.addItem(item)
            self.index_info.setText(
                f"{len(sources)} indexed sources"
                if sources
                else "No active sources. Drop a file or folder here to begin."
            )

        if "ingest_documents" in self.session.tools:
            self.start(sources, done, "Reading index…")
        else:
            self.index_info.setText(
                "Install the knowledge dependencies to enable indexing."
            )

    def pick(self, folder, mode="update"):
        if folder:
            path = QFileDialog.getExistingDirectory(
                self, "Select workspace folder", str(ROOT)
            )
        else:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Add document",
                str(ROOT),
                "Documents (*.txt *.md *.pdf *.py *.js *.json)",
            )
        if path:
            self.ingest(path, mode)

    def ingest(self, path, mode="update"):
        fn = self.session.tools.get("ingest_documents")
        if not fn:
            self.notify("Knowledge tools unavailable.")
            return
        try:
            target = workspace(path)
        except (ValueError, OSError):
            self.notify("Choose an allowed file or directory inside this workspace.")
            return

        def done(report):
            self.inspect_text("Index report", redact(str(report)))
            self.load_index()

        self.start(lambda emit: fn(str(target), mode=mode), done, "Updating index…")

    def remove_source(self):
        item = self.docs.currentItem()
        if item:
            self.ingest(item.data(Qt.UserRole), "remove")

    def update_stats(self):
        s = self.session
        for w, text in zip(
            self.values,
            (f"{s.context.total:,}", f"{s.usage.total:,}", f"{s.stats.elapsed:.2f}s"),
            strict=True,
        ):
            w.setText(text)
        self.report.setText(s.stats.report() + "\n" + str(s.usage))
        self.counts.clear()
        for name, count in self.calls.most_common():
            self.counts.addItem(f"{name}    ·    {count}")
        if not self.calls:
            self.counts.addItem("No chat tools used yet.")

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.job or not self.client:
            return
        planned = self.plan.isChecked()
        if text.startswith("/plan "):
            text = text[6:].strip()
            planned = True
        elif text.startswith("/"):
            self.notify(
                "Use the sidebar for local commands or type /plan followed by a task."
            )
            return
        self.input.clear()
        self.add(message("You", redact(text)))

        def run(emit):
            for event in self.session.run(text, planned=planned):
                emit(event)

        self.start(
            run, lambda _: self.refresh(), "Planning…" if planned else "Thinking…"
        )

    def event_received(self, event):
        kind = event["type"]
        data = event.get("data", {})
        if kind == "plan":
            plan = label(data["preview"], "dim")
            plan.setWordWrap(True)
            self.add(plan)
        elif kind == "tool_call":
            name = data["tool"]
            step = f"{data['step']}/{data['steps']}  " if "step" in data else ""
            if "steps" in data:
                self.busy.setRange(0, data["steps"])
                self.busy.setValue(data["step"] - 1)
                self.status.setText(f"Step {data['step']} of {data['steps']}")
            else:
                self.status.setText("Working…")
            self.add(label(step + "Running " + name, "accent"))
        elif kind == "tool_result":
            if not data.get("replayed"):
                self.calls[data["tool"]] += 1
                if "step" in data and data.get("status") == "success":
                    self.busy.setValue(data["step"])
            result = data.get("error", data.get("status", "finished"))
            w = label(data["tool"] + "  ·  " + str(result), "dim")
            w.setWordWrap(True)
            self.add(w)
        elif kind == "final_answer":
            self.add(message("Milo", event["content"]))
            self.notice.setText(event.get("warning", ""))
        elif kind in {"error", "cancelled"}:
            w = label(event["content"], "dim")
            w.setWordWrap(True)
            self.add(w)

    def closeEvent(self, event):
        if self.job:
            self.closing = True
            self.cancel_job()
            event.ignore()
            return
        stop_session()
        if self.client:
            self.client.close()
        event.accept()
