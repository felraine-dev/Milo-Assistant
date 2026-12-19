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
