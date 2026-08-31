"""Reproducibility metadata: what a benchmark result depends on."""

from __future__ import annotations

from pathlib import Path

from agent_skill_lab import environment
from agent_skill_lab.config import load_suite

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "error-handling"


def test_collect_captures_the_moving_parts(monkeypatch):
    monkeypatch.setattr(environment, "_agent_version", lambda: "2.1.220 (Claude Code)")
    env = environment.collect(
        model="claude-sonnet-4-5-20250929",
        repeats=5,
        skill_fingerprint="abcd",
        suite_fingerprint="wxyz",
    )
    for key in ("tool_version", "model", "agent_version", "python", "platform", "os"):
        assert env.get(key), f"missing {key}"
    assert env["repeats_per_condition"] == 5
    assert env["skill_fingerprint"] == "abcd"
    assert env["suite_fingerprint"] == "wxyz"


def test_agent_version_never_raises(monkeypatch):
    # Even if the agent binary is missing, metadata collection must not crash.
    monkeypatch.setattr(environment, "resolve_agent_binary", lambda name="claude": "definitely-not-a-binary")
    assert environment._agent_version() == "unknown"


def test_suite_fingerprint_changes_when_a_prompt_changes(tmp_path):
    import shutil

    a = tmp_path / "a"
    shutil.copytree(EXAMPLE, a, ignore=shutil.ignore_patterns(".agent-skill"))
    before = load_suite(a).fingerprint()

    task = a / "evals" / "task-001.yaml"
    task.write_text(task.read_text(encoding="utf-8") + "\n# reworded\n", encoding="utf-8")
    after = load_suite(a).fingerprint()

    # The exact failure we hit live: skill unchanged, eval changed. The suite
    # fingerprint must move even though the skill fingerprint would not.
    assert before != after


def test_suite_fingerprint_is_stable_when_nothing_changes():
    assert load_suite(EXAMPLE).fingerprint() == load_suite(EXAMPLE).fingerprint()
