import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google import genai
from google.genai import types

from main import agent_config
from milo.agent import run_agent_loop
from milo.registry import load_tools
from milo.safety import RISK_HIGH, approver, tool


@pytest.fixture(autouse=True)
def consent():
    token = approver.set(lambda _: True)
    yield
    approver.reset(token)


def requests(*ids):
    return SimpleNamespace(
        function_calls=[types.FunctionCall(name="sample", id=i, args={}) for i in ids]
    )


done = SimpleNamespace(function_calls=[], text="done")


def test_real_sdk_manual(monkeypatch):
    executed = []

    @tool()
    def sample() -> str:
        """Record invocation."""
        executed.append(1)
        return "ok"

    def reply(part):
        return types.HttpResponse(
            headers={},
            body=json.dumps(
                {
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [part]},
                            "finishReason": "STOP",
                        }
                    ]
                }
            ),
        )

    client = genai.Client(api_key="test-key")
    transport = Mock(
        side_effect=[
            reply({"functionCall": {"name": "sample", "args": {}, "id": "one"}}),
            reply({"text": "done"}),
        ]
    )
    monkeypatch.setattr(client._api_client, "request", transport)
    chat = client.chats.create(
        model="gemini-3.5-flash-lite", config=agent_config([*load_tools(), sample])
    )
    events = run_agent_loop(chat, "start", {"sample": sample})
    assert next(events)["type"] == "tool_call"
    assert executed == []
    assert list(events)[-1]["type"] == "final_answer"
    assert executed == [1]
    assert transport.call_count == 2


def test_order_and_limit():
    chat = Mock()
    chat.send_message.side_effect = [
        requests("a", "b"),
        *[requests(str(i)) for i in range(5)],
        done,
    ]
    events = list(run_agent_loop(chat, "start", {"sample": tool()(lambda: "ok")}))
    assert events[-1]["type"] == "final_answer"
    assert chat.send_message.call_count == 7
    parts = chat.send_message.call_args_list[1].args[0]
    assert [part.function_response.id for part in parts] == ["a", "b"]
    assert [e["type"] for e in events] == ["tool_call", "tool_result"] * 7 + [
        "final_answer"
    ]


@pytest.mark.parametrize(
    "options,count",
    [
        ({"max_batch": 1}, 0),
        ({"max_iterations": 0}, 0),
        ({"max_iterations": 1}, 2),
        ({"max_calls": 2}, 2),
    ],
)
def test_budget(options, count):
    chat = Mock()
    chat.send_message.return_value = requests("a", "b")
    seen = []
    events = list(
        run_agent_loop(
            chat, "start", {"sample": tool()(lambda: seen.append(1))}, **options
        )
    )
    assert events[-1]["type"] == "error"
    assert len(seen) == count


def test_denial_stops_batch():
    chat = Mock()
    chat.send_message.return_value = requests("a", "b", "c")
    seen = []
    answers = iter([True, True, False])
    approver.set(lambda _: next(answers))
    fn = tool(risk=RISK_HIGH)(lambda: seen.append(1))
    events = list(run_agent_loop(chat, "start", {"sample": fn}))
    assert events[-1]["type"] == "cancelled"
    assert seen == [1]
    assert chat.send_message.call_count == 1


def test_unknown_tool():
    chat = Mock()
    chat.send_message.side_effect = [requests("a"), done]
    events = list(run_agent_loop(chat, "start", {}))
    assert "error" in events[1]["data"]
    assert events[-1]["type"] == "final_answer"


def test_lost_response_and_replayed_id(monkeypatch):
    monkeypatch.setattr("milo.agent.sleep", lambda _: None)
    chat = Mock()
    chat.send_message.side_effect = [
        requests("write"),
        ConnectionError(),
        requests("write"),
        done,
    ]
    writes = []
    fn = tool(risk=RISK_HIGH)(lambda: writes.append(1))
    events = list(run_agent_loop(chat, "start", {"sample": fn}))
    assert writes == [1]
    assert events[1]["data"]["effect"] == "completed"
    assert events[3]["data"]["replayed"]
    assert chat.send_message.call_args_list[1] == chat.send_message.call_args_list[2]
    assert events[-1]["type"] == "final_answer"


