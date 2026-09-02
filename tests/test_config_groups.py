"""Held-out task groups."""
from pathlib import Path

import pytest

from agent_crucible.config import ConfigError, load_suite


def _skill(tmp_path: Path, evals_yaml: str) -> Path:
    d = tmp_path / "my-skill"
    (d / "evals").mkdir(parents=True)
    (d / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: A real thing this does.\n---\nBody.\n", encoding="utf-8"
    )
    (d / "evals" / "evals.yaml").write_text(evals_yaml, encoding="utf-8")
    for tid in ("task-001", "task-002", "task-003"):
        (d / "evals" / f"{tid}.yaml").write_text(
            f"id: {tid}\nprompt: do a real thing\nassertions:\n"
            "  - type: command\n    run: \"true\"\n", encoding="utf-8"
        )
    return d


GROUPS_YAML = """version: 1
groups:
  development: [task-001, task-002]
  holdout: [task-003]
"""


def test_group_filters_to_its_tasks(tmp_path):
    d = _skill(tmp_path, GROUPS_YAML)
    dev = load_suite(d, group="development")
    assert {t.id for t in dev.tasks} == {"task-001", "task-002"}
    hold = load_suite(d, group="holdout")
    assert {t.id for t in hold.tasks} == {"task-003"}


def test_no_group_runs_all(tmp_path):
    d = _skill(tmp_path, GROUPS_YAML)
    assert len(load_suite(d).tasks) == 3


def test_unknown_group_errors(tmp_path):
    d = _skill(tmp_path, GROUPS_YAML)
    with pytest.raises(ConfigError, match="unknown group"):
        load_suite(d, group="nope")


def test_groups_optional(tmp_path):
    d = _skill(tmp_path, "version: 1\n")
    assert load_suite(d).groups == {}
    assert len(load_suite(d).tasks) == 3
