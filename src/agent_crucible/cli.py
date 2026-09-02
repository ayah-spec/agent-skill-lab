"""Command line entry point: crucible {init,validate,test,report,regression}."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, environment, regression, reporter, scaffold, storage
from .config import ConfigError, load_skill, load_suite
from .runner import AgentError, check_agent_ready, dry_run, estimate, run_suite
from .scoring import Summary, summarise
from .validator import validate


def _out(message: str = "") -> None:
    print(message, flush=True)


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    _out(f"Scaffolding skill in {target.resolve()}")
    for line in scaffold.init_skill(target, force=args.force):
        _out(line)
    _out()
    _out("Next: fill in SKILL.md, then replace the TODOs in evals/task-001.yaml.")
    _out("`crucible validate` fails while placeholders remain - that is on purpose.")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    report = validate(Path(args.path), include_suite=not args.skill_only)
    _out(reporter.render_validation(report, f"VALIDATE  {Path(args.path).resolve()}"))
    return 0 if report.passed else 1


def cmd_test(args: argparse.Namespace) -> int:
    skill_dir = Path(args.path)

    report = validate(skill_dir)
    if not report.passed:
        _out(reporter.render_validation(report, f"VALIDATE  {skill_dir.resolve()}"))
        _out()
        _out("Fix the errors above before benchmarking. Nothing was run.")
        return 1
    if report.warnings and not args.quiet:
        for warning in report.warnings:
            _out(f"  [warn] {warning.message}")
        _out()

    suite = load_suite(
        skill_dir,
        repeats=args.repeats,
        model=args.model,
        only_tasks=args.task or None,
        group=args.group,
    )
    if args.group:
        _out(f"Group:  {args.group}  ({len(suite.tasks)} task(s))")

    if args.dry_run:
        _out(reporter.render_dry_run(dry_run(suite)))
        return 0

    if args.estimate:
        _out(reporter.render_estimate(estimate(suite), model=suite.agent.model))
        return 0

    not_ready = check_agent_ready(suite.agent)
    if not_ready:
        _out(f"CANNOT RUN: {not_ready}")
        return 2

    est = estimate(suite)
    _out(reporter.render_estimate(est, model=suite.agent.model))

    total = len(suite.tasks) * suite.repeats * 2
    _out(f"Skill:  {suite.skill.name}  ({suite.skill.fingerprint()})")
    _out(f"Model:  {suite.agent.model}")
    _out(f"Plan:   {len(suite.tasks)} task(s) x {suite.repeats} repeat(s) x 2 conditions = {total} agent runs")
    _out("Each run spends real tokens. Ctrl-C to abort.")
    _out()

    try:
        results = run_suite(suite, on_event=_out, keep_workspace=args.keep_workspace)
    except AgentError as exc:
        _out()
        _out(f"AGENT ERROR: {exc}")
        _out("Nothing usable was measured. Check `claude -p 'hi' --output-format json` works first.")
        return 2
    except KeyboardInterrupt:
        _out("\nAborted.")
        return 130

    summary = summarise(results)
    env = environment.collect(
        model=suite.agent.model,
        repeats=suite.repeats,
        skill_fingerprint=suite.skill.fingerprint(),
        suite_fingerprint=suite.fingerprint(),
    )
    path = storage.save_run(
        skill_dir,
        skill_name=suite.skill.name,
        fingerprint=suite.skill.fingerprint(),
        model=suite.agent.model,
        results=results,
        summary=summary,
        environment=env,
    )

    _out(
        reporter.render_summary(
            summary,
            skill_name=suite.skill.name,
            model=suite.agent.model,
            fingerprint=suite.skill.fingerprint(),
        )
    )
    _out(f"Saved: {path}")

    success = summary.deltas["success"]
    if args.strict and not (success.conclusive and success.improved):
        _out("--strict: no conclusive improvement in task success.")
        return 1
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    skill_dir = Path(args.path)
    record = storage.latest_run(skill_dir)
    if record is None:
        _out(f"No recorded runs in {storage.runs_dir(skill_dir)}. Run `crucible test` first.")
        return 1

    from dataclasses import fields

    from .scoring import Delta

    # Tolerate records written by older versions (before the metric-tier fields).
    summary_fields = {f.name for f in fields(Summary)}
    delta_fields = {f.name for f in fields(Delta)}
    saved = record["summary"]

    summary = Summary(**{k: v for k, v in saved.items() if k in summary_fields and k != "deltas"})
    summary.deltas = {}
    for name, v in saved["deltas"].items():
        data = {"tier": "primary" if name == "success" else "secondary", "adjusted_p": None}
        data.update({k: val for k, val in v.items() if k in delta_fields})
        summary.deltas[name] = Delta(**data)

    _out(
        reporter.render_summary(
            summary,
            skill_name=record["skill"],
            model=record["model"],
            fingerprint=record["fingerprint"],
        )
    )

    env = record.get("environment") or {}
    if env:
        _out("ENVIRONMENT  (what these numbers depend on)")
        for key in ("tool_version", "agent_version", "python", "platform", "suite_fingerprint"):
            if env.get(key):
                _out(f"  {key:<18}{env[key]}")
        _out()

    history = storage.load_history(skill_dir)
    if len(history) > 1 and args.history:
        _out("HISTORY")
        _out(f"  {'timestamp':<18}{'fingerprint':<18}{'success w/':>11}{'tokens w/':>12}")
        for entry in history[-10:]:
            _out(
                f"  {entry['timestamp']:<18}{entry['fingerprint']:<18}"
                f"{(entry.get('with_success') or 0) * 100:>10.0f}%"
                f"{(entry.get('with_tokens') or 0):>12,.0f}"
            )
        _out()
        _out("Fingerprint changes mean the skill content changed between runs.")
    return 0


def cmd_regression(args: argparse.Namespace) -> int:
    try:
        result = regression.compare(
            Path(args.path),
            baseline=Path(args.baseline) if args.baseline else None,
            current=Path(args.current) if args.current else None,
        )
    except regression.RegressionError as exc:
        _out(f"REGRESSION: {exc}")
        return 1

    _out(regression.render(result))
    # Exit 1 only on a real, conclusive regression, so CI blocks a genuine drop
    # without failing on noise.
    return 1 if result.is_regression else 0


def cmd_trigger(args: argparse.Namespace) -> int:
    from . import trigger

    skill_dir = Path(args.path)
    try:
        suite = load_suite(skill_dir, model=args.model)
        cases = trigger.load_cases(suite.evals_dir)
    except ConfigError as exc:
        _out(f"CONFIG ERROR: {exc}")
        return 1

    ready = check_agent_ready(suite.agent)
    if ready:
        _out(f"AGENT NOT READY: {ready}")
        return 2

    _out(f"Skill:  {suite.skill.name}")
    _out(f"Model:  {suite.agent.model}")
    _out(f"Plan:   {len(cases)} trigger case(s), 1 agent run each. Spends real tokens.")
    _out()
    seed = next((t.fixture for t in suite.tasks if t.fixture), None)
    try:
        report = trigger.run(
            suite.skill, cases, suite.agent,
            seed_fixture=seed, parallel=suite.parallel, on_event=_out,
        )
    except AgentError as exc:
        _out(f"\nAGENT ERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        _out("\nAborted.")
        return 130

    _out(trigger.render(suite.skill.name, report))

    if args.strict and (report.fp or report.fn):
        _out("--strict: trigger evaluation had false positives or false negatives.")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crucible",
        description="Reproducible A/B testing for Agent Skills.",
    )
    parser.add_argument("--version", action="version", version=f"agent-crucible {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="scaffold a skill and eval suite")
    init.add_argument("path", nargs="?", default=".", help="target directory")
    init.add_argument("--force", action="store_true", help="overwrite existing files")
    init.set_defaults(func=cmd_init)

    validate_cmd = subparsers.add_parser("validate", help="check a skill and its eval suite")
    validate_cmd.add_argument("path", nargs="?", default=".", help="skill directory")
    validate_cmd.add_argument("--skill-only", action="store_true", help="skip eval suite checks")
    validate_cmd.set_defaults(func=cmd_validate)

    test = subparsers.add_parser("test", help="run the A/B benchmark")
    test.add_argument("path", nargs="?", default=".", help="skill directory")
    test.add_argument("-n", "--repeats", type=int, help="runs per condition per task")
    test.add_argument("--model", help="override the model from evals.yaml")
    test.add_argument("--task", action="append", help="only run this task id (repeatable)")
    test.add_argument("--group", help="only run tasks in this group from evals.yaml (e.g. development, holdout)")
    test.add_argument(
        "--dry-run",
        action="store_true",
        help="check assertions against the pristine fixture without spawning an agent",
    )
    test.add_argument(
        "--estimate",
        action="store_true",
        help="project cost and time, then exit without spawning an agent",
    )
    test.add_argument("--keep-workspace", action="store_true", help="do not delete run workspaces")
    test.add_argument("--strict", action="store_true", help="exit 1 unless success improved conclusively")
    test.add_argument("--quiet", action="store_true", help="hide validation warnings")
    test.set_defaults(func=cmd_test)

    report = subparsers.add_parser("report", help="re-render the most recent run")
    report.add_argument("path", nargs="?", default=".", help="skill directory")
    report.add_argument("--history", action="store_true", help="also list previous invocations")
    report.set_defaults(func=cmd_report)

    reg = subparsers.add_parser(
        "regression",
        help="compare the latest run against an earlier baseline (exit 1 on a conclusive drop)",
    )
    reg.add_argument("path", nargs="?", default=".", help="skill directory")
    reg.add_argument("--baseline", help="baseline run JSON (default: newest earlier run with different skill content)")
    reg.add_argument("--current", help="current run JSON (default: newest run)")
    reg.set_defaults(func=cmd_regression)

    trig = subparsers.add_parser(
        "trigger",
        help="measure whether the skill fires when it should (needs evals/triggers.yaml)",
    )
    trig.add_argument("path", nargs="?", default=".", help="skill directory")
    trig.add_argument("--model", help="override the model from evals.yaml")
    trig.add_argument("--strict", action="store_true", help="exit 1 on any false positive or false negative")
    trig.set_defaults(func=cmd_trigger)

    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        _out(f"CONFIG ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
