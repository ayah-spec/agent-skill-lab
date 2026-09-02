"""Aggregation and uncertainty estimates.

LLM runs are noisy: the same prompt twice gives different token counts, timings,
and sometimes different outcomes. Reporting a single number invites false
regression alarms, so every delta carries an uncertainty estimate.

Two tiers, on purpose:
  - PRIMARY (task success) decides the verdict and the CI gate. One
    pre-registered question, judged by Fisher's exact test.
  - SECONDARY (assertion score, tokens, time, cost) are reported with
    Holm-Bonferroni-corrected p-values. Testing several metrics at 0.05 each
    inflates the false-positive rate; Holm controls the family-wise error so a
    "conclusive" secondary claim means something.
"""

from __future__ import annotations

import random
import statistics
from dataclasses import asdict, dataclass, field
from math import comb

from .runner import RunResult

PRIMARY = "success"
SECONDARY = ("assertion_score", "tokens", "duration_ms", "cost_usd")
METRICS = (PRIMARY, *SECONDARY)

# Lower is better for these; the verdict flips sign accordingly.
LOWER_IS_BETTER = {"tokens", "duration_ms", "cost_usd"}

ALPHA = 0.05


@dataclass
class Delta:
    metric: str
    tier: str
    without_mean: float
    with_mean: float
    absolute: float
    relative_pct: float | None
    ci_low: float
    ci_high: float
    conclusive: bool
    improved: bool
    p_value: float | None = None
    adjusted_p: float | None = None  # Holm-adjusted, secondary metrics only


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
    per_success: dict[str, dict] = field(default_factory=dict)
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
    samples are tiny and the distributions are not Gaussian. Reported for effect
    size; significance is decided by the p-value tests below.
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


def permutation_p_value(
    baseline: list[float],
    treatment: list[float],
    *,
    iterations: int = 5000,
    seed: int = 99,
) -> float:
    """Two-sided permutation p-value for a difference in means.

    Pool the two conditions, reshuffle the labels, and see how often a mean
    difference at least as large as observed appears by chance. No distributional
    assumption — the right tool for tiny, non-Gaussian samples of tokens/time.
    """
    n = len(baseline)
    if n < 2 or len(treatment) < 2:
        return 1.0
    observed = abs(_mean(treatment) - _mean(baseline))
    if observed == 0:
        return 1.0
    pool = baseline + treatment
    rng = random.Random(seed)
    at_least = 0
    for _ in range(iterations):
        rng.shuffle(pool)
        diff = abs(_mean(pool[n:]) - _mean(pool[:n]))
        if diff >= observed - 1e-12:
            at_least += 1
    # +1 smoothing: a permutation test never reports p=0.
    return (at_least + 1) / (iterations + 1)


