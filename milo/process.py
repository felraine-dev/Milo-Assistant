"""Fixed commands for the local CLI session."""

import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from time import monotonic

from milo.policy import ROOT, workspace
from milo.safety import Action, Cancelled, Failure, approve, check_cancelled, deadline

_owned = {}
_GIT = {
    ("status", "-s"),
    ("status", "--porcelain=v1", "-z"),
    ("branch", "--show-current"),
    ("log", "-n", "5", "--oneline"),
}
_GIT.update(
    ("diff", *stage, flag)
    for stage in [(), ("--cached",)]
    for flag in ("--stat", "--numstat", "-U1")
)


def _binary(name):
    found = shutil.which(name, path=os.environ.get("PATH", ""))
    if not found:
        raise FileNotFoundError(name)
    exe = Path(found).resolve()
    if os.name == "nt" and exe.suffix.lower() != ".exe":
        raise ValueError("Expected a native executable")
    if exe.is_relative_to(ROOT) and exe.parent != Path(sys.executable).parent:
        raise ValueError("Untrusted workspace executable")
    return str(exe)


def _argv(kind, args, cwd):
    python = sys.executable
    if kind in ("pytest", "ruff") and len(args) == 1:
        if str(args[0]).startswith("-"):
            raise ValueError("Expected path")
        path = workspace(args[0])
        if not path.exists():
            raise FileNotFoundError
        if kind == "pytest":
            return [python, "-m", "pytest", "-v", "--", str(path)]
        return [_binary("ruff"), "check", "--no-fix", "--", str(path)]
    if kind == "git" and tuple(args) in _GIT:
        return [
            _binary("git"),
            "--no-pager",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=" + os.devnull,
            *args,
            *(["--no-ext-diff", "--no-textconv"] if args[0] == "diff" else []),
        ]
    if kind == "venv" and not args:
        if workspace(cwd / "venv").exists():
            raise ValueError("Refusing to reuse an existing directory")
        return [python, "-I", "-m", "venv", "venv"]
    if kind == "django" and not args:
        workspace(cwd / "manage.py")
        for folder in ("venv", ".venv"):
            candidate = workspace(
                cwd
                / folder
                / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            )
            if candidate.is_file():
                python = str(candidate)
                break
        return [python, "manage.py", "runserver"]
    if kind == "npm" and args in (["run", "dev"], ["start"]):
        if os.name == "nt":
            node = _binary("node.exe")
            cli = Path(node).parent / "node_modules/npm/bin/npm-cli.js"
            if not cli.is_file():
                raise FileNotFoundError("npm-cli.js")
            return [node, str(cli), *args]
        return [_binary("npm"), *args]
    raise ValueError("Command not permitted")


def _stop(proc):
    if os.name == "nt":
        if proc.poll() is None:
            subprocess.run(
                [
                    os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe"),
                    "/PID",
                    str(proc.pid),
                    "/T",
                    "/F",
                ],
                timeout=10,
                check=False,
                capture_output=True,
            )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def stop_session():
    for proc in list(_owned.values()):
        _stop(proc)
        _owned.pop(proc.pid)


def _run(argv, cwd, timeout, launch=False):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "LANG",
            "PATHEXT",
            "APPDATA",
            "LOCALAPPDATA",
            "COMSPEC",
        }
    }
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    limit = min(timeout, deadline.get() - monotonic())
    if limit <= 0:
        raise TimeoutError
    proc = subprocess.Popen(
        argv,
        cwd=workspace(cwd),
        env=env,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if launch else subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=os.name != "nt",
        creationflags=subprocess.CREATE_NEW_CONSOLE
        if launch and os.name == "nt"
        else 0,
    )
    if launch:
        _owned[proc.pid] = proc
        return f"Started PID {proc.pid}. Health unverified."
    output = bytearray()

    def drain():
        with proc.stdout:
            while block := proc.stdout.read(8192):
                output.extend(block[: 65537 - len(output)])

    reader = threading.Thread(target=drain, daemon=True)
    try:
        reader.start()
        end = monotonic() + limit
        while True:
            check_cancelled()
            try:
                code = proc.wait(timeout=min(0.2, max(0, end - monotonic())))
                break
            except subprocess.TimeoutExpired:
                if monotonic() >= end:
                    raise
        reader.join(timeout=1)
        if reader.is_alive():
            _stop(proc)
            raise TimeoutError("Child retained output pipe")
    except subprocess.TimeoutExpired as exc:
        _stop(proc)
        raise TimeoutError("Command timed out") from exc
    except (KeyboardInterrupt, Cancelled):
        _stop(proc)
        raise
    text = output[:65536].decode("utf-8", errors="replace")
    if len(output) > 65536:
        text += "\n[truncated]"
    return code, text


def git(cwd, args):
    cwd = workspace(cwd)
    meta = cwd / ".git"
    if not meta.is_dir() or meta.is_symlink() or os.path.isjunction(meta):
        raise ValueError("Expected a repository root")
    argv = _argv("git", args, cwd)
    approve(
        f"Inspect trusted repository {cwd} with {argv!r}? Local Git configuration can run helpers.",
        routine=True,
    )
    return _run(argv, cwd, 30)


def command(kind, args, cwd=".", detail=""):
    cwd = workspace(cwd)
    argv = _argv(kind, args, cwd)
    launch = kind in ("npm", "django")
    scripts = {"npm": "package.json", "django": "manage.py"}
    manifest = workspace(cwd / scripts[kind]) if launch else None
    snapshot = manifest.read_bytes() if manifest else None

    def perform():
        if (
            _argv(kind, args, cwd) != argv
            or manifest
            and workspace(manifest).read_bytes() != snapshot
        ):
            raise ValueError("Command changed")
        result = _run(argv, cwd, 60 if kind == "ruff" else 120, launch)
        if launch:
            return result
        code, text = result
        report = f"Exit Code: {code}\n{text}"
        return Failure(report) if code else report

    return Action(
        f"{detail}\nDirectory: {cwd}\nRun {argv!r}\n"
        "Only approve trusted projects. Project code may run with your privileges.",
        perform,
    )
