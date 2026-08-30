"""Aggregation and uncertainty estimates.

LLM runs are noisy: the same prompt twice gives different token counts, timings,
and sometimes different outcomes. Reporting a single number invites false
regression alarms, so every delta here carries a bootstrap confidence interval
and a confidence label derived from the actual sample size.
"""

from __future__ import annotations

import random
import statistics
from dataclasses import asdict, dataclass, field
from math import comb

from .runner import RunResult

METRICS = ("success", "assertion_score", "tokens", "duration_ms", "cost_usd")

# Lower is better for these; the verdict flips sign accordingly.
LOWER_IS_BETTER = {"tokens", "duration_ms", "cost_usd"}


ALPHA = 0.05


@dataclass
class Delta:
    metric: str
    without_mean: float
    with_mean: float
    absolute: float
    relative_pct: float | None
    ci_low: float
    ci_high: float
    conclusive: bool
    improved: bool
    p_value: float | None = None


@dataclass
class Summary:
    n_per_condition: int
    n_tasks: int
    confidence: str
    without: dict[str, float] = field(default_factory=dict)
    with_skill: dict[str, float] = field(default_factory=dict)
    stdev: dict[str, dict[str, float]] = field(default_factory=dict)
    deltas: dict[str, Delta] = field(default_factory=dict)
    per_task: dict[str, dict] = field(default_factory=dict)
    agent_errors: int = 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data["deltas"] = {k: asdict(v) for k, v in self.deltas.items()}
        return data


def _values(runs: list[RunResult], metric: str) -> list[float]:
    if metric == "success":
        return [1.0 if r.success else 0.0 for r in runs]
    return [float(getattr(r, metric)) for r in runs]


