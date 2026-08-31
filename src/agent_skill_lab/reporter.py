"""Terminal rendering of validation and benchmark results."""

from __future__ import annotations

import math

from .scoring import Summary, verdict_lines
from .validator import Report

RULE = "-" * 56
CI_UNKNOWN = "[too few runs]"


def _fmt_int(value: float) -> str:
    return f"{value:,.0f}"


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _fmt_secs(ms: float) -> str:
    return f"{ms / 1000:.0f}s"


def _fmt_cost(value: float) -> str:
    return f"${value:.4f}"


def _fmt_score(value: float) -> str:
    return f"{value:.2f}"


def render_validation(report: Report, title: str) -> str:
    lines = [title, RULE]
    for check in report.checks:
        if check.ok:
            lines.append(f"  [ok]   {check.message}")
        elif check.level == "warn":
            lines.append(f"  [warn] {check.message}")
        else:
            lines.append(f"  [FAIL] {check.message}")
    lines.append(RULE)
    if report.errors:
        lines.append(f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)")
    else:
        lines.append(f"Valid. {len(report.warnings)} warning(s)")
    return "\n".join(lines)


def _row(label: str, without: str, with_skill: str) -> str:
    return f"{label:<18}{without:>11}{with_skill:>11}"


def _delta_row(label: str, value: str, ci: str, conclusive: bool) -> str:
    mark = " " if conclusive else "~"
    return f"{mark} {label:<16}{value:>11}   {ci}"


def render_summary(
    summary: Summary,
    *,
    skill_name: str,
    model: str,
    fingerprint: str = "",
) -> str:
    lines = ["", "AGENT SKILL REPORT", RULE, ""]
    lines.append(f"Skill:  {skill_name}" + (f"  ({fingerprint})" if fingerprint else ""))
    lines.append(f"Agent:  Claude Code / {model}")
    lines.append(
        f"Runs:   {summary.n_per_condition} per condition"
        f"  x  {summary.n_tasks} task(s)  =  "
        f"{summary.n_per_condition * summary.n_tasks * 2} agent runs"
    )
    lines.append("")
    lines.append(_row("", "Without", "With"))

    fmt = {
        "success": ("Task success", _fmt_pct),
        "assertion_score": ("Assertion score", _fmt_score),
        "tokens": ("Tokens", _fmt_int),
        "duration_ms": ("Time", _fmt_secs),
        "cost_usd": ("Cost", _fmt_cost),
    }
    for metric, (label, formatter) in fmt.items():
        lines.append(
            _row(label, formatter(summary.without[metric]), formatter(summary.with_skill[metric]))
        )

    lines.extend(["", RULE, "IMPACT   (95% bootstrap CI on the delta)", ""])

    for metric, (label, _formatter) in fmt.items():
        delta = summary.deltas[metric]
        bounded = math.isfinite(delta.ci_low) and math.isfinite(delta.ci_high)

        if metric == "success":
            value = f"{delta.absolute * 100:+.1f}pp"
            ci = f"[{delta.ci_low * 100:+.1f}, {delta.ci_high * 100:+.1f}]" if bounded else CI_UNKNOWN
            if delta.p_value is not None:
                ci += f"   p={delta.p_value:.3f}"
        elif metric == "assertion_score":
            value = f"{delta.absolute:+.2f}"
            ci = f"[{delta.ci_low:+.2f}, {delta.ci_high:+.2f}]" if bounded else CI_UNKNOWN
        elif delta.relative_pct is None:
            # Baseline is zero, so a percentage change is undefined; showing one
            # would be an invented number.
            value = f"{delta.absolute:+.4g}"
            ci = f"[{delta.ci_low:+.4g}, {delta.ci_high:+.4g}]" if bounded else CI_UNKNOWN
        else:
            base = delta.without_mean
            value = f"{delta.relative_pct:+.1f}%"
            ci = (
                f"[{delta.ci_low / base * 100:+.1f}%, {delta.ci_high / base * 100:+.1f}%]"
                if bounded
                else CI_UNKNOWN
            )
        lines.append(_delta_row(label, value, ci, delta.conclusive))

    lines.append("")
    lines.append(f"CONFIDENCE  {summary.confidence}  (N={summary.n_per_condition} per condition)")
    lines.append("~ marks a delta not distinguishable from run-to-run noise.")
    lines.append("Task success is judged by Fisher exact test (p<0.05); the rest by the interval.")

    if summary.per_task and summary.n_tasks > 1:
        lines.extend(["", RULE, "PER TASK  (success rate)", ""])
        for task_id, stats in summary.per_task.items():
            lines.append(
                _row(task_id, _fmt_pct(stats["without_success"]), _fmt_pct(stats["with_success"]))
            )

    lines.extend(["", RULE, "VERDICT", ""])
    lines.extend(f"  {line}" for line in verdict_lines(summary))
    lines.append("")
    return "\n".join(lines)


def render_estimate(est: dict, *, model: str) -> str:
    def secs(s: float) -> str:
        return f"{s/60:.0f}m" if s >= 90 else f"{s:.0f}s"

    lines = ["", "ESTIMATE  (before spending anything)", RULE, ""]
    lines.append(f"Model:  {model}")
    lines.append(f"Runs:   {est['total_runs']} agent invocations")
    lines.append("")
    lines.append(f"Cost:   ~${est['cost_low']:.2f} - ${est['cost_high']:.2f}")
    lines.append(f"Time:   ~{secs(est['secs_low'])} - {secs(est['secs_high'])}  (wall, at configured parallelism)")
    lines.append("")
    if est["have_history"]:
        lines.append("Based on this skill's recorded run history.")
    else:
        lines.append("No history yet - this is a coarse prior and may be off by 2-3x.")
        lines.append("Run once, then estimates use your real numbers.")
    lines.append("")
    lines.append("These are real tokens on a real agent. Nothing has run yet.")
    return "\n".join(lines)


def render_dry_run(results_by_task: dict) -> str:
    lines = ["", "ASSERTION DRY RUN  (against the untouched fixture)", RULE, ""]
    trivial = 0
    broken_guards = 0

    # file_unchanged/file_absent assert a structural starting state; if one
    # fails on the pristine fixture the fixture itself is wrong. A negative
    # file_contains is different: it can be a guard (pattern absent, stays
    # absent) OR a measurement (pattern present, agent must remove it), and only
    # the fixture result tells them apart.
    structural_guards = {"file_unchanged", "file_absent"}

    for task_id, results in results_by_task.items():
        lines.append(f"{task_id}")
        for result in results:
            if result.is_guard and result.passed:
                lines.append(f"  [guard]   {result.label}")
            elif result.is_guard and result.kind in structural_guards:
                broken_guards += 1
                lines.append(f"  [BROKEN]  {result.label}")
                lines.append(f"            guard already fails on the fixture: {result.detail}")
            elif result.passed:
                trivial += 1
                lines.append(f"  [TRIVIAL] {result.label}")
                lines.append("            passes before the agent runs - it proves nothing")
            else:
                lines.append(f"  [ok]      {result.label}  ({result.detail or 'fails as expected'})")
        lines.append("")

    lines.append(RULE)
    if trivial:
        lines.append(
            f"{trivial} assertion(s) already pass on the pristine fixture. "
            "Tighten them, or the benchmark will score the agent for doing nothing."
        )
    if broken_guards:
        lines.append(f"{broken_guards} guard assertion(s) already fail on the fixture - fix the fixture.")
    if not trivial and not broken_guards:
        lines.append(
            "Every measuring assertion fails on the pristine fixture and every guard holds. "
            "The suite can measure work."
        )
    return "\n".join(lines)
