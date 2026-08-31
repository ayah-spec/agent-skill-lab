"""Trigger evaluation: detection parsing and precision/recall accounting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_skill_lab import trigger
from agent_skill_lab.config import ConfigError
from agent_skill_lab.runner import detect_skill_invocation

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "stream_skill_invoked.jsonl"


def _assistant_skill_event(skill_name: str) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": skill_name}}]},
        }
    )


def test_detects_real_skill_invocation_from_captured_stream():
    # Parses an actual stream-json line captured from the live claude CLI.
    stream = FIXTURE.read_text(encoding="utf-8")
    assert detect_skill_invocation(stream, "canary-skill")
    assert not detect_skill_invocation(stream, "some-other-skill")


def test_detects_synthetic_invocation():
    assert detect_skill_invocation(_assistant_skill_event("my-skill"), "my-skill")


def test_no_invocation_when_skill_not_used():
    stream = "\n".join([
        json.dumps({"type": "system", "subtype": "init"}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}),
        json.dumps({"type": "result", "result": "hi"}),
    ])
    assert not detect_skill_invocation(stream, "my-skill")


def test_other_tool_is_not_a_skill_invocation():
    ev = json.dumps({
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]},
    })
    assert not detect_skill_invocation(ev, "my-skill")


def test_garbage_lines_are_ignored():
    assert not detect_skill_invocation("not json\n{broken\n", "my-skill")


def test_report_precision_recall_accounting():
    report = trigger.TriggerReport(outcomes=[
        trigger.TriggerOutcome("a", "p", True, True),    # TP
        trigger.TriggerOutcome("b", "p", True, False),   # FN
        trigger.TriggerOutcome("c", "p", False, True),   # FP
        trigger.TriggerOutcome("d", "p", False, False),  # TN
    ])
    assert report.tp == 1 and report.fn == 1 and report.fp == 1 and report.tn == 1
    assert report.precision == 0.5   # 1 / (1+1)
    assert report.recall == 0.5      # 1 / (1+1)
    assert report.accuracy == 0.5


def test_render_flags_misses():
    report = trigger.TriggerReport(outcomes=[
        trigger.TriggerOutcome("a", "p", True, False),   # FN
    ])
    text = trigger.render("my-skill", report)
    assert "TRIGGER EVALUATION" in text
    assert "not being reached for" in text


def test_load_cases(tmp_path):
    (tmp_path / "triggers.yaml").write_text(
        "cases:\n"
        "  - id: t1\n    prompt: greet Sam\n    should_trigger: true\n"
        "  - prompt: add 2+2\n    should_trigger: false\n",
        encoding="utf-8",
    )
    cases = trigger.load_cases(tmp_path)
    assert len(cases) == 2
    assert cases[0].id == "t1" and cases[0].should_trigger
    assert cases[1].id == "trigger-002" and not cases[1].should_trigger


def test_load_cases_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        trigger.load_cases(tmp_path)


def test_load_cases_bad_entry(tmp_path):
    (tmp_path / "triggers.yaml").write_text("cases:\n  - prompt: hi\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        trigger.load_cases(tmp_path)