def _mean(values: list[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def bootstrap_delta_ci(
    baseline: list[float],
    treatment: list[float],
    *,
    iterations: int = 4000,
    level: float = 1.0 - ALPHA,
    seed: int = 1234,
) -> tuple[float, float]:
    """Percentile CI for mean(treatment) - mean(baseline).

    Resampling makes no normality assumption, which matters because these
    samples are tiny and the distributions are not Gaussian.

    The level matches ALPHA on purpose: a 90% interval calls pure noise
    "conclusive" one time in ten, which at five metrics per report means most
    reports would contain a false claim.
    """
    if len(baseline) < 2 or len(treatment) < 2:
        return (float("-inf"), float("inf"))

    rng = random.Random(seed)
    deltas = []
    for _ in range(iterations):
        a = _mean([rng.choice(baseline) for _ in baseline])
        b = _mean([rng.choice(treatment) for _ in treatment])
        deltas.append(b - a)
    deltas.sort()
    tail = (1.0 - level) / 2.0
    low = deltas[int(tail * (len(deltas) - 1))]
    high = deltas[int((1.0 - tail) * (len(deltas) - 1))]
    return (low, high)


def _hypergeom_pmf(k: int, row1: int, row2: int, col1: int) -> float:
    return comb(row1, k) * comb(row2, col1 - k) / comb(row1 + row2, col1)


def fisher_exact(success_a: int, fail_a: int, success_b: int, fail_b: int) -> float:
    """Two-sided Fisher exact p-value for a 2x2 table of task outcomes.

    Success is Bernoulli and the samples here are tiny. Percentile bootstrap is
    anti-conservative in exactly that regime - on 5 runs per condition it
    happily reports a "conclusive" effect that is pure chance - so the pass/fail
    verdict uses an exact test instead. The bootstrap interval is still shown,
    because it communicates effect size, which a p-value does not.
    """
    row1, row2 = success_a + fail_a, success_b + fail_b
    col1 = success_a + success_b
    if row1 == 0 or row2 == 0 or col1 == 0 or col1 == row1 + row2:
        return 1.0

    observed = _hypergeom_pmf(success_a, row1, row2, col1)
    total = 0.0
    for k in range(max(0, col1 - row2), min(row1, col1) + 1):
        probability = _hypergeom_pmf(k, row1, row2, col1)
        if probability <= observed * (1 + 1e-9):
            total += probability
    return min(1.0, total)


def confidence_label(n_per_condition: int) -> str:
    if n_per_condition < 5:
        return "LOW"
    if n_per_condition < 10:
        return "MEDIUM"
    return "HIGH"


def _delta(metric: str, baseline: list[float], treatment: list[float]) -> Delta:
    base_mean, treat_mean = _mean(baseline), _mean(treatment)
    absolute = treat_mean - base_mean
    relative = (absolute / base_mean * 100.0) if base_mean else None
    low, high = bootstrap_delta_ci(baseline, treatment)

    p_value = None
    if metric == "success":
        successes_a = int(sum(baseline))
        successes_b = int(sum(treatment))
        p_value = fisher_exact(
            successes_a,
            len(baseline) - successes_a,
            successes_b,
            len(treatment) - successes_b,
        )
        conclusive = p_value < ALPHA
    else:
        conclusive = low > 0 or high < 0

    improved = absolute < 0 if metric in LOWER_IS_BETTER else absolute > 0
    return Delta(
        metric=metric,
        without_mean=base_mean,
        with_mean=treat_mean,
        absolute=absolute,
        relative_pct=relative,
        ci_low=low,
        ci_high=high,
        conclusive=conclusive,
        improved=improved,
        p_value=p_value,
    )


def summarise(results: list[RunResult]) -> Summary:
    without = [r for r in results if not r.with_skill]
    with_skill = [r for r in results if r.with_skill]
    task_ids = sorted({r.task_id for r in results})
    n_per_condition = len(without) // max(1, len(task_ids))

    summary = Summary(
        n_per_condition=n_per_condition,
        n_tasks=len(task_ids),
        confidence=confidence_label(n_per_condition),
        agent_errors=sum(1 for r in results if r.agent_error),
    )

    for metric in METRICS:
        base_values = _values(without, metric)
        treat_values = _values(with_skill, metric)
        summary.without[metric] = _mean(base_values)
        summary.with_skill[metric] = _mean(treat_values)
        summary.stdev[metric] = {
            "without": statistics.stdev(base_values) if len(base_values) > 1 else 0.0,
            "with": statistics.stdev(treat_values) if len(treat_values) > 1 else 0.0,
        }
        summary.deltas[metric] = _delta(metric, base_values, treat_values)

    for task_id in task_ids:
        task_without = [r for r in without if r.task_id == task_id]
        task_with = [r for r in with_skill if r.task_id == task_id]
        summary.per_task[task_id] = {
            "without_success": _mean(_values(task_without, "success")),
            "with_success": _mean(_values(task_with, "success")),
            "without_tokens": _mean(_values(task_without, "tokens")),
            "with_tokens": _mean(_values(task_with, "tokens")),
        }

    return summary


def verdict_lines(summary: Summary) -> list[str]:
    """Human-readable verdict. Never claims more than the sample supports."""
    lines: list[str] = []
    success = summary.deltas.get("success")

    if success is None or summary.n_per_condition == 0:
        return ["? No runs recorded."]

    p_text = f" (p={success.p_value:.3f})" if success.p_value is not None else ""
    if success.conclusive and success.improved:
        lines.append(f"+ Skill improves task success beyond run-to-run noise{p_text}.")
    elif success.conclusive and not success.improved:
        lines.append(f"- Skill REDUCES task success beyond run-to-run noise{p_text}.")
    else:
        observed = f"{success.absolute * 100:+.1f}pp observed"
        lines.append(
            f"~ No conclusive effect on task success: {observed}{p_text} "
            "is within what chance produces at this sample size."
        )

    secondary_claims = 0
    for metric, noun in (("tokens", "Token usage"), ("duration_ms", "Wall time")):
        delta = summary.deltas[metric]
        if delta.conclusive:
            secondary_claims += 1
            direction = "reduced" if delta.improved else "increased"
            lines.append(f"{'+' if delta.improved else '-'} {noun} {direction}.")

    if secondary_claims and summary.n_per_condition < 10:
        # Several metrics are tested per report, so at a 5% threshold roughly one
        # report in seven shows a secondary effect that is not real.
        lines.append(
            "! Secondary metrics are not corrected for multiple comparisons. "
            "Confirm one at a higher N before acting on it."
        )

    if summary.confidence == "LOW":
        lines.append(
            f"! LOW CONFIDENCE (N={summary.n_per_condition} per condition). "
            "Treat this as a smoke test, not evidence."
        )
    if summary.agent_errors:
        lines.append(f"! {summary.agent_errors} run(s) had agent errors; results may be skewed.")

    return lines
