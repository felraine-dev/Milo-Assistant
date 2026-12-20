"""Approval boundaries for local actions and outbound observations."""

import os
import re
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from time import monotonic

RISK_LOW = "low"
RISK_HIGH = "high"
deadline = ContextVar("deadline", default=float("inf"))
approver = ContextVar("approver", default=None)
# Embedded callers stay strict unless their host explicitly selects quiet mode.
review_all = ContextVar("review_all", default=True)
cancel_event = ContextVar("cancel_event", default=None)


effect = ContextVar("effect", default="none")


class Failure(str):
    """A displayable negative result that retains the existing string interface."""


def _perform(preview, operation):
    approve(preview)
    effect.set("uncertain")
    result = operation()
    effect.set("completed")
    return result


class Cancelled(Exception):
    pass


def check_cancelled():
    event = cancel_event.get()
    if event is not None and event.is_set():
        raise Cancelled


def redact(text):
    for key, value in os.environ.items():
        if (
            value
            and len(value) >= 6
            and re.search("KEY|TOKEN|SECRET|PASSWORD", key, re.IGNORECASE)
        ):
            text = text.replace(value, "[redacted]")
    return re.sub(
        r"(?im)(?:api[_-]?key|password|token|secret|authorization)[\"']?\s*[:=].*",
        "[redacted]",
        text,
    )


def display(text):
    return "".join(c if c.isprintable() or c == "\n" else ascii(c)[1:-1] for c in text)


def confirm(action):
    print(f"\n[Milo] Confirmation required\n{action}\n")
    return input("Proceed? [y/N]: ").strip().lower() in {"y", "yes"}


def approve(action, *, routine=False):
    check_cancelled()
    ask = approver.get()
    if routine and not review_all.get() and ask is not None:
        if monotonic() >= deadline.get():
            raise TimeoutError
        return
    try:
        if ask is None or ask(display(redact(action))) is not True:
            raise Cancelled
    except (OSError, EOFError, KeyboardInterrupt) as exc:
        raise Cancelled from exc
    check_cancelled()
    if monotonic() >= deadline.get():
        raise TimeoutError


@dataclass(frozen=True)
class Action:
    preview: str
    perform: Callable


def tool(*, risk=RISK_LOW, prepared=False):
    """Prepared tools perform only validation before returning an Action."""
    if risk not in (RISK_HIGH, RISK_LOW) or prepared and risk != RISK_HIGH:
        raise ValueError("Invalid risk")

    def decorator(fn):
        @wraps(fn)
        def guarded(*args, **kwargs):
            if prepared:
                plan = fn(*args, **kwargs)
                if isinstance(plan, Action):
                    return _perform(plan.preview, plan.perform)
                return plan
            if risk == RISK_HIGH:
                return _perform(
                    f"Run {fn.__name__} with {args!r} {kwargs!r}",
                    lambda: fn(*args, **kwargs),
                )
            return fn(*args, **kwargs)

        guarded._milo_tool = True
        guarded._milo_risk = risk
        return guarded

    return decorator


def dispatch(fn, args, end):
    check_cancelled()
    if not getattr(fn, "_milo_tool", False) or getattr(fn, "_milo_risk", None) not in (
        RISK_HIGH,
        RISK_LOW,
    ):
        raise Cancelled
    token = deadline.set(end)
    try:
        return fn(**args)
    finally:
        deadline.reset(token)


def share(name, result):
    value = redact(result)[:8192]
    if len(result) > 8192:
        value += "\n[truncated]"
    approve(f"Send {name} result to Gemini?\n{value}", routine=True)
    return value
