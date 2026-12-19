"""Discover built-ins and explicitly trusted in-process extensions."""

import importlib
import inspect
import pkgutil
import warnings
from typing import get_type_hints

from google.genai import types

import milo.tools
from milo.safety import RISK_HIGH, RISK_LOW

_OPTIONAL = {
    "knowledge": {"chromadb", "pypdf", "filelock"},
    "web_search": {"ddgs"},
    "system": {"psutil"},
}


def _collect(module):
    seen = set()
    for obj in vars(module).values():
        if (
            getattr(obj, "_milo_tool", False)
            and getattr(obj, "__module__", None) == module.__name__
            and id(obj) not in seen
        ):
            seen.add(id(obj))
            yield obj


def _validate(fn):
    if not inspect.isfunction(fn) or inspect.iscoroutinefunction(fn):
        raise ValueError("Expected synchronous tool function")
    if (
        not fn.__name__.isidentifier()
        or not fn.__name__.isascii()
        or len(fn.__name__) > 64
    ):
        raise ValueError("Invalid tool name")
    if not (fn.__doc__ or "").strip() or getattr(fn, "_milo_risk", None) not in (
        RISK_LOW,
        RISK_HIGH,
    ):
        raise ValueError(f"Missing description or risk for {fn.__name__}")
    hints = get_type_hints(fn)
    if hints.get("return") is not str:
        raise ValueError(f"Expected string result for {fn.__name__}")
    for p in inspect.signature(fn).parameters.values():
        if (
            p.kind not in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
            or hints.get(p.name) not in (str, int, bool, float)
            or p.default is not p.empty
            and type(p.default) is not hints[p.name]
        ):
            raise ValueError(f"Unsupported parameter {fn.__name__}.{p.name}")
    types.FunctionDeclaration.from_callable_with_api_option(callable=fn)


def load_tools(trusted_modules=()):
    """Never import modules requested by chat, project files or dotenv."""
    modules = {}
    for item in pkgutil.iter_modules(milo.tools.__path__):
        if item.name.startswith("_"):
            continue
        name = f"milo.tools.{item.name}"
        try:
            modules[name] = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name not in _OPTIONAL.get(item.name, set()):
                raise
            warnings.warn(
                f"{name} unavailable. Missing {exc.name}", RuntimeWarning, stacklevel=2
            )
    for raw in trusted_modules:
        name = raw.strip()
        if name and name not in modules:
            if not all(part.isidentifier() for part in name.split(".")):
                raise ValueError("Invalid extension module name")
            modules[name] = importlib.import_module(name)
    tools = {}
    for module in modules.values():
        for fn in _collect(module):
            _validate(fn)
            if fn.__name__ in tools:
                other = tools[fn.__name__]
                raise ValueError(
                    f"Duplicate {fn.__name__} in {other.__module__} and {module.__name__}"
                )
            tools[fn.__name__] = fn
    if not tools:
        raise RuntimeError("No Milo tools found")
    return sorted(tools.values(), key=lambda fn: (fn.__module__, fn.__name__))
