import subprocess

from agent_skill_lab import assertions as asserts
from agent_skill_lab.config import Assertion


def make(kind: str, **spec) -> Assertion:
    spec["type"] = kind
    return Assertion(type=kind, spec=spec)


def test_command_exit_code(tmp_path):
    ok = asserts.check(make("command", run="python -c \"pass\"", expect_exit=0), tmp_path)
    assert ok.passed

    bad = asserts.check(make("command", run="python -c \"raise SystemExit(3)\"", expect_exit=0), tmp_path)
    assert not bad.passed
    assert "exit 3" in bad.detail


def test_file_exists_and_contains(tmp_path):
    (tmp_path / "a.txt").write_text("hello world", encoding="utf-8")

    assert asserts.check(make("file_exists", path="a.txt"), tmp_path).passed
    assert not asserts.check(make("file_exists", path="missing.txt"), tmp_path).passed
    assert asserts.check(make("file_contains", path="a.txt", pattern="hel+o"), tmp_path).passed
    assert not asserts.check(make("file_contains", path="a.txt", pattern="goodbye"), tmp_path).passed


def test_file_changed_needs_git(tmp_path):
    result = asserts.check(make("file_unchanged", path="a.txt"), tmp_path)
    assert not result.passed
    assert "git repo" in result.detail


def test_file_changed_with_git(tmp_path):
    (tmp_path / "a.txt").write_text("one", encoding="utf-8")
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@t.local"],
        ["config", "user.name", "t"],
        ["add", "-A"],
        ["commit", "-q", "-m", "init"],
    ):
        subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=False)

    assert asserts.check(make("file_unchanged", path="a.txt"), tmp_path).passed

    (tmp_path / "a.txt").write_text("two", encoding="utf-8")
    assert asserts.check(make("file_changed", path="a.txt"), tmp_path).passed
    assert not asserts.check(make("file_unchanged", path="a.txt"), tmp_path).passed


def test_unknown_type_fails(tmp_path):
    result = asserts.check(make("teleport", path="a"), tmp_path)
    assert not result.passed


def test_path_traversal_is_refused(tmp_path):
    # A file outside the workspace, standing in for any host file.
    outside = tmp_path.parent / "host_secret.txt"
    outside.write_text("SENSITIVE", encoding="utf-8")
    try:
        ws = tmp_path / "ws"
        ws.mkdir()

        via_dotdot = asserts.check(
            make("file_contains", path="../host_secret.txt", pattern="SENSITIVE"), ws
        )
        assert not via_dotdot.passed
        assert "escapes the workspace" in via_dotdot.detail

        via_absolute = asserts.check(make("file_exists", path=str(outside)), ws)
        assert not via_absolute.passed
        assert "escapes the workspace" in via_absolute.detail
    finally:
        outside.unlink(missing_ok=True)


def test_negative_file_contains_is_a_guard(tmp_path):
    (tmp_path / "db.py").write_text("x = 1", encoding="utf-8")
    # "the injectable pattern must be ABSENT" — holds now, must keep holding.
    r = asserts.check(make("file_contains", path="db.py", pattern="f['\"].*SELECT", expect=False), tmp_path)
    assert r.passed
    assert r.is_guard  # so a dry run does not flag it TRIVIAL

    positive = asserts.check(make("file_contains", path="db.py", pattern="x", expect=True), tmp_path)
    assert not positive.is_guard


def test_confined_path_still_works(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "ok.txt").write_text("hello", encoding="utf-8")
    # A legitimate nested path must still resolve.
    assert asserts.check(make("file_contains", path="sub/ok.txt", pattern="hello"), tmp_path).passed


def test_score_and_success():
    results = [
        asserts.AssertionResult("a", True, 1.0, True),
        asserts.AssertionResult("b", False, 1.0, True),
        asserts.AssertionResult("c", True, 2.0, False),
    ]
    assert asserts.score(results) == 0.75
    assert not asserts.succeeded(results)
    assert asserts.succeeded([asserts.AssertionResult("a", True, 1.0, True)])