def test_invalid_then_corrected():
    @tool()
    def sample(limit: int) -> str:
        return str(limit)

    bad, good = requests("bad"), requests("good")
    bad.function_calls[0].args = {"limit": True}
    good.function_calls[0].args = {"limit": 2}
    chat = Mock()
    chat.send_message.side_effect = [bad, good, done]
    events = list(run_agent_loop(chat, "start", {"sample": sample}))
    assert events[1]["data"]["status"] == "invalid"
    assert events[3]["data"]["result"] == "2"


def test_transient_read_and_rate_limit(monkeypatch):
    monkeypatch.setattr("milo.agent.sleep", lambda _: None)

    class Busy(Exception):
        code = 429

    chat = Mock()
    chat.send_message.side_effect = [Busy(), requests("a"), done]
    reads = Mock(side_effect=[TimeoutError(), "ok"])
    events = list(run_agent_loop(chat, "go", {"sample": tool()(lambda: reads())}))
    assert events[1]["data"]["result"] == "ok"
    assert reads.call_count == 2


def test_uncertain_write_stops():
    @tool(risk=RISK_HIGH)
    def sample():
        raise OSError("sensitive")

    chat = Mock()
    chat.send_message.return_value = requests("one", "two")
    events = list(run_agent_loop(chat, "start", {"sample": sample}))
    assert events[1]["data"]["effect"] == "uncertain"
    assert events[-1]["type"] == "error"
    assert "sensitive" not in str(events)
    assert chat.send_message.call_count == 1


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(candidates=[]),
        SimpleNamespace(prompt_feedback=SimpleNamespace(block_reason="SAFETY")),
        SimpleNamespace(function_calls=[], text="  "),
        None,
    ],
)
def test_bad_response(response):
    chat = Mock()
    chat.send_message.return_value = response
    assert list(run_agent_loop(chat, "start", {}))[-1]["type"] == "error"


def test_read_after_creation(tmp_path, monkeypatch):
    from milo import policy
    from milo.tools.file_ops import read_file, write_file

    monkeypatch.setattr(policy, "ROOT", tmp_path)
    path = "nonexistent_file.txt"
    content = "Recovery test successful"

    def request(name, **args):
        return SimpleNamespace(
            function_calls=[types.FunctionCall(name=name, args=args)]
        )

    chat = Mock()
    chat.send_message.side_effect = [
        request("read_file", path=path),
        request("write_file", path=path, content=content),
        request("read_file", path=path),
        done,
    ]
    tools = {"read_file": read_file, "write_file": write_file}
    events = list(run_agent_loop(chat, "start", tools))
    assert events[1]["data"]["status"] == "failed"
    assert events[3]["data"]["effect"] == "completed"
    assert events[-1]["type"] == "final_answer"
    assert events[5]["data"]["result"] == content


def test_repeat_failure():
    chat = Mock()
    chat.send_message.side_effect = [requests("a"), requests("b")]
    events = list(run_agent_loop(chat, "start", {}))
    assert "Repeated" in events[-1]["content"]


def test_command_failure_has_error_outcome():
    from milo.safety import Failure

    chat = Mock()
    chat.send_message.side_effect = [requests("a"), done]
    events = list(
        run_agent_loop(
            chat, "start", {"sample": tool()(lambda: Failure("Exit Code: 1"))}
        )
    )
    assert events[1]["data"]["status"] == "failed"
    assert "error" in events[1]["data"] and "result" not in events[1]["data"]


def test_exhausted_retries(monkeypatch):
    monkeypatch.setattr("milo.agent.sleep", lambda _: None)
    chat = Mock()
    chat.send_message.side_effect = ConnectionError()
    assert list(run_agent_loop(chat, "start", {}))[-1]["type"] == "error"
    assert chat.send_message.call_count == 3
