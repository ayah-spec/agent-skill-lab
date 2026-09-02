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


def _cps(v: float | None) -> str:
    return "n/a" if v is None else f"${v:.4f}"


def _cpsi(v: float | None) -> str:
    return "n/a" if v is None else f"{v:,.0f}"


def _cpss(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.0f}s"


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
    lines = ["", "CRUCIBLE REPORT", RULE, ""]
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

    def value_ci(metric: str, delta) -> tuple[str, str]:
        bounded = math.isfinite(delta.ci_low) and math.isfinite(delta.ci_high)
        if metric == "success":
            return (
                f"{delta.absolute * 100:+.1f}pp",
                f"[{delta.ci_low * 100:+.1f}, {delta.ci_high * 100:+.1f}]" if bounded else CI_UNKNOWN,
            )
        if metric == "assertion_score":
            return (
                f"{delta.absolute:+.2f}",
                f"[{delta.ci_low:+.2f}, {delta.ci_high:+.2f}]" if bounded else CI_UNKNOWN,
            )
        if delta.relative_pct is None:
            return (
                f"{delta.absolute:+.4g}",
                f"[{delta.ci_low:+.4g}, {delta.ci_high:+.4g}]" if bounded else CI_UNKNOWN,
            )
        base = delta.without_mean
        return (
            f"{delta.relative_pct:+.1f}%",
            f"[{delta.ci_low / base * 100:+.1f}%, {delta.ci_high / base * 100:+.1f}%]" if bounded else CI_UNKNOWN,
        )

    # PRIMARY — the one pre-registered question that decides the verdict.
    lines.extend(["", RULE, "PRIMARY OUTCOME   (decides the verdict)", ""])
    d = summary.deltas["success"]
    value, ci = value_ci("success", d)
    p = f"   p={d.p_value:.3f}" if d.p_value is not None else ""
    lines.append(_delta_row("Task success", value, ci + p, d.conclusive))

    # SECONDARY — reported, Holm-corrected, never drives the pass/fail.
    lines.extend(["", "SECONDARY OUTCOMES   (Holm-adjusted; not a gate)", ""])
    for metric, (label, _f) in fmt.items():
        if metric == "success":
            continue
        delta = summary.deltas[metric]
        value, ci = value_ci(metric, delta)
        adj = f"   adj.p={delta.adjusted_p:.3f}" if delta.adjusted_p is not None else "   (uncorrected)"
        # A secondary metric counts as conclusive only via its Holm-adjusted p.
        conclusive = delta.conclusive and delta.adjusted_p is not None
        lines.append(_delta_row(label, value, ci + adj, conclusive))

    # COST-EFFECTIVENESS — a higher success rate is not free.
    ps = summary.per_success or {}
    pw, pwith = ps.get("without") or {}, ps.get("with") or {}
    if pw or pwith:
        lines.extend(["", "COST-EFFECTIVENESS   (per successful task)", ""])

        def per(v):
            return "n/a" if v is None else v
        lines.append(_row("", "Without", "With"))
        if pw.get("cost") is not None or pwith.get("cost") is not None:
            lines.append(_row("Cost/success", _cps(pw.get("cost")), _cps(pwith.get("cost"))))
        if pw.get("tokens") is not None or pwith.get("tokens") is not None:
            lines.append(_row("Tokens/success", _cpsi(pw.get("tokens")), _cpsi(pwith.get("tokens"))))
        if pw.get("seconds") is not None or pwith.get("seconds") is not None:
            lines.append(_row("Time/success", _cpss(pw.get("seconds")), _cpss(pwith.get("seconds"))))
        lines.append("  (n/a means that condition solved nothing, so the ratio is undefined)")

    lines.append("")
    lines.append(f"CONFIDENCE  {summary.confidence}  (N={summary.n_per_condition} per condition)")
    lines.append("~ marks a delta not distinguishable from noise.")
    lines.append("Primary (task success): Fisher exact, p<0.05. Secondary: permutation p, Holm-corrected.")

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

    power = est.get("power")
    if power:
        lines.extend(["", "POWER vs COST   (per-condition N)", ""])
        lines.append(f"  {'N':>4}{'cost':>16}{'min detectable effect':>26}")
        for p in power:
            cost = f"~${p['cost_low']:.2f}-${p['cost_high']:.2f}"
            if p["mde_pp"] is None:
                mde = "cannot prove anything"
            else:
                mde = f">= {p['mde_pp']:.0f}pp (best case)"
            star = "  <- configured" if p["n"] == est.get("configured_n") else ""
            lines.append(f"  {p['n']:>4}{cost:>16}{mde:>26}{star}")
        lines.append("")
        lines.append(
            f"  Recommended N >= {est['recommended_n']}: the cheapest N that can call a "
            "moderate effect (<=40pp) conclusive."
        )
        lines.append(
            "  'Best case' assumes a clean baseline; a noisier baseline needs a larger effect "
            "or a larger N."
        )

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
