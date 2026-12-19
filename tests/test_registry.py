from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from milo import registry, safety


def module(name):
    m = ModuleType(name)

    @safety.tool()
    def hello(value: str) -> str:
        """Echo a test string."""
        return value

    hello.__module__ = name
    m.hello = m.alias = hello
    return m


@pytest.fixture
def empty(monkeypatch):
    monkeypatch.setattr(registry.pkgutil, "iter_modules", lambda _: [])


def test_explicit_extensions_only(empty, monkeypatch):
    imported = Mock(return_value=module("trusted"))
    monkeypatch.setattr(registry.importlib, "import_module", imported)
    monkeypatch.setenv("MILO_TOOL_MODULES", "untrusted")
    with pytest.raises(RuntimeError):
        registry.load_tools()
    imported.assert_not_called()
    assert len(registry.load_tools(["trusted", "trusted"])) == 1
    imported.assert_called_once_with("trusted")


def test_duplicate_origins(empty, monkeypatch):
    monkeypatch.setattr(registry.importlib, "import_module", module)
    with pytest.raises(ValueError, match="first and second"):
        registry.load_tools(["first", "second"])


@pytest.mark.parametrize(
    "attr,value", [("__doc__", ""), ("_milo_risk", "unsafe"), ("__name__", "bad-name")]
)
def test_invalid_metadata(attr, value):
    fn = module("demo").hello
    setattr(fn, attr, value)
    with pytest.raises(ValueError):
        registry._validate(fn)


def test_invalid_signature():
    @safety.tool()
    def broken(*args) -> str:
        """Invalid variable arguments."""
        return ""

    with pytest.raises(ValueError):
        registry._validate(broken)


def test_optional_vs_required(monkeypatch):
    def importer(name):
        if name == "milo.tools.web_search":
            raise ModuleNotFoundError(name="ddgs")
        return module(name)

    monkeypatch.setattr(
        registry.pkgutil,
        "iter_modules",
        lambda _: [SimpleNamespace(name="web_search"), SimpleNamespace(name="builtin")],
    )
    monkeypatch.setattr(registry.importlib, "import_module", importer)
    with pytest.warns(RuntimeWarning, match="ddgs"):
        assert len(registry.load_tools()) == 1
    monkeypatch.setattr(
        registry.importlib,
        "import_module",
        Mock(side_effect=ModuleNotFoundError(name="unexpected")),
    )
    with pytest.raises(ModuleNotFoundError):
        registry.load_tools()
