"""Deterministic checks run against the agent's workspace after a task.

Everything here is deliberately non-LLM: an assertion either passes or it does
not, and the same workspace always yields the same verdict.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Assertion

KNOWN_TYPES = {"command", "file_exists", "file_absent", "file_contains", "file_changed", "file_unchanged"}

# Guards state a constraint that already holds before the agent runs and must
# still hold afterwards ("don't touch the tests"). Unlike the other types they
# are expected to pass on a pristine fixture, so a dry run must not call them
# trivial.
GUARD_TYPES = {"file_unchanged", "file_absent"}


@dataclass
class AssertionResult:
    label: str
    passed: bool
    weight: float
    required: bool
    detail: str = ""
    kind: str = ""
    guard: bool = False

    @property
    def is_guard(self) -> bool:
        return self.guard


def _confine(workdir: Path, rel: str) -> Path | None:
    """Resolve `rel` inside `workdir`, refusing anything that escapes it.

    A task.yaml is authored by the skill author, not by whoever runs the
    benchmark. Without this, `path: ../../../.ssh/id_rsa` in a downloaded skill
    lets its assertions read host files (leaking one bit per pattern), and an
    absolute path escapes the sandbox entirely.
    """
    try:
        target = (workdir / rel).resolve()
        target.relative_to(workdir.resolve())
    except (ValueError, OSError):
        return None
    return target


def _git_changed(workdir: Path, rel: str) -> bool | None:
    """True/False if git can answer, None if the workspace is not a git repo."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--", rel],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return bool(proc.stdout.strip())


def check(assertion: Assertion, workdir: Path, *, timeout: int = 300) -> AssertionResult:
    spec = assertion.spec
    kind = assertion.type
    label = assertion.label()

    # A guard asserts that something stays absent: file_absent, file_unchanged,
    # or a file_contains looking for a bad pattern (expect: false). All of these
    # legitimately hold on the pristine fixture, so a dry run must not call them
    # trivial.
    is_guard = kind in GUARD_TYPES or (kind == "file_contains" and not spec.get("expect", True))

    def result(passed: bool, detail: str = "") -> AssertionResult:
        return AssertionResult(
            label, passed, assertion.weight, assertion.required, detail, kind, is_guard
        )

    if kind == "command":
        command = spec.get("run")
        if not command:
            return result(False, "assertion has no 'run' command")
        expected = int(spec.get("expect_exit", 0))
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=int(spec.get("timeout_seconds", timeout)),
            )
        except subprocess.TimeoutExpired:
            return result(False, "command timed out")
        except OSError as exc:
            return result(False, f"command failed to start: {exc}")
        tail = (proc.stdout + proc.stderr).strip().splitlines()
        detail = f"exit {proc.returncode} (expected {expected})"
        if proc.returncode != expected and tail:
            detail += " | " + tail[-1][:160]
        return result(proc.returncode == expected, detail)

    rel = spec.get("path")
    if not rel:
        return result(False, f"'{kind}' assertion has no 'path'")
    target = _confine(workdir, rel)
    if target is None:
        return result(False, f"path '{rel}' escapes the workspace and is refused")

    if kind == "file_exists":
        return result(target.is_file(), "" if target.is_file() else "file not found")

    if kind == "file_absent":
        return result(not target.exists(), "" if not target.exists() else "file still present")

    if kind == "file_contains":
        pattern = spec.get("pattern")
        if not pattern:
            return result(False, "file_contains needs a 'pattern'")
        if not target.is_file():
            return result(False, "file not found")
        text = target.read_text(encoding="utf-8", errors="replace")
        flags = 0 if spec.get("case_sensitive", True) else re.IGNORECASE
        found = re.search(str(pattern), text, flags) is not None
        want = bool(spec.get("expect", True))
        return result(found == want, "" if found == want else f"pattern {'not ' if want else ''}found")

    if kind in {"file_changed", "file_unchanged"}:
        # Use the path relative to workdir so git sees a repo-internal target;
        # `target` is already confined above.
        changed = _git_changed(workdir, target.relative_to(workdir.resolve()).as_posix())
        if changed is None:
            return result(False, "cannot inspect changes: workspace is not a git repo")
        want_changed = kind == "file_changed"
        ok = changed == want_changed
        return result(ok, "" if ok else ("file was modified" if want_changed is False else "file was not modified"))

    return result(False, f"unknown assertion type '{kind}'")


def run_all(assertions: list[Assertion], workdir: Path, *, timeout: int = 300) -> list[AssertionResult]:
    return [check(a, workdir, timeout=timeout) for a in assertions]


def score(results: list[AssertionResult]) -> float:
    """Weighted fraction of assertions that passed (0.0 - 1.0)."""
    total = sum(r.weight for r in results)
    if total <= 0:
        return 0.0
    return sum(r.weight for r in results if r.passed) / total


def succeeded(results: list[AssertionResult]) -> bool:
    """A task counts as solved only when every required assertion passed."""
    required = [r for r in results if r.required]
    if not required:
        return False
    return all(r.passed for r in required)
