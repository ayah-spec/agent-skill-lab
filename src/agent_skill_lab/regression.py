"""Compare a run against an earlier baseline and decide if the skill regressed.

The naive version of this feature — subtract two aggregate scores and alarm on
any drop — is exactly what the statistics layer exists to prevent. LLM runs are
noisy; an 87.4 that becomes 85.7 next week usually changed nothing but the dice.
So a regression is declared only when the drop in with-skill task success is
larger than run-to-run noise can explain (Fisher exact on the per-run outcomes),
never on the point estimate alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import storage
from .scoring import ALPHA, fisher_exact


class RegressionError(Exception):
    """No usable pair of runs to compare."""


@dataclass
class RegressionResult:
    baseline_file: str
    current_file: str
    baseline_fingerprint: str
    current_fingerprint: str
    skill_changed: bool
    baseline_success: float
    current_success: float
    delta: float
    p_value: float
    n_baseline: int
    n_current: int
    status: str  # PASS | REGRESSION | IMPROVEMENT | INCONCLUSIVE
    note: str = ""

    @property
    def is_regression(self) -> bool:
        return self.status == "REGRESSION"


def _run_files(skill_dir: Path) -> list[Path]:
    target = storage.runs_dir(skill_dir)
    if not target.is_dir():
        return []
    return sorted(target.glob("*.json"))


def _with_skill_outcomes(record: dict) -> list[int]:
    """Per-run success booleans for the with-skill condition, as 0/1."""
    return [1 if r.get("success") else 0 for r in record.get("runs", []) if r.get("with_skill")]


def _load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def choose_baseline(skill_dir: Path, current: Path) -> Path | None:
    """The most recent earlier run whose skill content differs from `current`.

    A different fingerprint means the skill actually changed, which is what a
    regression check is about. If every earlier run has the same content, fall
    back to the immediately preceding run so the command still reports noise.
    """
    files = [p for p in _run_files(skill_dir) if p != current]
    if not files:
        return None
    current_fp = _load(current).get("fingerprint")
    for path in reversed(files):  # newest earlier run first
        if _load(path).get("fingerprint") != current_fp:
            return path
    return files[-1]


def compare(
    skill_dir: Path,
    *,
    baseline: Path | None = None,
    current: Path | None = None,
) -> RegressionResult:
    files = _run_files(skill_dir)
    if not files:
        raise RegressionError(
            f"no recorded runs in {storage.runs_dir(skill_dir)}. Run `agent-skill test` first."
        )

    current = Path(current) if current else files[-1]
    baseline = Path(baseline) if baseline else choose_baseline(skill_dir, current)
    if baseline is None:
        raise RegressionError(
            "only one run on record; nothing to compare against. "
            "Run `agent-skill test` again after changing the skill."
        )

    base_rec, cur_rec = _load(baseline), _load(current)
    base_out, cur_out = _with_skill_outcomes(base_rec), _with_skill_outcomes(cur_rec)
    if not base_out or not cur_out:
        raise RegressionError("a run has no with-skill outcomes recorded; cannot compare.")

    base_success = sum(base_out) / len(base_out)
    cur_success = sum(cur_out) / len(cur_out)
    delta = cur_success - base_success

    p_value = fisher_exact(
        sum(cur_out),
        len(cur_out) - sum(cur_out),
        sum(base_out),
        len(base_out) - sum(base_out),
    )

    conclusive = p_value < ALPHA
    if conclusive and delta < 0:
        status = "REGRESSION"
    elif conclusive and delta > 0:
        status = "IMPROVEMENT"
    elif delta == 0:
        status = "PASS"
    else:
        status = "INCONCLUSIVE"

    base_fp = str(base_rec.get("fingerprint", ""))
    cur_fp = str(cur_rec.get("fingerprint", ""))
    skill_changed = base_fp != cur_fp

    note = ""
    if not skill_changed:
        note = "same skill content on both sides — this compares run-to-run noise, not a change."
    elif status == "INCONCLUSIVE":
        note = "drop is within what noise produces at this sample size; raise N to decide."

    return RegressionResult(
        baseline_file=baseline.name,
        current_file=current.name,
        baseline_fingerprint=base_fp,
        current_fingerprint=cur_fp,
        skill_changed=skill_changed,
        baseline_success=base_success,
        current_success=cur_success,
        delta=delta,
        p_value=p_value,
        n_baseline=len(base_out),
        n_current=len(cur_out),
        status=status,
        note=note,
    )


def render(result: RegressionResult) -> str:
    rule = "-" * 56
    arrow = "->"
    lines = ["", "REGRESSION CHECK", rule, ""]
    lines.append(f"Baseline:  {result.baseline_file}  ({result.baseline_fingerprint})")
    lines.append(f"Current:   {result.current_file}  ({result.current_fingerprint})")
    if result.skill_changed:
        lines.append("Skill content changed between the two runs.")
    lines.append("")
    lines.append(
        f"With-skill success:  {result.baseline_success * 100:.0f}%  {arrow}  "
        f"{result.current_success * 100:.0f}%   "
        f"({result.delta * 100:+.0f}pp, p={result.p_value:.3f})"
    )
    lines.append(f"Runs compared:       {result.n_baseline}  vs  {result.n_current}")
    lines.append("")
    lines.append(rule)

    banner = {
        "REGRESSION": "x  REGRESSION — with-skill success dropped beyond run-to-run noise.",
        "IMPROVEMENT": "+  IMPROVEMENT — with-skill success rose beyond run-to-run noise.",
        "PASS": "=  PASS — no change in with-skill success.",
        "INCONCLUSIVE": "~  PASS (inconclusive) — any change is within noise.",
    }[result.status]
    lines.append(banner)
    if result.note:
        lines.append(f"   {result.note}")
    lines.append("")
    return "\n".join(lines)
