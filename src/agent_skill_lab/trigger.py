"""Trigger evaluation: does the skill fire when it should, and stay quiet when not?

A skill can be excellent when used and still be worthless because the agent never
reaches for it — or noisy because it fires on unrelated prompts. This measures
that directly: run a set of labelled prompts with the skill installed and check,
deterministically, whether the Skill tool was invoked.
"""

from __future__ import annotations

import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from .config import ConfigError, Skill
from .runner import AgentConfig, _copy_skill, _force_remove, invoke_for_trigger


@dataclass
class TriggerCase:
    id: str
    prompt: str
    should_trigger: bool


@dataclass
class TriggerOutcome:
    id: str
    prompt: str
    should_trigger: bool
    did_trigger: bool

    @property
    def correct(self) -> bool:
        return self.should_trigger == self.did_trigger

    @property
    def kind(self) -> str:
        if self.should_trigger and self.did_trigger:
            return "TP"
        if self.should_trigger and not self.did_trigger:
            return "FN"  # missed: skill should have fired but didn't
        if not self.should_trigger and self.did_trigger:
            return "FP"  # over-eager: fired when it shouldn't
        return "TN"


@dataclass
class TriggerReport:
    outcomes: list[TriggerOutcome] = field(default_factory=list)

    def _count(self, kind: str) -> int:
        return sum(1 for o in self.outcomes if o.kind == kind)

    @property
    def tp(self) -> int:
        return self._count("TP")

    @property
    def fp(self) -> int:
        return self._count("FP")

    @property
    def fn(self) -> int:
        return self._count("FN")

    @property
    def tn(self) -> int:
        return self._count("TN")

    @property
    def precision(self) -> float | None:
        denom = self.tp + self.fp
        return self.tp / denom if denom else None

    @property
    def recall(self) -> float | None:
        denom = self.tp + self.fn
        return self.tp / denom if denom else None

    @property
    def accuracy(self) -> float:
        return sum(1 for o in self.outcomes if o.correct) / len(self.outcomes) if self.outcomes else 0.0

    def to_dict(self) -> dict:
        return {
            "outcomes": [asdict(o) for o in self.outcomes],
            "tp": self.tp, "fp": self.fp, "fn": self.fn, "tn": self.tn,
            "precision": self.precision, "recall": self.recall, "accuracy": self.accuracy,
        }


def load_cases(evals_dir: Path) -> list[TriggerCase]:
    path = evals_dir / "triggers.yaml"
    if not path.is_file():
        raise ConfigError(
            f"no triggers.yaml in {evals_dir}. Add trigger cases to use `agent-skill trigger`."
        )
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"triggers.yaml: invalid YAML: {exc}") from exc

    raw = data.get("cases") if isinstance(data, dict) else data
    if not raw:
        raise ConfigError("triggers.yaml has no 'cases'.")

    cases = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict) or "prompt" not in item or "should_trigger" not in item:
            raise ConfigError(f"triggers.yaml case #{i} needs 'prompt' and 'should_trigger'.")
        cases.append(
            TriggerCase(
                id=str(item.get("id") or f"trigger-{i:03d}"),
                prompt=str(item["prompt"]).strip(),
                should_trigger=bool(item["should_trigger"]),
            )
        )
    return cases


def run(
    skill: Skill,
    cases: list[TriggerCase],
    agent: AgentConfig,
    *,
    seed_fixture: Path | None = None,
    parallel: int = 2,
    on_event: Callable[[str], None] = lambda _m: None,
) -> TriggerReport:
    workroot = Path(tempfile.mkdtemp(prefix="agent-skill-trigger-"))
    # One workspace with the skill installed; every case is read-only w.r.t. it.
    workdir = workroot / "ws"
    workdir.mkdir(parents=True)
    # Seed the task fixture so prompts that reference real files (e.g. "add
    # error handling to src/calc.py") resolve. Without it the agent cannot act
    # on the file and never reaches for the skill — a false negative caused by
    # the harness, not the skill.
    if seed_fixture and seed_fixture.is_dir():
        shutil.copytree(seed_fixture, workdir, dirs_exist_ok=True)
    _copy_skill(skill, workdir)

    def work(case: TriggerCase) -> TriggerOutcome:
        did = invoke_for_trigger(case.prompt, workdir, agent, skill.name)
        return TriggerOutcome(case.id, case.prompt, case.should_trigger, did)

    report = TriggerReport()
    try:
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
            for outcome in pool.map(work, cases):
                report.outcomes.append(outcome)
                mark = "ok  " if outcome.correct else "MISS"
                on_event(
                    f"  [{len(report.outcomes)}/{len(cases)}] {outcome.id} "
                    f"{mark} {outcome.kind}  (should={outcome.should_trigger}, did={outcome.did_trigger})"
                )
    finally:
        _force_remove(workroot)
    return report


def render(skill_name: str, report: TriggerReport) -> str:
    rule = "-" * 56
    lines = ["", "TRIGGER EVALUATION", rule, "", f"Skill:  {skill_name}", ""]
    lines.append(f"  {'case':<16}{'should':>8}{'did':>6}   result")
    for o in report.outcomes:
        flag = "ok" if o.correct else "MISS"
        lines.append(f"  {o.id:<16}{str(o.should_trigger):>8}{str(o.did_trigger):>6}   {o.kind} {flag}")

    def pct(v: float | None) -> str:
        return "n/a" if v is None else f"{v * 100:.0f}%"

    lines.extend(["", rule, "", f"  Fired correctly (accuracy): {pct(report.accuracy)}"])
    lines.append(f"  Precision (when it fired, was it right): {pct(report.precision)}   FP={report.fp}")
    lines.append(f"  Recall (of prompts that should fire it): {pct(report.recall)}   FN={report.fn}")
    lines.append("")
    if report.fn:
        lines.append(f"  ! {report.fn} prompt(s) that should have used the skill did not — "
                     "the skill is available but not being reached for.")
    if report.fp:
        lines.append(f"  ! {report.fp} prompt(s) triggered it that should not have — "
                     "the description is too broad.")
    if not report.fn and not report.fp:
        lines.append("  + Triggers cleanly on the right prompts and stays quiet on the rest.")
    lines.append("")
    return "\n".join(lines)
