"""Capture the moving parts a benchmark result depends on.

An agent benchmark is only reproducible if you record what it ran against: the
model, the agent CLI version, the OS, the Python runtime. Two people who compare
numbers without these are comparing different experiments and won't know it.
"""

from __future__ import annotations

import platform
import subprocess
import sys

from . import __version__
from .runner import resolve_agent_binary


def _agent_version() -> str:
    try:
        proc = subprocess.run(
            [resolve_agent_binary(), "--version"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return (proc.stdout or proc.stderr).strip() or "unknown"


def collect(*, model: str, repeats: int, skill_fingerprint: str, suite_fingerprint: str) -> dict:
    """A dict of everything needed to reproduce (or invalidate) a comparison."""
    return {
        "tool_version": __version__,
        "model": model,
        "agent": "claude-code",
        "agent_version": _agent_version(),
        "repeats_per_condition": repeats,
        "skill_fingerprint": skill_fingerprint,
        "suite_fingerprint": suite_fingerprint,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "os": platform.system(),
        "executable": sys.executable,
    }
