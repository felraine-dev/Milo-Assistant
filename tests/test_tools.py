import pytest

from milo.registry import load_tools
from milo.safety import RISK_HIGH, RISK_LOW, approver
from milo.tools.terminal import run_linter

# Automatically discover every tool in Milo's toolchain
discovered_tools = load_tools()


@pytest.mark.parametrize(
    "tool_fn", discovered_tools, ids=lambda fn: f"{fn.__module__}.{fn.__name__}"
)
def test_tool_contracts(tool_fn):
    """Ensure every discovered tool is valid, callable, and properly documented."""
    # 1. Must be callable
    assert callable(tool_fn), f"Tool {tool_fn.__name__} is not callable."

    # 2. Must have a docstring for the LLM to understand its purpose
    assert tool_fn.__doc__ and len(tool_fn.__doc__.strip()) > 10, (
        f"Tool {tool_fn.__name__} is missing a descriptive docstring."
    )

    # 3. Must be flagged as a milo tool
    assert getattr(tool_fn, "_milo_tool", False), (
        f"Function {tool_fn.__name__} does not have the _milo_tool attribute."
    )

    # 4. Validate risk against known low/high formats
    risk_level = tool_fn._milo_risk
    assert risk_level in (RISK_LOW, RISK_HIGH), (
        f"Tool {tool_fn.__name__} has an invalid risk level: {risk_level}"
    )


def test_linter_execution():
    """Run linter on a known file and verify output format."""
    token = approver.set(lambda _: True)
    try:
        assert run_linter("milo/tools/terminal.py").startswith("Exit Code: 0\n")
    finally:
        approver.reset(token)


def test_inventory():
    assert len(discovered_tools) == 19
    assert sum(fn._milo_risk == RISK_HIGH for fn in discovered_tools) == 8
