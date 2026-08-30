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


def test_example_suite_loads():
    root = Path(__file__).resolve().parents[1]
    suite = load_suite(root / "examples" / "error-handling")
    assert suite.skill.name == "error-handling"
    assert len(suite.tasks) == 1
    assert suite.agent.model_is_pinned
    assert {a.type for a in suite.tasks[0].assertions} == {
        "command",
        "file_contains",
        "file_unchanged",
    }
