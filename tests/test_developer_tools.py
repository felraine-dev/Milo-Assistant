from unittest.mock import MagicMock, Mock

import pytest

from milo import policy, safety
from milo.tools import file_ops as files
from milo.tools import git_repo as git
from milo.tools import system, web_search, workspace


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    token = safety.approver.set(lambda _: True)
    yield
    safety.approver.reset(token)


def test_disk_usage_on_workspace_volume():
    assert "Total:" in system.get_disk_usage()


def test_porcelain(monkeypatch):
    payload = " M tests/a file.py\0R  new name\0old name\0C  copy\0source\0"
    monkeypatch.setattr(git, "git", lambda *_: (0, payload))
    ok, raw = git._run_git(".", ["status", "--porcelain=v1", "-z"])
    assert ok
    assert git._parse_porcelain(raw) == [
        (" M", "tests/a file.py"),
        ("R ", "old name -> new name"),
        ("C ", "source -> copy"),
    ]


def test_git_states(monkeypatch):
    monkeypatch.setattr(
        git,
        "git",
        Mock(
            side_effect=[
                (0, ""),
                (0, "abc fix"),
                (0, "main"),
                (1, "does not have any commits"),
                (0, "binary"),
                (0, "-\t-\tx"),
                (0, "binary patch"),
            ]
        ),
    )
    assert "detached HEAD" in git.get_git_history()
    assert "No commits" in git.get_git_history()
    assert "+0 / -0" in git.summarize_git_diff()


def test_bom_and_newlines(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"\xef\xbb\xbfa\r\nb\r\n")
    assert files.read_file("a.txt", 2) == "b\r\n"
    files.patch_code("a.txt", "a\nb", "c\nd")
    assert path.read_bytes() == b"\xef\xbb\xbfc\r\nd\r\n"
    path.write_bytes(b"x\0y")
    with pytest.raises(ValueError):
        files.read_file("a.txt")
    with pytest.raises(ValueError):
        files.write_file("a.txt", "overwrite")


def test_patch_bounds(tmp_path):
    (tmp_path / "x").write_bytes(b"a" * 8000)
    for target in ["", "aa", "b"]:
        with pytest.raises(ValueError):
            files.patch_code("x", target, "q")
    assert files.read_file("x").endswith("[truncated]")
    with pytest.raises(ValueError):
        files.read_file(".env")


def test_invalid_and_mixed_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "package.json"
    for data in [b"[]", b"\xff", b"{"]:
        manifest.write_bytes(data)
        assert workspace._package_scripts(tmp_path)[1]
    manifest.write_text('{"scripts":{"dev":"example"}}')
    (tmp_path / "manage.py").touch()
    assert "Both" in workspace.inspect_workspace()


def test_platform_failures(monkeypatch):
    monkeypatch.setattr(system.psutil, "cpu_percent", lambda **kw: 1)
    monkeypatch.setattr(
        system.psutil,
        "sensors_battery",
        Mock(side_effect=NotImplementedError),
        raising=False,
    )
    assert "Battery: N/A" in system.get_system_health()

    def iterator(*_):
        yield None
        raise system.psutil.Error()

    monkeypatch.setattr(system.psutil, "process_iter", iterator)
    assert isinstance(system.get_dev_processes(), safety.Failure)


def test_provider_failure_vs_empty(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(web_search, "DDGS", client)
    client.return_value.__enter__.return_value.text.side_effect = [
        [],
        web_search.DDGSException("blocked"),
    ]
    assert "No matching" in web_search.web_search("query")
    assert isinstance(web_search.web_search("query"), safety.Failure)
