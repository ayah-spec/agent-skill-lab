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
    _git(workdir, "config", "user.email", "lab@agent-skill.local")
    _git(workdir, "config", "user.name", "agent-skill-lab")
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
    cmd.extend(agent.extra_args)
    return cmd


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


def dry_run(suite: Suite) -> dict[str, list[asserts.AssertionResult]]:
    """Run every task's assertions against the untouched fixture.

    Any assertion that already passes here proves nothing about the agent - it
    would pass even if the agent did nothing at all.
    """
    out: dict[str, list[asserts.AssertionResult]] = {}
    workroot = Path(tempfile.mkdtemp(prefix="agent-skill-dry-"))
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

    workroot = Path(tempfile.mkdtemp(prefix="agent-skill-"))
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
