import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google import genai
from google.genai import types

import evaluate
from main import MODEL
from milo.commands import command
from milo.planning import Progress, generate
from milo.safety import approver, tool
from milo.session import Session


def reply(text="ok", calls=()):
    return SimpleNamespace(
        text=text,
        function_calls=calls,
        usage_metadata=SimpleNamespace(
            total_token_count=10, prompt_token_count=7, candidates_token_count=3
        ),
    )


def request(name, id="call", **args):
    return types.FunctionCall(name=name, id=id, args=args)


def plan(*names):
    return reply(
        json.dumps(
            {
                "steps": [
                    {"tool": name, "goal": "Check the test marker"} for name in names
                ]
            }
        )
    )


@pytest.fixture
def session(tmp_path):
    token = approver.set(lambda _: True)
    effects = []

    @tool(risk="high")
    def change(value: str) -> str:
        """Set the synthetic marker."""
        effects.append(value)
        return "done"

    @tool()
    def inspect_marker() -> str:
        """Check the synthetic marker."""
        return effects[-1]

    s = Session(
        tmp_path,
        Mock(),
        {"change": change, "inspect_marker": inspect_marker},
        planner=Mock(return_value=plan("change", "inspect_marker")),
    )
    yield s, effects
    approver.reset(token)


def test_planner_sdk_schema_without_tools(monkeypatch, session):
    s, _ = session
    client = genai.Client(api_key="fake")
    data = {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": plan("change").text}]},
                "finishReason": "STOP",
            }
        ]
    }
    transport = Mock(return_value=types.HttpResponse(headers={}, body=json.dumps(data)))
    monkeypatch.setattr(client._api_client, "request", transport)
    response = generate(client, MODEL, "change marker", s.tools)
    payload = transport.call_args.args[2]
    assert not payload.get("tools")
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseJsonSchema" in payload["generationConfig"]
    assert Progress.parse(response, s.tools).next_tool == "change"


@pytest.mark.parametrize(
    "bad",
    [
        reply("not JSON"),
        plan(),
        plan("unknown"),
        plan(*["change"] * 6),
        reply('{"steps":[{"tool":"change","goal":"x","approved":true}]}'),
        plan("change\nx"),
    ],
)
def test_bad_plan_never_dispatches(session, bad):
    s, effects = session
    s.planner.return_value = bad
    assert list(s.run("task", planned=True))[-1]["type"] == "error"
    assert not effects
    s.make_chat.assert_not_called()


def test_declining_review_keeps_chat(session):
    s, effects = session
    s.new("saved")
    approver.set(lambda _: False)
    events = list(s.run("task", planned=True))
    assert [e["type"] for e in events] == ["plan", "cancelled"]
    assert s.context.chat_id == 1 and not effects
    assert s.usage.total == 10
    s.make_chat.assert_not_called()


def test_review_does_not_authorize_action(session):
    s, effects = session
    approvals = iter([True, False])
    approver.set(lambda _: next(approvals))
    s.make_chat.return_value.send_message.return_value = reply(
        calls=[request("change", value="ok")]
    )
    assert list(s.run("task", planned=True))[-1]["type"] == "cancelled"
    assert not effects


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [request("inspect_marker")],
        [request("change", value="x"), request("inspect_marker")],
    ],
)
def test_early_or_unplanned_calls(session, calls):
    s, effects = session
    s.make_chat.return_value.send_message.return_value = reply(calls=calls)
    assert list(s.run("task", planned=True))[-1]["type"] == "error"
    assert not effects


def test_correction_and_verification(session):
    s, effects = session
    s.new("test")
    s.make_chat.return_value.send_message.side_effect = [
        reply(calls=[request("change", "bad")]),
        reply(calls=[request("change", "corrected", value="blue")]),
        reply(calls=[request("inspect_marker", "check")]),
        reply("blue"),
    ]
    events = list(s.run("marker", planned=True))
    assert effects == ["blue"]
    assert events[-1]["type"] == "final_answer"
    assert [e["data"]["step"] for e in events if e["type"] == "tool_call"] == [1, 1, 2]
    assert s.stats.failures == 1 and s.usage.total == 50
    assert "2/2" in command(s, "/stats")
    assert s.store.history(1) == [(1, "marker", "blue")]


def test_replay_cannot_satisfy_second_step(session):
    s, effects = session
    s.planner.return_value = plan("change", "change")
    first = reply(calls=[request("change", value="x")])
    s.make_chat.return_value.send_message.side_effect = [first, first, reply()]
    assert list(s.run("task", planned=True))[-1]["type"] == "error"
    assert effects == ["x"]
    assert s.stats.replays == 1 and s.stats.plan.completed == 1


def test_evaluation_is_offline(monkeypatch):
    monkeypatch.setattr(genai, "Client", Mock(side_effect=AssertionError))
    report = evaluate.evaluate()
    assert report["workflow_pass_rate"] == report["hit_at_1"] == 1
    assert report["abstention_passed"]
    assert all(row["total_tokens"] is None for row in report["agent_cases"])


def test_live_comparison_with_fake_provider():
    client = Mock()
    client.models.generate_content.return_value = plan("lookup_code", "lookup_color")

    def chat(**kwargs):
        assert {fn.__name__ for fn in kwargs["config"].tools} == set(evaluate.TOOLS)
        stub = Mock()
        stub.send_message.side_effect = [
            reply(calls=[request("lookup_code", "one", project="Aurora")]),
            reply(calls=[request("lookup_color", "two", code="Cobalt")]),
            reply("Azure"),
        ]
        return stub

    client.chats.create.side_effect = chat
    vectors = [[int(i == j) for i in range(4)] for j in (0, 1, 2, 0, 1, 2, 3)]
    client.models.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=v) for v in vectors]
    )
    report = evaluate.evaluate(client, rates=(1, 2))
    direct, planned, declined = report["agent_cases"]
    assert all(r["passed"] for r in report["agent_cases"])
    assert direct["total_tokens"] == 30
    assert planned["total_tokens"] == 40
    assert planned["estimated_usd"] == pytest.approx(52 / 1_000_000)
    assert declined["calls"] == 0 and declined["total_tokens"] == 10
    assert report["hit_at_1"] == 1 and report["abstention_passed"]


def test_planning_does_not_share_history_or_notes(session):
    s, _ = session
    s.store.remember("marker preference private")
    approver.set(lambda _: False)
    list(s.run("check marker", planned=True))
    s.planner.assert_called_once_with("check marker", s.tools)
    s.make_chat.assert_not_called()
