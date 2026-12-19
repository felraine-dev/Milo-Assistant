"""Small text edits with stale-preview protection."""

import difflib
import os
import tempfile

from milo.policy import workspace
from milo.safety import RISK_HIGH, Action, tool


def _snapshot(path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 128 * 1024:
        raise ValueError("Expected a small file")
    return path.read_bytes()


def _decode(data):
    if b"\0" in data:
        raise ValueError("Binary file")
    return data.decode("utf-8-sig")


@tool()
def read_file(path: str, start_line: int = 1) -> str:
    """Read up to 6000 characters from a small UTF-8 file, starting at a one-based line."""
    data = _snapshot(workspace(path))
    if data is None:
        raise FileNotFoundError
    lines = _decode(data).splitlines(True)
    if not 1 <= start_line <= max(1, len(lines)):
        raise ValueError("Line out of range")
    text = "".join(lines[start_line - 1 :])
    return text[:6000] + ("\n[truncated]" if len(text) > 6000 else "")


def _edit(path, content, target=None):
    dest = workspace(path)
    original = _snapshot(dest)
    old = _decode(original or b"")
    bom = (original or b"").startswith(b"\xef\xbb\xbf")
    if old.count("\r\n") and old.count("\n") == old.count("\r\n"):
        content = content.replace("\r\n", "\n").replace("\n", "\r\n")
        if target is not None:
            target = target.replace("\r\n", "\n").replace("\n", "\r\n")
    if target is not None:
        if not target or target not in old or old.find(target) != old.rfind(target):
            raise ValueError("Expected one matching block")
        content = old.replace(target, content, 1)
        if not old.endswith("\n") and content.endswith("\n"):
            content = content.removesuffix("\n").removesuffix("\r")
        if old.endswith("\n") and not content.endswith("\n"):
            content += "\r\n" if old.endswith("\r\n") else "\n"
    data = content.encode("utf-8-sig" if bom else "utf-8")
    if len(data) > 128 * 1024 or b"\0" in data:
        raise ValueError("Expected small text file")
    if original == data:
        return "No changes"
    diff = "\n".join(
        difflib.unified_diff(
            [repr(line) for line in old.splitlines(True)],
            [repr(line) for line in content.splitlines(True)],
            lineterm="",
        )
    )

    def perform():
        if _snapshot(workspace(dest)) != original:
            raise ValueError("File changed since preview")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
            temp = workspace(tmp.name)
            try:
                tmp.write(data)
                tmp.close()
                if _snapshot(workspace(dest)) != original:
                    raise ValueError("Stale preview")
                if original is not None:
                    temp.chmod(dest.stat().st_mode)
                os.replace(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
        return f"Wrote {dest.name}"

    verb = "Create" if original is None else "Overwrite"
    return Action(f"{verb} {dest}\n{diff}", perform)


@tool(risk=RISK_HIGH, prepared=True)
def write_file(path: str, content: str) -> str:
    """Create or replace a UTF-8 workspace file after preview."""
    return _edit(path, content)


@tool(risk=RISK_HIGH, prepared=True)
def patch_code(path: str, target: str, replacement: str) -> str:
    """Replace exactly one occurrence in an existing UTF-8 file."""
    return _edit(path, replacement, target)


@tool(risk=RISK_HIGH, prepared=True)
def delete_file(path: str) -> str:
    """Permanently delete a small workspace file after approval."""
    dest = workspace(path)
    original = _snapshot(dest)
    if original is None:
        raise FileNotFoundError

    def perform():
        if _snapshot(workspace(dest)) != original:
            raise ValueError("Stale preview")
        dest.unlink()
        return f"Deleted {dest.name}"

    return Action(f"Permanently delete {dest}", perform)
