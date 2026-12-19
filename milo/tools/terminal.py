from milo.process import command
from milo.safety import RISK_HIGH, tool


@tool(risk=RISK_HIGH, prepared=True)
def run_pytest(test_path: str = ".") -> str:
    """Run pytest on a workspace path after approval."""
    return command("pytest", [test_path])


@tool(risk=RISK_HIGH, prepared=True)
def run_linter(path: str = ".") -> str:
    """Check a workspace path with Ruff after approval."""
    return command("ruff", [path])
