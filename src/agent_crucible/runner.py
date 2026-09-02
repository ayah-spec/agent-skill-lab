"""Executes one task under both conditions and collects deterministic results.

Isolation model: every run gets a fresh copy of the task fixture in a temp
directory, initialised as a git repo. Git is what makes `file_changed` /
`file_unchanged` assertions possible, and a throwaway copy means a run can never
touch the user's real files.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import assertions as asserts
from .config import SKILL_COPY_EXCLUDE, AgentConfig, Skill, Suite, Task


class AgentError(Exception):
    """The agent could not be run at all (auth, missing binary, bad flags)."""


@dataclass
class RunResult:
    task_id: str
    with_skill: bool
    repeat: int
    success: bool
    assertion_score: float
    tokens: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int
    num_turns: int
    agent_error: str | None = None
    assertion_details: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _force_remove(path: Path) -> None:
    """Delete a workspace, working around read-only files in .git on Windows."""
    if not path.exists():
        return

    def retry(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):  # onerror is deprecated from 3.12
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def _copy_skill(skill: Skill, dest_root: Path) -> None:
    """Copy the skill into <workdir>/.claude/skills/<name>/, minus the evals."""
    dest = dest_root / ".claude" / "skills" / skill.name
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        skill.dir,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(*SKILL_COPY_EXCLUDE),
    )


def _git(workdir: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def prepare_workspace(task: Task, workdir: Path) -> None:
    """Materialise a pristine copy of the fixture and snapshot it in git."""
    workdir.mkdir(parents=True, exist_ok=True)
    if task.fixture and task.fixture.is_dir():
        shutil.copytree(task.fixture, workdir, dirs_exist_ok=True)

    _git(workdir, "init", "-q")
    _git(workdir, "config", "user.email", "lab@crucible.local")
    _git(workdir, "config", "user.name", "agent-crucible")
    _git(workdir, "add", "-A")
    _git(workdir, "commit", "-q", "-m", "fixture", "--allow-empty")


def resolve_agent_binary(name: str = "claude") -> str:
    """Resolve the agent executable the way the user's shell would.

    Windows CreateProcess only ever appends `.exe` to a bare name, so passing
    "claude" silently misses the `claude.cmd` shim that npm installs - and may
    pick up an unrelated claude.exe further along PATH. shutil.which honours
    PATHEXT, so it finds the same binary the user sees.
    """
    return shutil.which(name) or name


def build_command(prompt: str, agent: AgentConfig) -> list[str]:
    cmd = [
        resolve_agent_binary(),
        "-p",
        prompt,
        "--output-format",
        "json",
        "--model",
        agent.model,
        "--setting-sources",
        agent.setting_sources,
        "--dangerously-skip-permissions",
    ]
    if agent.is_bare:
        # Clean-room baseline: no bundled/plugin skills, no CLAUDE.md discovery.
        # The skill under test is still injected as a project skill in the
        # with-skill workspace, and resolves the same way in bare mode.
        cmd.append("--bare")
    cmd.extend(agent.extra_args)
    return cmd


def build_trigger_command(prompt: str, agent: AgentConfig) -> list[str]:
    """Like build_command but streams events, so skill invocation is observable.

    `--output-format json` reports only the final answer; whether the agent
    reached for a skill shows up only in the event stream.
    """
    cmd = [
        resolve_agent_binary(),
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        agent.model,
        "--setting-sources",
        agent.setting_sources,
        "--dangerously-skip-permissions",
    ]
    if agent.is_bare:
        cmd.append("--bare")
    cmd.extend(agent.extra_args)
    return cmd


def detect_skill_invocation(stream_text: str, skill_name: str) -> bool:
    """True if the agent invoked the Skill tool for `skill_name` in the stream.

    A skill invocation is an assistant `tool_use` block with name "Skill" and
    input.skill == the skill. This is the deterministic signal the whole trigger
    evaluation rests on — no LLM judging whether the skill "was probably used".
    """
    for line in stream_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") != "assistant":
            continue
        for block in event.get("message", {}).get("content", []):
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") == "Skill":
                if (block.get("input") or {}).get("skill") == skill_name:
                    return True
    return False


def invoke_for_trigger(prompt: str, workdir: Path, agent: AgentConfig, skill_name: str) -> bool:
    """Run one prompt with the skill available; report whether it was invoked."""
    try:
        proc = subprocess.run(
            build_trigger_command(prompt, agent),
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=agent.timeout_seconds,
        )
    except FileNotFoundError as exc:
        raise AgentError("`claude` CLI not found on PATH") from exc
    except subprocess.TimeoutExpired:
        return False
    stream = proc.stdout or ""
    if not stream.strip():
        raise AgentError("agent produced no stream output. stderr: " + (proc.stderr or "").strip()[:300])
    return detect_skill_invocation(stream, skill_name)


def check_agent_ready(agent: AgentConfig) -> str | None:
    """Return a human-readable reason the agent cannot run, or None if it can."""
    if agent.is_bare and not (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        return (
            "isolation: bare requires ANTHROPIC_API_KEY (bare mode never reads "
            "your OAuth login). Set the key, or use isolation: default."
        )
    return None


def _parse_agent_json(stdout: str) -> dict:
    stdout = stdout.strip()
    if not stdout:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        pass
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {}


def invoke_agent(prompt: str, workdir: Path, agent: AgentConfig) -> tuple[dict, int]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            build_command(prompt, agent),
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=agent.timeout_seconds,
        )
    except FileNotFoundError as exc:
        raise AgentError("`claude` CLI not found on PATH") from exc
    except subprocess.TimeoutExpired:
        return {"is_error": True, "result": f"timed out after {agent.timeout_seconds}s"}, int(
            agent.timeout_seconds * 1000
        )

    wall_ms = int((time.monotonic() - started) * 1000)
    payload = _parse_agent_json(proc.stdout)
    if not payload:
        raise AgentError(
            "could not parse agent output as JSON. stderr: " + (proc.stderr or "").strip()[:400]
        )
    return payload, wall_ms


def _usage_totals(payload: dict) -> tuple[int, int, int]:
    usage = payload.get("usage") or {}
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    cached = int(usage.get("cache_creation_input_tokens") or 0) + int(
        usage.get("cache_read_input_tokens") or 0
    )
    return inp, out, inp + out + cached


def execute_run(
    task: Task,
    skill: Skill,
    agent: AgentConfig,
    *,
    with_skill: bool,
    repeat: int,
    workroot: Path,
    keep_workspace: bool = False,
) -> RunResult:
    label = "with" if with_skill else "without"
    workdir = workroot / f"{task.id}--{label}--{repeat}"
    prepare_workspace(task, workdir)
    if with_skill:
        _copy_skill(skill, workdir)

    try:
        payload, wall_ms = invoke_agent(task.prompt, workdir, agent)
        agent_error = None
        if payload.get("is_error"):
            agent_error = str(payload.get("result") or "agent reported an error")
            terminal = str(payload.get("terminal_reason") or "")
            if terminal in {"api_error", "auth_error"} or "authenticate" in agent_error.lower():
                raise AgentError(agent_error)

        inp, out, total = _usage_totals(payload)
        results = asserts.run_all(task.assertions, workdir)

        return RunResult(
            task_id=task.id,
            with_skill=with_skill,
            repeat=repeat,
            success=asserts.succeeded(results),
            assertion_score=asserts.score(results),
            tokens=total,
            input_tokens=inp,
            output_tokens=out,
            cost_usd=float(payload.get("total_cost_usd") or 0.0),
            duration_ms=int(payload.get("duration_ms") or wall_ms),
            num_turns=int(payload.get("num_turns") or 0),
            agent_error=agent_error,
            assertion_details=[
                {"label": r.label, "passed": r.passed, "detail": r.detail} for r in results
            ],
        )
    finally:
        if not keep_workspace:
            _force_remove(workdir)


def estimate(suite: Suite) -> dict:
    """Project cost and time before spending anything.

    Uses this skill's own recorded history when available, since token use is
    task-specific; otherwise falls back to a coarse per-run prior. Always a
    range, never a single number - the point is to prevent bill surprises, not
    to be precise.
    """
    from . import storage

    total_runs = len(suite.tasks) * suite.repeats * 2

    # Prefer this skill's own recorded per-run cost/time. Older history lines
    # predate those fields, so scan back for the most recent that has them.
    prior_cost_per_run = None
    prior_secs_per_run = None
    for entry in reversed(storage.load_history(suite.skill.dir)):
        if entry.get("cost_per_run") is not None:
            prior_cost_per_run = entry["cost_per_run"]
            prior_secs_per_run = entry.get("secs_per_run")
            break
    have_history = prior_cost_per_run is not None

    # With history, band tightly around the recorded mean; without it, a coarse
    # prior for one agentic coding turn (rarely free, rarely a few dollars).
    if have_history:
        low_cost = prior_cost_per_run * 0.7 * total_runs
        high_cost = prior_cost_per_run * 1.5 * total_runs
    else:
        low_cost = 0.05 * total_runs
        high_cost = 0.40 * total_runs

    concurrency = max(1, suite.parallel)
    per_run_secs = prior_secs_per_run or 60
    low_secs = per_run_secs * 0.6 * total_runs / concurrency
    high_secs = per_run_secs * 1.5 * total_runs / concurrency

    # Power vs cost: at each candidate N, what is the smallest task-success
    # effect this experiment could ever call conclusive, and what will it cost?
    # This is what actually decides N — a cheap N that can only detect a
    # near-total effect is a waste if you expect a moderate one.
    from .scoring import min_detectable_effect

    per_run_cost_low = (prior_cost_per_run * 0.7) if have_history else 0.05
    per_run_cost_high = (prior_cost_per_run * 1.5) if have_history else 0.40
    candidates = sorted({5, 10, 20, suite.repeats})
    power = []
    for n in candidates:
        runs = len(suite.tasks) * n * 2
        power.append({
            "n": n,
            "cost_low": per_run_cost_low * runs,
            "cost_high": per_run_cost_high * runs,
            "mde_pp": min_detectable_effect(n),  # None if N can prove nothing
        })

    # Recommend the cheapest N that can detect a moderate effect (<=40pp).
    recommended = next((p["n"] for p in power if p["mde_pp"] is not None and p["mde_pp"] <= 40), 20)

    return {
        "total_runs": total_runs,
        "have_history": have_history,
        "cost_low": low_cost,
        "cost_high": high_cost,
        "secs_low": low_secs,
        "secs_high": high_secs,
        "power": power,
        "recommended_n": recommended,
        "configured_n": suite.repeats,
    }


def dry_run(suite: Suite) -> dict[str, list[asserts.AssertionResult]]:
    """Run every task's assertions against the untouched fixture.

    Any assertion that already passes here proves nothing about the agent - it
    would pass even if the agent did nothing at all.
    """
    out: dict[str, list[asserts.AssertionResult]] = {}
    workroot = Path(tempfile.mkdtemp(prefix="crucible-dry-"))
    try:
        for task in suite.tasks:
            workdir = workroot / task.id
            prepare_workspace(task, workdir)
            out[task.id] = asserts.run_all(task.assertions, workdir)
    finally:
        _force_remove(workroot)
    return out


def run_suite(
    suite: Suite,
    *,
    on_event: Callable[[str], None] = lambda _msg: None,
    keep_workspace: bool = False,
) -> list[RunResult]:
    jobs = [
        (task, with_skill, repeat)
        for task in suite.tasks
        for repeat in range(1, suite.repeats + 1)
        for with_skill in (False, True)
    ]

    workroot = Path(tempfile.mkdtemp(prefix="crucible-"))
    results: list[RunResult] = []
    done = 0

    def work(job):
        task, with_skill, repeat = job
        return execute_run(
            task,
            suite.skill,
            suite.agent,
            with_skill=with_skill,
            repeat=repeat,
            workroot=workroot,
            keep_workspace=keep_workspace,
        )

    try:
        with ThreadPoolExecutor(max_workers=max(1, suite.parallel)) as pool:
            for result in pool.map(work, jobs):
                results.append(result)
                done += 1
                flag = "with   " if result.with_skill else "without"
                mark = "ok  " if result.success else "fail"
                on_event(
                    f"  [{done}/{len(jobs)}] {result.task_id} {flag} #{result.repeat} "
                    f"{mark} score={result.assertion_score:.2f} "
                    f"tokens={result.tokens} {result.duration_ms / 1000:.0f}s"
                )
    finally:
        if not keep_workspace:
            _force_remove(workroot)
        else:
            on_event(f"  workspaces kept at {workroot}")

    return results
