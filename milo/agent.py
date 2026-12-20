"""Bounded manual Gemini dispatch with turn-local replay protection."""

from inspect import signature
from time import monotonic, sleep
from typing import get_type_hints

import httpx
from google.genai import types

from milo import policy
from milo.safety import (
    RISK_HIGH,
    Cancelled,
    Failure,
    check_cancelled,
    dispatch,
    effect,
    redact,
    share,
)


class RunStopped(Exception):
    """A safe explanation for the CLI."""


def _check(end):
    check_cancelled()
    if monotonic() >= end:
        raise RunStopped("Agent deadline exceeded")


def _transient(exc):
    return isinstance(
        exc, (TimeoutError, ConnectionError, httpx.TransportError)
    ) or getattr(exc, "code", None) in (408, 429, 500, 502, 503, 504)


def _retry(operation, end, enabled=True):
    for attempt in range(3):
        _check(end)
        try:
            return operation()
        except Exception as exc:
            delay = 0.25 * (2**attempt)
            if (
                not enabled
                or not _transient(exc)
                or attempt == 2
                or monotonic() + delay >= end
            ):
                raise
            sleep(delay)


def _validate(fn, args):
    if fn is None:
        raise ValueError("Unknown tool")
    bound = signature(fn).bind(**args)
    hints = get_type_hints(fn)
    limits = {"top_k": 10, "max_results": 10, "limit": 30, "page": 10000}
    for key, value in bound.arguments.items():
        if key in hints and type(value) is not hints[key]:
            raise TypeError(key)
        if key in limits and hints.get(key) is int and not 1 <= value <= limits[key]:
            raise ValueError(key)
        if isinstance(value, str) and len(value) > 131072:
            raise ValueError(key)


def _execute(fn, name, args, end):
    try:
        _validate(fn, args)
    except (TypeError, ValueError):
        return {
            "error": "Unknown tool"
            if fn is None
            else "Invalid arguments. Check the tool schema.",
            "status": "invalid",
            "retryable": False,
            "effect": "none",
        }
    high = getattr(fn, "_milo_risk", None) == RISK_HIGH
    token = effect.set("none")
    try:
        result = _retry(lambda: dispatch(fn, args, end), end, enabled=not high)
        _check(end)
        value = share(name, str(result))
        failed = isinstance(result, Failure)
        return {
            "error" if failed else "result": value,
            "status": "failed" if failed else "success",
            "retryable": False,
            "effect": effect.get(),
        }
    except (Cancelled, KeyboardInterrupt, EOFError, RunStopped):
        raise
    except Exception as exc:  # noqa: BLE001 - isolate tool and provider errors
        return {
            "error": f"{type(exc).__name__}: tool failed",
            "status": "failed",
            "retryable": not high and _transient(exc),
            "effect": effect.get(),
        }
    finally:
        effect.reset(token)


def _calls(response):
    if response is None or not hasattr(response, "function_calls"):
        raise RunStopped("Malformed provider response")
    if getattr(getattr(response, "prompt_feedback", None), "block_reason", None):
        raise RunStopped("Provider blocked the prompt")
    if hasattr(response, "candidates"):
        if not response.candidates:
            raise RunStopped("Provider returned no candidates")
        reason = response.candidates[0].finish_reason
        if reason and reason != "STOP":
            raise RunStopped("Provider blocked or truncated the response")
    calls = tuple(response.function_calls or ())
    for call in calls:
        if not isinstance(call.name, str) or not call.name.isidentifier():
            raise RunStopped("Malformed tool request")
    return calls


