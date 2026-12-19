"""Bounded manual Gemini tool dispatch."""

from inspect import signature
from time import monotonic

from google.genai import types

from milo.safety import Cancelled, dispatch, redact, share


def run_agent_loop(
    chat,
    user_input: str,
    tools_map: dict,
    max_iterations: int = 6,
    *,
    max_calls=24,
    max_batch=8,
    timeout=300,
):
    """One iteration is one batch. Stop the session on an incomplete turn."""
    iteration = 0
    try:
        if min(max_iterations, max_calls, max_batch, timeout) <= 0:
            raise ValueError("Invalid run budget")
        deadline = monotonic() + timeout

        def check_time():
            if monotonic() >= deadline:
                raise TimeoutError("Agent deadline exceeded")

        message = user_input
        remaining = max_calls
        while True:
            check_time()
            response = chat.send_message(message)
            check_time()
            calls = tuple(response.function_calls or ())
            if not calls:
                if not response.text:
                    raise ValueError("Model returned no usable response")
                yield {
                    "type": "final_answer",
                    "iteration": iteration,
                    "content": redact(response.text),
                }
                return
            if iteration >= max_iterations or len(calls) > min(remaining, max_batch):
                raise ValueError("Tool budget exhausted")
            iteration += 1
            remaining -= len(calls)
            message = []
            for call in calls:
                check_time()
                name = call.name
                if not name or not name.isidentifier():
                    raise ValueError("Invalid tool name")
                args = {} if call.args is None else call.args
                info = {"tool": name, "id": call.id}
                yield {"type": "tool_call", "iteration": iteration, "data": info.copy()}
                check_time()
                try:
                    fn = tools_map.get(name)
                    if fn is None:
                        raise ValueError("Unknown tool")
                    signature(fn).bind(**args)
                    result = dispatch(fn, args, deadline)
                    check_time()
                    observation = share(name, str(result))
                    check_time()
                    outcome = {"result": observation}
                except (ValueError, TypeError, OSError, RuntimeError) as exc:
                    if isinstance(exc, TimeoutError):
                        raise
                    outcome = {"error": type(exc).__name__ + ": request failed"}
                except (Cancelled, KeyboardInterrupt, EOFError):
                    yield {
                        "type": "tool_result",
                        "iteration": iteration,
                        "data": {**info, "status": "cancelled"},
                    }
                    raise
                yield {
                    "type": "tool_result",
                    "iteration": iteration,
                    "data": {**info, **outcome},
                }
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
        yield {
            "type": "error",
            "iteration": iteration,
            "content": f"{type(exc).__name__}: run stopped. Check completed actions before retrying.",
        }
