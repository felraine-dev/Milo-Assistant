import os
import sys
from unittest.mock import Mock

import pytest

from milo import policy, process, safety
from milo.registry import load_tools
from milo.tools import file_ops, knowledge, terminal, web_search


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    monkeypatch.setattr(knowledge, "ROOT", tmp_path)
    token = safety.approver.set(None)
    yield
    safety.approver.reset(token)


@pytest.mark.parametrize("answer", [None, "", "no", EOFError(), KeyboardInterrupt()])
def test_all_high_risk_fail_closed(answer, tmp_path, monkeypatch):
    (tmp_path / "manage.py").write_text("original")
    (tmp_path / "requirements.txt").touch()
    monkeypatch.setattr(process.subprocess, "Popen", Mock(side_effect=AssertionError))
    monkeypatch.setattr(knowledge, "_index", Mock(side_effect=AssertionError))
    if answer is not None:
        monkeypatch.setattr(
            "builtins.input",
            Mock(side_effect=answer)
            if isinstance(answer, BaseException)
            else lambda _: answer,
        )
        safety.approver.set(safety.confirm)
    cases = {
        "write_file": ("new.txt", "abc"),
        "delete_file": ("manage.py",),
        "patch_code": ("manage.py", "original", "new"),
        "prepare_workspace": (),
        "launch_workspace": (),
        "run_linter": (),
        "run_pytest": (),
        "ingest_documents": (".",),
    }
    for fn in load_tools():
        if fn._milo_risk == "high":
            with pytest.raises(safety.Cancelled):
                fn(*cases.pop(fn.__name__))
    assert not cases
    assert (tmp_path / "manage.py").read_text() == "original"
    assert not (tmp_path / "new.txt").exists()


@pytest.mark.parametrize(
    "path",
    [
        "../other",
        ".git/config",
        ".env.local",
        "id_rsa",
        "key.pem",
        ".milo_brain/data",
        "file:stream",
        r"\\host\share\file",
    ],
)
def test_restricted(path):
    with pytest.raises(ValueError):
        policy.workspace(path)


def test_links_and_absolute(tmp_path):
    source = tmp_path / "test"
    source.write_text("a")
    os.link(source, tmp_path / "alias")
    with pytest.raises(ValueError):
        policy.workspace(source)
    with pytest.raises(ValueError):
        policy.workspace(tmp_path.parent / "outside")


def test_stale_preview(tmp_path):
    dest = tmp_path / "a.txt"

    def approve(preview):
        assert "proposed" in preview
        dest.write_text("concurrent")
        return True

    safety.approver.set(approve)
    with pytest.raises(ValueError):
        file_ops.write_file("a.txt", "proposed")
    assert dest.read_text() == "concurrent"


def test_approved_write(tmp_path):
    safety.approver.set(lambda _: True)
    file_ops.write_file("a.txt", "test")
    file_ops.patch_code("a.txt", "test", "edited")
    assert (tmp_path / "a.txt").read_text() == "edited"
    file_ops.delete_file("a.txt")
    assert not (tmp_path / "a.txt").exists()


def test_no_network_without_consent(monkeypatch):
    monkeypatch.setattr(web_search, "DDGS", Mock(side_effect=AssertionError))
    with pytest.raises(safety.Cancelled):
        web_search.web_search("query")
    with pytest.raises(safety.Cancelled):
        safety.share("sample", "secret")
    with pytest.raises(ValueError):
        knowledge.ingest_documents(".env")


def test_redaction(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "sentinel-key")
    previews = []
    safety.approver.set(lambda preview: previews.append(preview) or True)
    result = safety.share("sample", "sentinel-key\x1b[31m\npassword=hunter2")
    assert "sentinel-key" not in result and "hunter2" not in result
    assert "\x1b" not in previews[0]


def test_commands(tmp_path, monkeypatch):
    safety.approver.set(lambda _: True)
    with pytest.raises(ValueError):
        terminal.run_pytest("--version")
    with pytest.raises(ValueError):
        process.command("shell", [])
    monkeypatch.setenv("GEMINI_API_KEY", "sentinel-key")
    code, output = process._run(
        [
            sys.executable,
            "-I",
            "-c",
            "import os;print(os.getenv('GEMINI_API_KEY'));print('x'*70000);exit(3)",
        ],
        tmp_path,
        10,
    )
    assert code == 3 and output.startswith("None") and output.endswith("[truncated]")
    with pytest.raises(TimeoutError):
        process._run(
            [sys.executable, "-I", "-c", "import time;time.sleep(30)"], tmp_path, 0.3
        )


def test_launch_session_cleanup(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.setattr(process.subprocess, "CREATE_NEW_CONSOLE", 0)
    pid = process._run(
        [sys.executable, "-I", "-c", "import time;time.sleep(30)"],
        tmp_path,
        10,
        launch=True,
    )
    try:
        (proc,) = process._owned.values()
        assert str(proc.pid) in pid
    finally:
        process.stop_session()
    assert proc.poll() is not None and not process._owned


def test_ingestion_scope(tmp_path, monkeypatch):
    source = tmp_path / "notes.md"
    source.write_text("token=sentinel\nnotes")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "ignored.py").write_text("ignored")
    (tmp_path / ".env").write_text("secret")
    collection = Mock()
    monkeypatch.setattr(
        knowledge.index, "collection", lambda *args, **kwargs: collection
    )
    embed = Mock(return_value=[[1.0]])
    monkeypatch.setattr(knowledge, "_embed_texts", embed)
    previews = []
    safety.approver.set(lambda p: previews.append(p) or True)
    knowledge.ingest_documents(".")
    assert "notes.md" in previews[0] and "ignored" not in previews[0]
    embed.assert_called_once_with(["[redacted]\nnotes"])
    collection.upsert.assert_called_once()

    def mutate(_):
        source.write_text("different")
        return True

    source.write_text("new content")
    safety.approver.set(mutate)
    with pytest.raises(ValueError):
        knowledge.ingest_documents("notes.md")
    assert embed.call_count == 1


def test_extension_and_metadata():
    effects = []

    @safety.tool(risk="high")
    def action():
        effects.append(1)

    with pytest.raises(safety.Cancelled):
        action()
    safety.approver.set(lambda _: True)
    action()
    del action._milo_risk
    with pytest.raises(safety.Cancelled):
        safety.dispatch(action, {}, float("inf"))
    assert effects == [1]


def test_redirected_parent(tmp_path):
    outside = tmp_path / "destination"
    outside.mkdir()
    link = tmp_path / "link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    try:
        with pytest.raises(ValueError):
            policy.workspace("link/new.txt")
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


def test_fixed_git_templates(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(process, "_binary", lambda _: "git")
    run = Mock(return_value=(0, ""))
    monkeypatch.setattr(process, "_run", run)
    safety.approver.set(lambda _: True)
    process.git(".", ["diff", "--stat"])
    assert "--no-ext-diff" in run.call_args.args[0]
    with pytest.raises(ValueError):
        process.git(".", ["push"])
    assert run.call_count == 1


def test_search_uses_approved_provider(monkeypatch):
    from unittest.mock import MagicMock

    client = MagicMock()
    monkeypatch.setattr(web_search, "DDGS", client)
    safety.approver.set(lambda message: "DuckDuckGo" in message)
    web_search.web_search("test", 40)
    client.return_value.__enter__.return_value.text.assert_called_once_with(
        "test", max_results=10, backend="duckduckgo"
    )
