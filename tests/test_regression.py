"""The regression check must alarm on real drops and stay silent on noise."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_skill_lab import regression, storage


def write_run(skill_dir: Path, stamp: str, fingerprint: str, with_successes: list[bool]) -> Path:
    """Write a minimal run file with the given with-skill outcomes."""
    runs = []
    for i, ok in enumerate(with_successes, 1):
        runs.append({"task_id": "t", "with_skill": True, "repeat": i, "success": ok})
        runs.append({"task_id": "t", "with_skill": False, "repeat": i, "success": False})
    target = storage.runs_dir(skill_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{stamp}-{fingerprint}.json"
    path.write_text(json.dumps({"timestamp": stamp, "fingerprint": fingerprint, "runs": runs}), encoding="utf-8")
    return path


def test_conclusive_drop_is_a_regression(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "aaaa", [True] * 8)   # baseline: 8/8
    write_run(tmp_path, "20260102T000000Z", "bbbb", [False] * 8)  # current: 0/8
    result = regression.compare(tmp_path)
    assert result.status == "REGRESSION"
    assert result.is_regression
    assert result.p_value < 0.05
    assert result.delta < 0


def test_small_noise_drop_is_not_a_regression(tmp_path):
    # 5/5 -> 4/5 is the kind of wobble noise produces; must not alarm.
    write_run(tmp_path, "20260101T000000Z", "aaaa", [True] * 5)
    write_run(tmp_path, "20260102T000000Z", "bbbb", [True, True, True, True, False])
    result = regression.compare(tmp_path)
    assert result.status != "REGRESSION"
    assert not result.is_regression


def test_conclusive_gain_is_flagged_as_improvement(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "aaaa", [False] * 8)
    write_run(tmp_path, "20260102T000000Z", "bbbb", [True] * 8)
    result = regression.compare(tmp_path)
    assert result.status == "IMPROVEMENT"
    assert not result.is_regression


def test_identical_success_is_pass(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "aaaa", [True, False, True, False])
    write_run(tmp_path, "20260102T000000Z", "bbbb", [True, False, True, False])
    result = regression.compare(tmp_path)
    assert result.status == "PASS"


def test_baseline_prefers_a_different_fingerprint(tmp_path):
    older = write_run(tmp_path, "20260101T000000Z", "old0", [True] * 5)
    write_run(tmp_path, "20260102T000000Z", "new0", [True] * 5)   # same content as current
    write_run(tmp_path, "20260103T000000Z", "new0", [False] * 5)  # current
    result = regression.compare(tmp_path)
    # Baseline should skip the same-fingerprint run and pick the older, changed one.
    assert result.baseline_fingerprint == "old0"
    assert result.baseline_file == older.name
    assert result.skill_changed


def test_same_content_comparison_is_noted(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "same", [True] * 5)
    write_run(tmp_path, "20260102T000000Z", "same", [True] * 5)
    result = regression.compare(tmp_path)
    assert not result.skill_changed
    assert "noise" in result.note


def test_single_run_cannot_compare(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "aaaa", [True] * 5)
    with pytest.raises(regression.RegressionError):
        regression.compare(tmp_path)


def test_no_runs_errors(tmp_path):
    with pytest.raises(regression.RegressionError):
        regression.compare(tmp_path)


def test_render_contains_status_banner(tmp_path):
    write_run(tmp_path, "20260101T000000Z", "aaaa", [True] * 8)
    write_run(tmp_path, "20260102T000000Z", "bbbb", [False] * 8)
    text = regression.render(regression.compare(tmp_path))
    assert "REGRESSION CHECK" in text
    assert "REGRESSION" in text
    assert "->" in text
