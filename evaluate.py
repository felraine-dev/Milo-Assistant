"""Run reproducible Milo workflow checks. No project tools or personal index."""

import argparse
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import chromadb
from dotenv import dotenv_values
from google import genai
from google.genai import types

from main import MODEL, PROMPT_VERSION, agent_config
from milo import index
from milo.planning import PLANNER_VERSION, generate
from milo.safety import approver, tool
from milo.session import Session
from milo.tools.knowledge import retrieve


@tool()
def lookup_code(project: str) -> str:
    """Fetch the test code for project Aurora."""
    if project != "Aurora":
        raise ValueError("Unknown project")
    return "Cobalt"


@tool()
def lookup_color(code: str) -> str:
    """Fetch the display color for an exact test code."""
    if code != "Cobalt":
        raise ValueError("Unknown code")
    return "Azure"


TOOLS = {fn.__name__: fn for fn in (lookup_code, lookup_color)}
TASK = "Use lookup_code for Aurora, then lookup_color with the returned code. Answer only with the display color."
DOCS = {
    "db.md": "Aurora stores records in PostgreSQL.",
    "ui.md": "Neptune uses React for the interface.",
    "art.md": "The logo is a violet fox.",
}
QUERIES = [
    ("Which database stores Aurora records?", "db.md"),
    ("What framework powers the Neptune interface?", "ui.md"),
    ("Describe the logo.", "art.md"),
    ("How do I repair a submarine engine?", None),
]


def _workflow(root, case, client):
    """Test only synthetic read-only tools, even in live mode."""
    if client:

        def factory(history):
            return client.chats.create(
                model=MODEL, config=agent_config(list(TOOLS.values())), history=history
            )

        def planner(prompt, tools):
            return generate(client, MODEL, prompt, tools)
    else:
        # These fixtures check orchestration, never the quality of a language model.
        def planner(prompt, tools):
            steps = [{"tool": name, "goal": name} for name in tools]
            return SimpleNamespace(text=json.dumps({"steps": steps}))

        calls = [
            ("lookup_code", {"project": "Aurora"}),
            ("lookup_color", {"code": "Cobalt"}),
        ]
        if case == "correct":
            calls.insert(0, ("lookup_code", {}))
        answers = iter(
            [
                SimpleNamespace(
                    function_calls=[types.FunctionCall(name=name, args=args, id=str(i))]
                )
                for i, (name, args) in enumerate(calls)
            ]
            + [SimpleNamespace(function_calls=[], text="Azure")]
        )

        def factory(history):
            return SimpleNamespace(send_message=lambda message: next(answers))

    s = Session(root, factory, TOOLS, planner=planner)
    token = approver.set(lambda _: case != "decline")
    try:
        events = list(s.run(TASK, planned=case != "direct"))
    finally:
        approver.reset(token)
    last = events[-1]
    results = [e["data"] for e in events if e["type"] == "tool_result"]
    successful = [
        d["tool"] for d in results if d["status"] == "success" and not d.get("replayed")
    ]
    passed = (
        last["type"] == "final_answer"
        and last["content"].strip().casefold() == "azure"
        and successful == list(TOOLS)
    )
    if case == "decline":
        passed = last["type"] == "cancelled" and not any(
            e["type"] == "tool_call" for e in events
        )
    if case == "correct":
        passed = passed and results[0]["status"] == "invalid"
    return {
        "case": case,
        "passed": passed,
        "terminal": last["type"],
        "calls": s.stats.calls,
        "failures": s.stats.failures,
        "seconds": round(s.stats.elapsed, 3),
        "prompt_tokens": s.usage.prompt,
        "candidate_tokens": s.usage.output,
        "total_tokens": s.usage.total
        if s.usage.responses and not s.usage.missing
        else None,
    }


def _retrieval(root, client):
    texts = [*DOCS.values(), *[q for q, _ in QUERIES]]
    if client:
        response = client.models.embed_content(
            model="gemini-embedding-001", contents=texts
        )
        vectors = [e.values for e in response.embeddings]
    else:
        # Use simple keyword features with an out-of-domain dimension.
        def features(text):
            hits = [
                float(word in text.lower()) for word in ("aurora", "neptune", "logo")
            ]
            return [*hits, float(not any(hits))]

        vectors = list(map(features, texts))
    if len(vectors) != len(texts):
        raise ValueError("Embedding count mismatch")
    db = chromadb.EphemeralClient(
        settings=chromadb.config.Settings(anonymized_telemetry=False)
    )
    state = index.fresh(root, "evaluation", "single")
    store = db.create_collection(
        "eval_" + uuid4().hex,
        metadata={"hnsw:space": "cosine"},
        embedding_function=None,
    )
    cases = []
    try:
        for i, (source, text) in enumerate(DOCS.items()):
            index.stage(store, state, source, [text], [vectors[i]], source)
        for (query, expected), vec in zip(QUERIES, vectors[len(DOCS) :], strict=True):
            result = retrieve(store, state, [vec], 1)
            passed = (
                result.startswith(f"[{expected} | chunk 1]")
                if expected
                else result == "No sufficiently relevant context found."
            )
            actual = (
                result[1:].split(" | chunk ", 1)[0] if result.startswith("[") else None
            )
            cases.append(
                {
                    "query": query,
                    "expected": expected,
                    "actual": actual,
                    "passed": passed,
                }
            )
    finally:
        db.delete_collection(store.name)
    return cases


def evaluate(client=None, rates=None):
    with TemporaryDirectory() as tmp:
        cases = ["direct", "planned", "decline"]
        if not client:
            cases.append("correct")
        runs = [_workflow(Path(tmp), case, client) for case in cases]
        retrieval = _retrieval(Path(tmp), client)
    if rates:
        for run in runs:
            if run["total_tokens"] is not None:
                run["estimated_usd"] = round(
                    (
                        run["prompt_tokens"] * rates[0]
                        + (run["total_tokens"] - run["prompt_tokens"]) * rates[1]
                    )
                    / 1_000_000,
                    8,
                )
    return {
        "mode": "live" if client else "offline fixtures",
        "model": MODEL if client else None,
        "agent_prompt": PROMPT_VERSION,
        "planner_prompt": PLANNER_VERSION,
        "agent_cases": runs,
        "workflow_pass_rate": sum(r["passed"] for r in runs) / len(runs),
        "retrieval_cases": retrieval,
        "hit_at_1": sum(r["passed"] for r in retrieval if r["expected"])
        / sum(bool(r["expected"]) for r in retrieval),
        "abstention_passed": all(r["passed"] for r in retrieval if not r["expected"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Send synthetic cases to Gemini. API charges may apply.",
    )
    parser.add_argument(
        "--rates",
        type=float,
        nargs=2,
        metavar=("INPUT", "OUTPUT"),
        help="USD per million chat tokens",
    )
    args = parser.parse_args()
    if args.rates and (
        not args.live or any(not math.isfinite(rate) or rate < 0 for rate in args.rates)
    ):
        parser.error("Use non-negative rates with --live")
    client = None
    if args.live:
        key = os.getenv("GEMINI_API_KEY") or dotenv_values(".env").get("GEMINI_API_KEY")
        if not key:
            parser.error("Set GEMINI_API_KEY for live evaluation")
        client = genai.Client(api_key=key, http_options={"timeout": 30000})
    try:
        report = evaluate(client, args.rates)
    finally:
        if client:
            client.close()
    print(json.dumps(report, indent=2))
    if not all(
        case["passed"] for case in report["agent_cases"] + report["retrieval_cases"]
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
