from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google import genai
from google.genai import types

from main import agent_config
from milo import policy, safety
from milo.commands import command
from milo.memory import MemoryStore
from milo.session import Session


@pytest.fixture(autouse=True)
def consent():
    token = safety.approver.set(lambda _: True)
    yield
    safety.approver.reset(token)


def answer(text="ok"):
    return SimpleNamespace(
        function_calls=[],
        text=text,
        usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=5, total_token_count=18
        ),
    )


def session(root):
    factory = Mock()
    factory.return_value.send_message.return_value = answer()
    return Session(root, factory, {})


def ask(s, question):
    events = list(s.run(question))
    assert events[-1]["type"] == "final_answer", events
    return events[-1]


def test_temporary_default(tmp_path):
    s = session(tmp_path)
    ask(s, "my first question")
    ask(s, "what was my last question?")
    assert [m.role for m in s.make_chat.call_args.args[0]] == ["user", "model"]
    assert "36 reported" in command(s, "/tokens")
    assert not (tmp_path / ".milo_memory").exists()
    assert session(tmp_path).context.version == 0


def test_summary_picks_relevant_sentence(tmp_path):
    s = session(tmp_path)
    s.new("Interview")
    s.make_chat.return_value.send_message.return_value = answer(
        "Thanks for asking. Aurora uses PostgreSQL. Let me know if you want details."
    )
    ask(s, "Which database does Aurora use?")
    for _ in range(6):
        ask(s, "continue")
    assert "Aurora uses PostgreSQL" in s.context.summary
    assert "Thanks for asking" not in s.context.summary
    assert (tmp_path / ".milo_memory" / ".gitignore").read_text().strip() == "*"


def test_cli_commands_do_not_send_chat_requests(tmp_path):
    s = session(tmp_path)
    safety.approver.set(lambda _: False)
    for line in ("/new local", "/remember personal note"):
        with pytest.raises(safety.Cancelled):
            command(s, line)
    for line in ("/help", "/chats", "/memories", "/tokens", "/context", "/history"):
        assert command(s, line)
    s.make_chat.assert_not_called()
    assert not s.store.path.exists()


def test_restart_and_delete(tmp_path):
    s = session(tmp_path)
    command(s, "/new Project Aurora")
    ask(s, "Use FastAPI")
    other = session(tmp_path)
    assert "Project Aurora" in command(other, "/chats")
    command(other, "/resume 1")
    assert "Use FastAPI" in command(other, "/history")
    ask(other, "what stack?")
    assert other.make_chat.call_args.args[0][0].parts[0].text == "Use FastAPI"
    assert other.context.total == 36
    command(other, "/delete 1")
    assert other.context.chat_id is None
    assert not other.store.history(1)
    with pytest.raises(ValueError):
        other.resume(1)
    assert "warning" in ask(s, "stale save")
    assert not s.store.chats()


def test_notes_and_approval(tmp_path):
    s = session(tmp_path)
    command(s, "/remember My editor is VS Code")
    command(s, "/remember My editor is VS Code")
    command(s, "/remember I enjoy apples")
    s = session(tmp_path)
    assert len(s.store.notes()) == 2
    ask(s, "which editor do I use?")
    sent = s.make_chat.return_value.send_message.call_args.args[0]
    assert "VS Code" in sent and "apples" not in sent
    safety.approver.set(lambda _: False)
    before = s.make_chat.call_count
    assert list(s.run("editor?"))[-1]["type"] == "cancelled"
    assert s.make_chat.call_count == before
    with pytest.raises(safety.Cancelled):
        command(s, "/forget 1")
    safety.approver.set(lambda _: True)
    command(s, "/forget 1")
    assert not s.store.relevant("editor")
    assert "VS Code" not in command(s, "/memories")


def test_compaction_pagination_and_redaction(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "private-example-value")
    s = session(tmp_path)
    s.new("Research")
    for n in range(12):
        ask(s, f"question {n} private-example-value")
    assert len(s.context.recent) == 6 and "question 5 " in s.context.summary
    assert "question 6 " in s.context.recent[0].question
    assert len(s.context.summary) <= 1800
    assert "private-example-value" not in s.context.preview()
    assert "Turn 1\n" in command(s, "/history 3")
    assert "private-example-value" not in command(s, "/history 3")
    other = session(tmp_path)
    other.resume(1)
    assert other.context == s.context
    ask(other, "more")
    assert (
        "older_excerpts" in other.make_chat.return_value.send_message.call_args.args[0]
    )


def test_large_context(tmp_path):
    s = session(tmp_path)
    s.new("Long")
    s.make_chat.return_value.send_message.return_value = answer("a" * 20000)
    for _ in range(5):
        ask(s, "q" * 10000)
    assert s.context.size <= 12000
    assert s.context == s.store.resume(1)
    assert len(s.store.history(1)[0][2]) == 20000


def test_workspace_isolation(tmp_path):
    root = tmp_path / "a"
    root.mkdir()
    s = session(root)
    s.new("first")
    command(s, "/remember favorite editor")
    assert not MemoryStore(tmp_path).notes()
    assert not MemoryStore(tmp_path).chats()
    with pytest.raises(ValueError):
        policy.workspace(".milo_memory/history.sqlite3", root=root)


def test_denied_resume_and_cancelled_action(tmp_path):
    s = session(tmp_path)
    s.new("first")
    ask(s, "hello")
    s.new()
    safety.approver.set(lambda _: False)
    with pytest.raises(safety.Cancelled):
        s.resume(1)
    assert s.context.chat_id is None
    safety.approver.set(lambda _: True)
    s.resume(1)
    s.tools["action"] = safety.tool(risk="high")(lambda: "private")
    s.make_chat.return_value.send_message.return_value = SimpleNamespace(
        function_calls=[types.FunctionCall(name="action", args={})]
    )
    safety.approver.set(lambda _: False)
    assert list(s.run("cancel me"))[-1]["type"] == "cancelled"
    assert len(s.store.history(1)) == 1
    assert s.context.version == 0
    assert s.usage.missing == 1


def test_multi_step_usage_and_no_tool_transcripts(tmp_path):
    s = session(tmp_path)
    s.new("test")
    s.tools["sample"] = safety.tool()(lambda: "private intermediate output")
    step = answer()
    step.function_calls = [types.FunctionCall(name="sample", args={})]
    s.make_chat.return_value.send_message.side_effect = [step, answer()]
    ask(s, "test")
    assert s.usage.total == 36 and s.usage.responses == 2
    assert s.store.history(1) == [(1, "test", "ok")]
    assert "private intermediate output" not in s.context.preview()


def test_real_sdk_history_offline(tmp_path, monkeypatch):
    client = genai.Client(api_key="fake")
    response = types.HttpResponse(
        headers={},
        body='{"candidates":[{"content":{"role":"model","parts":[{"text":"ok"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":8,"candidatesTokenCount":2,"totalTokenCount":10}}',
    )
    request = Mock(return_value=response)
    monkeypatch.setattr(client._api_client, "request", request)
    s = Session(
        tmp_path,
        lambda previous: client.chats.create(
            model="gemini-3.5-flash-lite", config=agent_config([]), history=previous
        ),
        {},
    )
    ask(s, "first")
    ask(s, "second")
    assert s.context.total == 20
    assert len(request.call_args.args[2]["contents"]) == 3
