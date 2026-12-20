"""Exercise the real Qt event loop with fake providers and isolated data."""

import os
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.genai import types

from milo import policy, safety
from milo.session import Session

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QSettings, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from milo.desktop import window  # noqa: E402
from milo.desktop.widgets import Message, Review  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(ui):
    end = monotonic() + 15
    while ui.job and monotonic() < end:
        loop = QEventLoop()
        # A fast worker may already have posted finished before this loop starts.
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    assert not ui.job


@pytest.fixture
def ui(tmp_path, monkeypatch, app):
    monkeypatch.setattr(window, "ROOT", tmp_path)
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    monkeypatch.setattr(window, "dotenv_values", lambda _: {})
    session = Session(tmp_path, Mock(), {})
    session.make_chat.return_value.send_message.return_value = SimpleNamespace(
        function_calls=[], text="**Hello** Milo"
    )
    prefs = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    view = window.Window(prefs, backend=lambda *_: (session, Mock()))
    view.show()
    wait(view)
    yield view
    view.cancel_job()
    wait(view)
    view.close()
    view.deleteLater()
    app.processEvents()


def decisions(ui, monkeypatch, answers):
    responses = iter(answers)
    previews = []

    def ask(dialog):
        previews.append(dialog.windowTitle())
        return Review.Accepted if next(responses, False) else Review.Rejected

    monkeypatch.setattr(Review, "exec", ask)
    return previews


def test_chat_and_analytics(ui):
    assert ui.mode.text().startswith("Saved chat")
    ui.input.setPlainText("hello")
    QTest.keyClick(ui.input, Qt.Key_Return)
    wait(ui)
    assert ui.session.context.version == 1
    assert ui.session.store.chats() == [(1, "Hello", 1)]
    assert [m.toPlainText() for m in ui.findChildren(Message)] == [
        "hello",
        "Hello Milo",
    ]
    copies = [w for w in ui.findChildren(QPushButton) if w.property("glyph") == "copy"]
    assert len(copies) == 2 and not copies[0].icon().isNull()
    ui.page(3)
    assert "final_answer" in ui.report.text()
    ui.page(4)
    ui.toggle_theme()
    assert ui.prefs.value("theme") == "light"


def test_saved_chats(ui, monkeypatch):
    decisions(ui, monkeypatch, [True, True, True])
    ui.mode.click()
    saved, temporary = ui.chat_menu.actions()
    assert saved.isChecked()
    ui.chat_menu.close()
    ui.suggest("draft")
    temporary.trigger()
    wait(ui)
    assert ui.input.toPlainText() == "draft"
    assert ui.mode.text().startswith("Temporary chat")
    saved.trigger()
    wait(ui)
    assert not ui.session.store.chats()
    assert ui.mode.text().startswith("Saved chat")
    ui.suggest("Could you please explain Aurora migrations?")
    ui.send()
    wait(ui)
    assert ui.saved.item(0).text() == "Explain Aurora migrations"
    temporary.trigger()
    wait(ui)
    assert ui.session.context.chat_id is None
    ui.new.click()
    wait(ui)
    assert ui.session.context.pending_save
    ui.resume(ui.saved.item(0))
    wait(ui)
    assert ui.session.context.chat_id == 1
    assert ui.feed.count() == 2
    assert ui.caption.toolTip() == "Explain Aurora migrations"
    ui.suggest("Something else")
    ui.send()
    wait(ui)
    assert ui.saved.item(0).text() == "Explain Aurora migrations"
    ui.delete_chat()
    wait(ui)
    assert not ui.session.store.chats()


@pytest.mark.parametrize("route", ["header", "new", "shortcut", "sidebar"])
def test_leave_temporary_chat(ui, monkeypatch, route):
    box = window.QMessageBox
    ask = Mock(side_effect=[box.No, box.Yes])
    monkeypatch.setattr(box, "question", ask)
    ui.suggest("Saved example")
    ui.send()
    wait(ui)
    ui.switch_mode(False)
    wait(ui)
    ui.suggest("Temporary example")
    ui.send()
    wait(ui)
    ui.suggest("Unsent draft")
    original = ui.session.context

    def switch():
        if route == "header":
            ui.chat_menu.actions()[0].trigger()
        elif route == "new":
            ui.new.click()
        elif route == "shortcut":
            QTest.keyClick(ui, Qt.Key_N, Qt.ControlModifier)
        else:
            ui.saved.setCurrentRow(0)
            ui.saved.itemClicked.emit(ui.saved.item(0))
        wait(ui)

    switch()
    ask.assert_called_once()
    assert ask.call_args.args[-1] == box.No
    assert ui.session.context is original
    assert ui.feed.count() == 2
    assert ui.saved.currentRow() == -1
    assert ui.input.toPlainText() == "Unsent draft"
    switch()
    assert ask.call_count == 2
    if route == "sidebar":
        assert ui.session.context.chat_id == 1
    else:
        assert ui.session.context.pending_save
    assert ui.input.toPlainText() == ("Unsent draft" if route == "header" else "")
    assert ui.session.store.chats() == [(1, "Saved example", 1)]


def test_temporary_draft_only(ui, monkeypatch):
    ask = Mock(return_value=window.QMessageBox.No)
    monkeypatch.setattr(window.QMessageBox, "question", ask)
    ui.switch_mode(False)
    wait(ui)
    ui.suggest("Unsent")
    ui.new.click()
    wait(ui)
    ask.assert_called_once()
    assert ui.input.toPlainText() == "Unsent"
    ui.switch_mode(True)
    wait(ui)
    ask.assert_called_once()
    assert ui.session.context.pending_save
    assert ui.input.toPlainText() == "Unsent"


