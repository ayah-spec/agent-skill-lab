"""Persistence of run records.

Records are plain JSON inside the skill directory so they version alongside the
skill itself; `history.jsonl` keeps the per-invocation summaries that a future
regression check reads to know what normal variance looks like.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from .runner import RunResult
from .scoring import Summary


def state_dir(skill_dir: Path) -> Path:
    return Path(skill_dir) / ".agent-skill"


def runs_dir(skill_dir: Path) -> Path:
    return state_dir(skill_dir) / "runs"


def history_path(skill_dir: Path) -> Path:
    return state_dir(skill_dir) / "history.jsonl"


def save_run(
    skill_dir: Path,
    *,
    skill_name: str,
    fingerprint: str,
    model: str,
    results: list[RunResult],
    summary: Summary,
    environment: dict | None = None,
) -> Path:
    target = runs_dir(skill_dir)
    target.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    record = {
        "timestamp": stamp,
        "skill": skill_name,
        "fingerprint": fingerprint,
        "model": model,
        "environment": environment or {},
        "summary": summary.to_dict(),
        "runs": [r.to_dict() for r in results],
    }

    path = target / f"{stamp}-{fingerprint}.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    # Mean cost/time per single run, across both conditions: what an estimate
    # actually needs (recorded cost beats guessing dollars from token counts,
    # which are dominated by cheap cache reads).
    cost_per_run = statistics.fmean([r.cost_usd for r in results]) if results else 0.0
    secs_per_run = statistics.fmean([r.duration_ms for r in results]) / 1000 if results else 0.0

    line = {
        "timestamp": stamp,
        "fingerprint": fingerprint,
        "model": model,
        "n_per_condition": summary.n_per_condition,
        "n_tasks": summary.n_tasks,
        "without_success": summary.without.get("success"),
        "with_success": summary.with_skill.get("success"),
        "without_tokens": summary.without.get("tokens"),
        "with_tokens": summary.with_skill.get("tokens"),
        "cost_per_run": cost_per_run,
        "secs_per_run": secs_per_run,
        "run_file": path.name,
    }
    with history_path(skill_dir).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")

    return path


def latest_run(skill_dir: Path) -> dict | None:
    target = runs_dir(skill_dir)
    if not target.is_dir():
        return None
    files = sorted(target.glob("*.json"))
    if not files:
        return None
    return json.loads(files[-1].read_text(encoding="utf-8"))


def load_history(skill_dir: Path) -> list[dict]:
    path = history_path(skill_dir)
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            entries.append(json.loads(line))
    return entries