def holm_bonferroni(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm step-down adjustment. Controls the family-wise error rate.

    Conservative and simple to explain: reject the smallest p only if it clears
    alpha/m, the next only if it clears alpha/(m-1), and so on. Returned as
    adjusted p-values so the caller can compare each against a single alpha.
    """
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 0.0
    for i, (name, p) in enumerate(items):
        adj = min(1.0, (m - i) * p)
        running = max(running, adj)  # enforce monotonic non-decreasing
        adjusted[name] = running
    return adjusted


def _hypergeom_pmf(k: int, row1: int, row2: int, col1: int) -> float:
    return comb(row1, k) * comb(row2, col1 - k) / comb(row1 + row2, col1)


def fisher_exact(success_a: int, fail_a: int, success_b: int, fail_b: int) -> float:
    """Two-sided Fisher exact p-value for a 2x2 table of task outcomes.

    Success is Bernoulli and the samples here are tiny. Percentile bootstrap is
    anti-conservative in exactly that regime, so the primary pass/fail verdict
    uses an exact test instead.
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


def min_detectable_effect(n_per_condition: int, *, alpha: float = ALPHA) -> float | None:
    """Best-case minimum detectable effect for task success, in percentage points.

    The smallest treatment success rate that clears Fisher's exact test at
    `alpha` given the most favourable baseline (0 successes). It is a floor: even
    with a spotless baseline you cannot call an effect smaller than this
    conclusive at this N. Returns None if even complete separation (0/n vs n/n)
    is not significant — which is why very small N cannot prove anything.
    """
    if n_per_condition < 1:
        return None
    for k in range(1, n_per_condition + 1):
        if fisher_exact(0, n_per_condition, k, n_per_condition - k) < alpha:
            return k / n_per_condition * 100.0
    return None


def confidence_label(n_per_condition: int) -> str:
    if n_per_condition < 5:
        return "LOW"
    if n_per_condition < 10:
        return "MEDIUM"
    return "HIGH"


def _delta(metric: str, tier: str, baseline: list[float], treatment: list[float]) -> Delta:
    base_mean, treat_mean = _mean(baseline), _mean(treatment)
    absolute = treat_mean - base_mean
    relative = (absolute / base_mean * 100.0) if base_mean else None
    low, high = bootstrap_delta_ci(baseline, treatment)

    if metric == PRIMARY:
        successes_a, successes_b = int(sum(baseline)), int(sum(treatment))
        p_value = fisher_exact(
            successes_a, len(baseline) - successes_a,
            successes_b, len(treatment) - successes_b,
        )
        conclusive = p_value < ALPHA  # unadjusted: the single primary question
    else:
        p_value = permutation_p_value(baseline, treatment)
        conclusive = False  # decided after Holm correction across the family

    improved = absolute < 0 if metric in LOWER_IS_BETTER else absolute > 0
    return Delta(
        metric=metric,
        tier=tier,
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


def _per_success(runs: list[RunResult]) -> dict[str, float | None]:
    """Cost/tokens/time per SUCCESSFUL task. A higher success rate bought with
    disproportionately more spend is not obviously a win — this makes the trade
    visible. None when nothing succeeded (the ratio is undefined)."""
    n = len(runs)
    successes = sum(1 for r in runs if r.success)
    if n == 0:
        return {"cost": None, "tokens": None, "seconds": None, "success_rate": 0.0}
    rate = successes / n
    if successes == 0:
        return {"cost": None, "tokens": None, "seconds": None, "success_rate": 0.0}
    cost_per_run = _mean([r.cost_usd for r in runs])
    tokens_per_run = _mean([float(r.tokens) for r in runs])
    secs_per_run = _mean([r.duration_ms / 1000.0 for r in runs])
    return {
        "cost": cost_per_run / rate,
        "tokens": tokens_per_run / rate,
        "seconds": secs_per_run / rate,
        "success_rate": rate,
    }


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
        tier = "primary" if metric == PRIMARY else "secondary"
        base_values = _values(without, metric)
        treat_values = _values(with_skill, metric)
        summary.without[metric] = _mean(base_values)
        summary.with_skill[metric] = _mean(treat_values)
        summary.stdev[metric] = {
            "without": statistics.stdev(base_values) if len(base_values) > 1 else 0.0,
            "with": statistics.stdev(treat_values) if len(treat_values) > 1 else 0.0,
        }
        summary.deltas[metric] = _delta(metric, tier, base_values, treat_values)

    # Holm-correct the secondary family, then decide conclusiveness on the
    # adjusted p-values so the report cannot make an uncorrected secondary claim.
    raw = {m: summary.deltas[m].p_value for m in SECONDARY if summary.deltas[m].p_value is not None}
    adjusted = holm_bonferroni(raw) if raw else {}
    for metric, adj_p in adjusted.items():
        summary.deltas[metric].adjusted_p = adj_p
        summary.deltas[metric].conclusive = adj_p < ALPHA

    summary.per_success = {
        "without": _per_success(without),
        "with": _per_success(with_skill),
    }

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
    """Human-readable verdict. The verdict is decided by the PRIMARY metric only;
    secondary metrics are reported but never drive the pass/fail."""
    lines: list[str] = []
    success = summary.deltas.get(PRIMARY)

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

    # Direction words differ by metric: assertion score is higher-is-better,
    # tokens/time/cost are lower-is-better. "Improved" is the sign-correct word;
    # spell out the raw direction so a reader is never confused.
    directions = {
        "assertion_score": ("higher", "lower"),
        "tokens": ("reduced", "increased"),
        "duration_ms": ("reduced", "increased"),
        "cost_usd": ("reduced", "increased"),
    }
    nouns = {
        "assertion_score": "Assertion score",
        "tokens": "Token usage",
        "duration_ms": "Wall time",
        "cost_usd": "Cost",
    }
    for metric in SECONDARY:
        delta = summary.deltas[metric]
        # A secondary claim requires the Holm-adjusted p (older records lack it
        # and cannot support a corrected claim).
        if delta.conclusive and delta.adjusted_p is not None:
            better, worse = directions[metric]
            word = better if delta.improved else worse
            lines.append(
                f"{'+' if delta.improved else '-'} {nouns[metric]} {word} "
                f"(Holm-adjusted p={delta.adjusted_p:.3f})."
            )

    if summary.confidence == "LOW":
        lines.append(
            f"! LOW CONFIDENCE (N={summary.n_per_condition} per condition). "
            "Treat this as a smoke test, not evidence."
        )
    if summary.agent_errors:
        lines.append(f"! {summary.agent_errors} run(s) had agent errors; results may be skewed.")

    return lines