def test_notes(ui, monkeypatch):
    decisions(ui, monkeypatch, [True, True])
    ui.page(1)
    ui.note.setText("I prefer black coffee")
    ui.remember()
    wait(ui)
    assert ui.notes.count() == 1
    ui.notes.setCurrentRow(0)
    ui.forget()
    wait(ui)
    assert ui.notes.count() == 0


@pytest.mark.parametrize("strict", [False, True])
def test_routine_results_follow_preference(ui, strict, monkeypatch):
    ui.local("/new")
    wait(ui)
    prompts = decisions(ui, monkeypatch, [True])
    assert not ui.ask_all.isChecked()
    if strict:
        ui.ask_all.click()
    assert ui.prefs.value("approvals") == ("all" if strict else "high")
    ui.session.tools["lookup"] = safety.tool()(lambda: "ready")
    ui.session.make_chat.return_value.send_message.side_effect = [
        SimpleNamespace(function_calls=[types.FunctionCall(name="lookup", args={})]),
        SimpleNamespace(function_calls=[], text="finished"),
    ]
    ui.suggest("lookup")
    ui.send()
    wait(ui)
    assert len(prompts) == int(strict)
    assert ui.session.stats.outcome == "final_answer"


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("approved", [True, False])
def test_plan_and_action_require_separate_reviews(ui, approved, monkeypatch, strict):
    ui.local("/new")
    wait(ui)
    ui.ask_all.setChecked(strict)
    prompts = decisions(ui, monkeypatch, [True, approved, True])
    effects = []
    ui.session.tools["change"] = safety.tool(risk="high")(lambda: effects.append(1))
    ui.session.planner = lambda *_: SimpleNamespace(
        text='{"steps":[{"tool":"change","goal":"Test action"}]}'
    )
    ui.session.make_chat.return_value.send_message.side_effect = [
        SimpleNamespace(function_calls=[types.FunctionCall(name="change", args={})]),
        SimpleNamespace(function_calls=[], text="finished"),
    ]
    ui.plan.click()
    ui.suggest("change")
    ui.send()
    wait(ui)
    assert len(prompts) == (3 if approved and strict else 2)
    assert effects == ([1] if approved else [])
    assert ui.session.stats.outcome == ("final_answer" if approved else "cancelled")


def test_cancel_inflight_response(ui):
    from threading import Event

    sent = Event()
    release = Event()

    def slow(*_):
        sent.set()
        release.wait(3)
        return SimpleNamespace(function_calls=[], text="late answer")

    ui.session.make_chat.return_value.send_message.side_effect = slow
    ui.local("/new", saved=True)
    wait(ui)
    assert ui.send_btn.isVisible() and not ui.cancel.isVisible()
    ui.suggest("request")
    ui.send()
    assert sent.wait(2)
    assert ui.cancel.isVisible() and ui.cancel.isEnabled()
    assert not ui.send_btn.isVisible()
    ui.cancel.click()
    release.set()
    wait(ui)
    assert ui.session.stats.outcome == "cancelled"
    assert not ui.session.context.recent
    assert not ui.session.store.chats()
    assert ui.send_btn.isVisible() and not ui.cancel.isVisible()


def test_review_escape_rejects(ui):
    dialog = Review("Overwrite file\n-previous\n+new", ui)
    QTimer.singleShot(10, lambda: QTest.keyClick(dialog, Qt.Key_Escape))
    assert dialog.exec() == Review.Rejected


def test_document_workflow(ui, tmp_path, monkeypatch):
    from milo.tools import knowledge

    monkeypatch.setattr(knowledge, "ROOT", tmp_path)
    monkeypatch.setattr(
        knowledge, "_embed_texts", lambda texts: [[1.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(ui, "notify", Mock())
    monkeypatch.setattr(ui, "inspect_text", Mock())
    decisions(ui, monkeypatch, [True, True])
    ui.session.tools["ingest_documents"] = knowledge.ingest_documents
    ui.page(2)
    wait(ui)
    ui.docs.dropped.emit(str(tmp_path.parent / "outside.md"))
    assert not ui.job
    source = tmp_path / "inside.md"
    source.write_text("synthetic text")
    ui.docs.dropped.emit(str(source))
    wait(ui)
    assert ui.docs.count() == 1
    ui.docs.setCurrentRow(0)
    ui.remove_source()
    wait(ui)
    assert ui.docs.count() == 0 and source.exists()


def test_actual_startup_without_network(app, monkeypatch, tmp_path):
    monkeypatch.setattr("main.ROOT", tmp_path)
    monkeypatch.setattr(window, "ROOT", tmp_path)
    monkeypatch.setattr(window, "dotenv_values", lambda _: {})
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test-key")
    monkeypatch.delenv("MILO_TOOL_MODULES", raising=False)
    prefs = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    view = window.Window(prefs)
    view.show()
    wait(view)
    assert view.send_btn.isEnabled()
    assert "read_file" in view.session.tools
    assert view.session.store.folder.parent == tmp_path
    view.close()


def test_cancel_stops_owned_command(ui, tmp_path):
    import sys
    from threading import Event

    from milo import process

    started = Event()

    def run(emit):
        started.set()
        return process._run(
            [sys.executable, "-I", "-c", "import time; time.sleep(20)"], tmp_path, 30
        )

    ui.start(run, lambda _: pytest.fail("command was not cancelled"))
    assert started.wait(2)
    ui.cancel_job()
    wait(ui)
    assert "Cancelled" in ui.notice.text()