def run_agent_loop(
    chat,
    user_input: str,
    tools_map: dict,
    max_iterations: int = 6,
    *,
    max_calls=24,
    max_batch=8,
    timeout=300,
    plan=None,
):
    """Retries resend the completed batch. They never rerun approved actions."""
    iteration = 0
    cache = {}
    failures = {}
    effects = set()
    try:
        if min(max_iterations, max_calls, max_batch, timeout) <= 0:
            raise RunStopped("Invalid run budget")
        end = monotonic() + timeout
        message = user_input
        while True:
            response = _retry(lambda message=message: chat.send_message(message), end)
            _check(end)
            calls = _calls(response)
            if not calls:
                if plan and plan.next_tool:
                    raise RunStopped(
                        f"Plan incomplete. Still waiting for {plan.next_tool}"
                    )
                if not isinstance(response.text, str) or not response.text.strip():
                    raise RunStopped("Model returned no usable response")
                yield {
                    "type": "final_answer",
                    "iteration": iteration,
                    "content": redact(response.text),
                }
                return
            if iteration >= max_iterations or len(calls) > min(max_calls, max_batch):
                raise RunStopped("Tool budget exhausted")
            # A later step must see the previous observation before choosing arguments.
            if plan and (len(calls) != 1 or calls[0].name != plan.next_tool):
                raise RunStopped("Tool request outside the reviewed sequence")
            iteration += 1
            max_calls -= len(calls)
            message = []
            for index, call in enumerate(calls):
                _check(end)
                name = call.name
                args = {} if call.args is None else call.args
                if not isinstance(args, dict):
                    raise RunStopped("Malformed tool arguments")
                fn = tools_map.get(name)
                fingerprint = (name, repr(sorted(args.items())))
                key = call.id or (iteration, index)
                info = {"tool": name, "id": call.id or f"{iteration}.{index}"}
                if plan:
                    info["step"] = plan.completed + 1
                    info["steps"] = len(plan.steps)
                yield {"type": "tool_call", "iteration": iteration, "data": info.copy()}
                _check(end)
                if key in cache:
                    previous, outcome = cache[key]
                    if previous != fingerprint:
                        raise RunStopped("Call ID reused with different arguments")
                    if outcome["status"] != "success":
                        raise RunStopped("Repeated failure prevented")
                    info["replayed"] = True
                else:
                    if fingerprint in failures or (
                        not call.id and fingerprint in effects
                    ):
                        raise RunStopped(
                            "Repeated failure or duplicate action prevented"
                        )
                    try:
                        outcome = _execute(fn, name, args, end)
                    except (Cancelled, KeyboardInterrupt, EOFError):
                        yield {
                            "type": "tool_result",
                            "iteration": iteration,
                            "data": {**info, "status": "cancelled"},
                        }
                        raise
                    cache[key] = (fingerprint, outcome)
                    if outcome["status"] != "success":
                        failures[fingerprint] = (
                            policy.ROOT / args["path"]
                            if name == "read_file" and outcome["status"] == "failed"
                            else None
                        )
                    elif outcome["effect"] == "completed" and name in {
                        "write_file",
                        "patch_code",
                    }:
                        # The file has changed. Only its failed reads can be retried.
                        changed = policy.ROOT / args["path"]
                        failures = {
                            request: path
                            for request, path in failures.items()
                            if path != changed
                        }
                    if outcome["effect"] != "none":
                        effects.add(fingerprint)
                if plan and outcome["status"] == "success" and not info.get("replayed"):
                    plan.completed += 1
                yield {
                    "type": "tool_result",
                    "iteration": iteration,
                    "data": {**info, **outcome},
                }
                if outcome["effect"] == "uncertain":
                    raise RunStopped(
                        "Action completion uncertain. Inspect the workspace before retrying."
                    )
                message.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            name=name, id=call.id, response=outcome
                        )
                    )
                )
    except (Cancelled, KeyboardInterrupt, EOFError):
        yield {
            "type": "cancelled",
            "iteration": iteration,
            "content": "Cancelled. Earlier actions may have completed.",
        }
    except Exception as exc:  # noqa: BLE001 - provider boundary
        reason = (
            str(exc)
            if isinstance(exc, RunStopped)
            else f"{type(exc).__name__}: run stopped"
        )
        yield {
            "type": "error",
            "iteration": iteration,
            "content": reason + ". Check completed actions before retrying.",
        }
