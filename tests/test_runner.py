import subprocess
from pathlib import Path

from agent_skill_lab.config import AgentConfig, Skill, Task, load_suite
from agent_skill_lab.runner import _copy_skill, build_command, prepare_workspace


def test_build_command_includes_headless_flags():
    cmd = build_command("do a thing", AgentConfig(model="claude-sonnet-4-5-20250929"))
    assert Path(cmd[0]).stem == "claude"
    assert "-p" in cmd and "do a thing" in cmd
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-4-5-20250929"
    assert "--dangerously-skip-permissions" in cmd
    assert "--bare" not in cmd  # default isolation


def test_bare_isolation_adds_flag_and_needs_api_key(monkeypatch):
    from agent_skill_lab.runner import check_agent_ready

    agent = AgentConfig(model="claude-sonnet-4-5-20250929", isolation="bare")
    assert "--bare" in build_command("x", agent)

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert "ANTHROPIC_API_KEY" in check_agent_ready(agent)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert check_agent_ready(agent) is None
    assert check_agent_ready(AgentConfig()) is None  # default never blocked


def test_prepare_workspace_copies_fixture_and_inits_git(tmp_path):
    fixture = tmp_path / "fixture"
    (fixture / "src").mkdir(parents=True)
    (fixture / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")

    task = Task(id="t", name="t", prompt="p", path=tmp_path / "t.yaml", fixture=fixture, assertions=[])
    workdir = tmp_path / "work"
    prepare_workspace(task, workdir)

    assert (workdir / "src" / "a.py").is_file()
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=workdir, capture_output=True, text=True
    )
    assert status.returncode == 0
    assert status.stdout.strip() == ""  # fixture is committed, so the tree is clean


def test_copy_skill_excludes_evals(tmp_path):
    skill_dir = tmp_path / "my-skill"
    (skill_dir / "evals").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: my-skill\n---\nbody", encoding="utf-8")
    (skill_dir / "evals" / "task-001.yaml").write_text("id: t", encoding="utf-8")
    (skill_dir / "reference.md").write_text("ref", encoding="utf-8")

    skill = Skill(dir=skill_dir, frontmatter={"name": "my-skill"}, body="body", raw="")
    workdir = tmp_path / "work"
    workdir.mkdir()
    _copy_skill(skill, workdir)

    installed = workdir / ".claude" / "skills" / "my-skill"
    assert (installed / "SKILL.md").is_file()
    assert (installed / "reference.md").is_file()
    # Leaking the eval suite would let the agent read its own grading criteria.
    assert not (installed / "evals").exists()


import pytest


@pytest.mark.parametrize("name", ["error-handling", "sql-parameterization", "type-hints"])
def test_example_suites_load_and_are_pinned(name):
    root = Path(__file__).resolve().parents[1]
    suite = load_suite(root / "examples" / name)
    assert suite.skill.name == name
    assert suite.tasks
    assert suite.agent.model_is_pinned
    # Every example mixes a command assertion with a content/state one.
    kinds = {a.type for a in suite.tasks[0].assertions}
    assert "command" in kinds and (kinds - {"command"})


def test_estimate_uses_recorded_cost(tmp_path):
    import shutil

    from agent_skill_lab.runner import estimate

    root = Path(__file__).resolve().parents[1]
    skill = tmp_path / "error-handling"
    shutil.copytree(root / "examples" / "error-handling", skill)

    est = estimate(load_suite(skill, repeats=5))
    assert est["total_runs"] == 10
    assert est["have_history"]  # the committed history line carries cost_per_run
    assert 0 < est["cost_low"] < est["cost_high"]
