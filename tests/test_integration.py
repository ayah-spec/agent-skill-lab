"""End-to-end pipeline test with a stubbed agent.

Replaces the `claude` invocation with a local Python script that edits the
workspace and prints the same JSON shape the real CLI emits. This exercises
workspace setup, agent invocation, assertion checking, scoring, storage and
report rendering without spending a single token.
"""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from agent_skill_lab import reporter, storage
from agent_skill_lab.cli import main
from agent_skill_lab.config import load_suite
from agent_skill_lab.runner import run_suite
from agent_skill_lab.scoring import summarise

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "error-handling"

FIXED_CALC = '''\
"""Small arithmetic helpers."""


class CalcError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def divide(a, b):
    try:
        return a / b
    except ZeroDivisionError as exc:
        raise CalcError("cannot divide by zero", code="divide_by_zero") from exc


def parse_int(raw):
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise CalcError("not an integer", code="bad_int") from exc
'''

# Solves the task but ignores the convention: no code= on the raise.
SLOPPY_CALC = '''\
"""Small arithmetic helpers."""


class CalcError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def divide(a, b):
    if b == 0:
        raise CalcError("bad divisor")
    return a / b


def parse_int(raw):
    try:
        return int(raw)
    except ValueError:
        raise CalcError("bad int")
'''


def _stub_script(tmp_path: Path) -> Path:
    """A fake agent: writes one of two solutions depending on --model."""
    script = tmp_path / "fake_agent.py"
    script.write_text(
        textwrap.dedent(
            f'''
            import json, pathlib, sys

            good = {FIXED_CALC!r}
            sloppy = {SLOPPY_CALC!r}

            skilled = (pathlib.Path.cwd() / ".claude" / "skills" / "error-handling").is_dir()
            target = pathlib.Path.cwd() / "src" / "calc.py"
            target.write_text(good if skilled else sloppy, encoding="utf-8")

            print(json.dumps({{
                "type": "result",
                "is_error": False,
                "num_turns": 3,
                "duration_ms": 4000 if skilled else 6000,
                "total_cost_usd": 0.01,
                "usage": {{
                    "input_tokens": 900 if skilled else 1200,
                    "output_tokens": 300 if skilled else 500,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                }},
                "result": "done",
            }}))
            '''
        ),
        encoding="utf-8",
    )
    return script


@pytest.fixture
def stubbed_agent(tmp_path, monkeypatch):
    script = _stub_script(tmp_path)

    def fake_build_command(prompt, agent):
        return [sys.executable, str(script)]

    monkeypatch.setattr("agent_skill_lab.runner.build_command", fake_build_command)
    return script


def test_full_pipeline_detects_the_skill_effect(stubbed_agent, tmp_path, capsys):
    suite = load_suite(EXAMPLE, repeats=5)
    results = run_suite(suite)

    assert len(results) == 10
    without = [r for r in results if not r.with_skill]
    with_skill = [r for r in results if r.with_skill]

    # The sloppy solution passes pytest but violates the convention assertion.
    assert all(not r.success for r in without)
    assert all(r.success for r in with_skill)
    assert all(0 < r.assertion_score < 1 for r in without)

    summary = summarise(results)
    assert summary.without["success"] == 0.0
    assert summary.with_skill["success"] == 1.0
    assert summary.deltas["success"].conclusive
    assert summary.deltas["success"].improved
    assert summary.deltas["tokens"].improved

    rendered = reporter.render_summary(summary, skill_name="error-handling", model="stub")
    assert "AGENT SKILL REPORT" in rendered
    assert "Skill improves task success" in rendered


def test_run_record_round_trips_through_storage(stubbed_agent, tmp_path):
    skill_copy = tmp_path / "error-handling"
    import shutil

    # Exclude .agent-skill so committed run history from real benchmarks does
    # not leak into this test's expectations.
    shutil.copytree(EXAMPLE, skill_copy, ignore=shutil.ignore_patterns(".agent-skill"))

    suite = load_suite(skill_copy, repeats=2)
    results = run_suite(suite)
    summary = summarise(results)

    path = storage.save_run(
        skill_copy,
        skill_name="error-handling",
        fingerprint=suite.skill.fingerprint(),
        model="stub",
        results=results,
        summary=summary,
    )
    assert path.is_file()

    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["summary"]["n_per_condition"] == 2
    assert len(record["runs"]) == 4

    history = storage.load_history(skill_copy)
    assert len(history) == 1

    # `agent-skill report` must be able to rebuild the dataclasses from disk.
    assert main(["report", str(skill_copy)]) == 0


def test_strict_flag_fails_when_effect_is_inconclusive(stubbed_agent, tmp_path, monkeypatch):
    skill_copy = tmp_path / "error-handling"
    import shutil

    # Exclude .agent-skill so committed run history from real benchmarks does
    # not leak into this test's expectations.
    shutil.copytree(EXAMPLE, skill_copy, ignore=shutil.ignore_patterns(".agent-skill"))

    # Make both conditions behave identically: no measurable effect.
    monkeypatch.setattr(
        "agent_skill_lab.runner._copy_skill", lambda skill, dest_root: None
    )
    assert main(["test", str(skill_copy), "-n", "3", "--strict", "--quiet"]) == 1
