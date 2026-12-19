"""Workspace policy shared by tools and command preparation."""

import os
import stat
from pathlib import Path

ROOT = Path(os.getenv("MILO_WORKSPACE", ".")).resolve(strict=True)
if not ROOT.is_dir() or ROOT.drive.startswith("\\\\"):
    raise ValueError("Select a local workspace directory")
PRIVATE = {
    ".git",
    ".milo_brain",
    ".milo_memory",
    ".ssh",
    ".aws",
    ".gnupg",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    ".git-credentials",
}
GENERATED = {
    "venv",
    ".venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".pytest_cache",
    ".ruff_cache",
}


def workspace(path=".", *, root=None):
    """Reject links even when they resolve inside the workspace."""
    base = root or ROOT
    raw = os.fspath(path)
    if (
        not raw
        or raw.startswith(("\\\\", "//"))
        or ".." in Path(raw).parts
        or (os.name == "nt" and os.path.isreserved(raw))
        or ":" in raw[len(Path(raw).drive) :]
        or any(ord(c) < 32 for c in raw)
    ):
        raise ValueError("Invalid path")
    target = base / raw
    relative = target.relative_to(base)
    current = base
    for part in relative.parts:
        lower = part.casefold()
        if (
            lower in PRIVATE
            or lower.startswith((".env", "credentials.", "secrets."))
            or lower.endswith((".pem", ".key", ".pfx", ".p12"))
            or part.endswith((" ", "."))
            or "~" in part
            and os.name == "nt"
        ):
            raise ValueError("Protected path")
        current /= part
        try:
            meta = current.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(meta.st_mode)
            or getattr(meta, "st_file_attributes", 0) & 1024
            or not (stat.S_ISDIR(meta.st_mode) or stat.S_ISREG(meta.st_mode))
            or stat.S_ISREG(meta.st_mode)
            and meta.st_nlink > 1
        ):
            raise ValueError("Linked or special path")
    if not current.resolve().is_relative_to(base):
        raise ValueError("Outside workspace")
    return current
