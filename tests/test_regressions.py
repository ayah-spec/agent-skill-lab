"""Guards against bugs that were found by exercising the tool, not by design."""

from __future__ import annotations

from pathlib import Path

from agent_skill_lab.config import looks_like_placeholder
from agent_skill_lab.reporter import render_summary
from agent_skill_lab.runner import RunResult, _force_remove
from agent_skill_lab.scoring import summarise
from agent_skill_lab.validator import linked_paths, mentioned_paths, validate_skill


def write_skill(tmp_path: Path, body: str) -> Path:
    skill = tmp_path / "my-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    return skill


def test_legitimate_todo_in_a_prompt_is_not_a_placeholder():
    # Eval prompts routinely say things like this; flagging them blocked real suites.
    assert not looks_like_placeholder("Implement the TODO comments left in src/parser.py")
    assert not looks_like_placeholder("Fill in the placeholder values in config.yaml")
    assert looks_like_placeholder("REPLACE-ME: a real task this skill helps with.")


def test_backtick_path_to_user_code_is_a_warning_not_an_error(tmp_path):
    skill = write_skill(
        tmp_path,
        "---\nname: my-skill\ndescription: A real description.\n---\n\n"
        "Always run `pytest` against `src/app.py` before finishing.\n",
    )
    report = validate_skill(skill)
    # `src/app.py` lives in the user's project, not in the skill bundle.
    assert report.passed
    assert any("src/app.py" in c.message for c in report.warnings)


def test_markdown_link_to_a_missing_bundled_file_is_still_an_error(tmp_path):
    skill = write_skill(
        tmp_path,
        "---\nname: my-skill\ndescription: A real description.\n---\n\nSee [the guide](refs/guide.md).\n",
    )
    report = validate_skill(skill)
    assert not report.passed


def test_link_and_mention_of_the_same_path_is_not_double_counted():
    body = "See [guide](refs/guide.md) or open `refs/guide.md`."
    assert linked_paths(body) == ["refs/guide.md"]
    assert mentioned_paths(body) == []


def _run(with_skill: bool, repeat: int, cost: float, tokens: int = 1000) -> RunResult:
    return RunResult(
        task_id="t",
        with_skill=with_skill,
        repeat=repeat,
        success=True,
        assertion_score=1.0,
        tokens=tokens,
        input_tokens=500,
        output_tokens=500,
        cost_usd=cost,
        duration_ms=1000,
        num_turns=1,
    )


def test_zero_baseline_does_not_produce_an_invented_percentage():
    # Subscription runs report cost 0.0; dividing by it used to yield nonsense.
    results = [_run(False, i, 0.0) for i in range(1, 6)]
    results += [_run(True, i, 0.0) for i in range(1, 6)]
    rendered = render_summary(summarise(results), skill_name="s", model="m")
    assert "inf" not in rendered.lower()
    assert "nan" not in rendered.lower()


def test_single_run_per_condition_reports_unknown_ci_not_infinity():
    results = [_run(False, 1, 0.01), _run(True, 1, 0.01)]
    rendered = render_summary(summarise(results), skill_name="s", model="m")
    assert "too few runs" in rendered
    assert "inf" not in rendered.lower()
    assert "LOW" in rendered


def test_agent_binary_resolves_a_cmd_shim(tmp_path, monkeypatch):
    """npm installs `claude.cmd` on Windows; a bare name never finds it."""
    import os
    import sys

    from agent_skill_lab.runner import resolve_agent_binary

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    suffix = ".cmd" if sys.platform == "win32" else ""
    shim = bin_dir / f"claude{suffix}"
    shim.write_text("@echo off\n", encoding="utf-8")
    if not suffix:
        shim.chmod(0o755)

    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    resolved = resolve_agent_binary()

    assert Path(resolved).parent == bin_dir
    assert Path(resolved).is_file()


def test_agent_binary_falls_back_to_bare_name_when_absent(monkeypatch):
    monkeypatch.setenv("PATH", "")
    from agent_skill_lab.runner import resolve_agent_binary

    assert resolve_agent_binary("definitely-not-installed") == "definitely-not-installed"


def test_force_remove_is_idempotent_and_handles_readonly(tmp_path):
    import os
    import stat as stat_mod

    target = tmp_path / "ws"
    target.mkdir()
    locked = target / "locked.txt"
    locked.write_text("x", encoding="utf-8")
    os.chmod(locked, stat_mod.S_IREAD)

    _force_remove(target)
    assert not target.exists()
    _force_remove(target)  # second call must not raise
