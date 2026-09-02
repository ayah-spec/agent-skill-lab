"""Loading and parsing of skills and eval suites."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)\Z", re.S)

# Directories inside a skill that must never be copied into the agent's
# workspace: the eval suite contains the assertions, and leaking them would let
# the agent optimise for the grader instead of the task.
SKILL_COPY_EXCLUDE = {"evals", ".crucible", ".git", "__pycache__"}

# A sentinel rather than a word like "TODO": eval prompts legitimately say
# things like "implement the TODO comments in src/", and flagging those would
# block real suites.
PLACEHOLDER_SENTINEL = "REPLACE-ME"


class ConfigError(Exception):
    """Raised when a skill or eval suite cannot be loaded."""


@dataclass
class Skill:
    dir: Path
    frontmatter: dict[str, Any]
    body: str
    raw: str

    @property
    def name(self) -> str:
        return str(self.frontmatter.get("name") or self.dir.name)

    @property
    def description(self) -> str:
        return str(self.frontmatter.get("description") or "")

    def fingerprint(self) -> str:
        """Content hash of SKILL.md plus every bundled resource file.

        Used to tell whether a recorded run still describes the current skill.
        """
        h = hashlib.sha256()
        for path in sorted(iter_skill_files(self.dir)):
            h.update(path.relative_to(self.dir).as_posix().encode())
            h.update(path.read_bytes())
        return h.hexdigest()[:16]


def iter_skill_files(skill_dir: Path):
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(skill_dir)
        if set(rel.parts) & SKILL_COPY_EXCLUDE:
            continue
        yield path


@dataclass
class Assertion:
    type: str
    weight: float = 1.0
    required: bool = True
    spec: dict[str, Any] = field(default_factory=dict)

    def label(self) -> str:
        if self.type == "command":
            return f"command: {self.spec.get('run', '')}"
        target = self.spec.get("path", "")
        extra = self.spec.get("pattern", "")
        return f"{self.type}: {target}" + (f" ~ /{extra}/" if extra else "")


@dataclass
class Task:
    id: str
    name: str
    prompt: str
    path: Path
    fixture: Path | None
    assertions: list[Assertion]


@dataclass
class AgentConfig:
    provider: str = "claude-code"
    model: str = "sonnet"
    timeout_seconds: int = 600
    setting_sources: str = "project"
    # "default": the agent keeps whatever skills the Claude Code install bundles
    #   (they appear in both conditions, so they cancel out of the delta).
    # "bare": run with --bare for a clean-room baseline with no bundled/plugin
    #   skills. Requires ANTHROPIC_API_KEY, since --bare never reads OAuth.
    isolation: str = "default"
    extra_args: list[str] = field(default_factory=list)

    @property
    def model_is_pinned(self) -> bool:
        # A pinned id looks like claude-sonnet-4-5-20250929; aliases are bare
        # words such as "sonnet" or "opus" and float across model releases.
        return bool(re.search(r"\d{6,}", self.model))

    @property
    def is_bare(self) -> bool:
        return self.isolation == "bare"


@dataclass
class Suite:
    skill: Skill
    evals_dir: Path
    agent: AgentConfig
    repeats: int
    parallel: int
    tasks: list[Task]
    groups: dict[str, list[str]] = field(default_factory=dict)

    @property
    def state_dir(self) -> Path:
        return self.skill.dir / ".crucible"

    def fingerprint(self) -> str:
        """Content hash of the eval suite: prompts, assertions, fixtures.

        Distinct from the skill fingerprint so a comparison knows when the
        *eval* changed even though the skill did not — rewording a prompt can
        flip a result without touching SKILL.md.
        """
        h = hashlib.sha256()
        for task in sorted(self.tasks, key=lambda t: t.id):
            h.update(task.path.read_bytes())
            if task.fixture and task.fixture.is_dir():
                for f in sorted(task.fixture.rglob("*")):
                    if f.is_file():
                        h.update(f.relative_to(task.fixture).as_posix().encode())
                        h.update(f.read_bytes())
        return h.hexdigest()[:16]


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    match = FRONTMATTER_RE.match(raw.lstrip("﻿"))
    if not match:
        return {}, raw
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("frontmatter must be a YAML mapping")
    return data, match.group(2)


def load_skill(skill_dir: Path) -> Skill:
    skill_dir = skill_dir.resolve()
    md = skill_dir / "SKILL.md"
    if not md.is_file():
        raise ConfigError(f"no SKILL.md in {skill_dir}")
    raw = md.read_text(encoding="utf-8")
    frontmatter, body = parse_frontmatter(raw)
    return Skill(dir=skill_dir, frontmatter=frontmatter, body=body, raw=raw)


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: expected a YAML mapping at the top level")
    return data


def load_task(path: Path, evals_dir: Path) -> Task:
    data = _load_yaml(path)
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        raise ConfigError(f"{path.name}: missing 'prompt'")

    fixture = None
    if data.get("fixture"):
        fixture = (evals_dir / str(data["fixture"])).resolve()

    assertions = []
    for index, item in enumerate(data.get("assertions") or []):
        if not isinstance(item, dict):
            raise ConfigError(f"{path.name}: assertion #{index + 1} must be a mapping")
        kind = item.get("type")
        if not kind:
            raise ConfigError(f"{path.name}: assertion #{index + 1} has no 'type'")
        assertions.append(
            Assertion(
                type=str(kind),
                weight=float(item.get("weight", 1.0)),
                required=bool(item.get("required", True)),
                spec=item,
            )
        )

    return Task(
        id=str(data.get("id") or path.stem),
        name=str(data.get("name") or path.stem),
        prompt=prompt,
        path=path,
        fixture=fixture,
        assertions=assertions,
    )


def load_suite(
    skill_dir: Path,
    *,
    repeats: int | None = None,
    model: str | None = None,
    only_tasks: list[str] | None = None,
    group: str | None = None,
) -> Suite:
    skill = load_skill(skill_dir)
    evals_dir = skill.dir / "evals"
    if not evals_dir.is_dir():
        raise ConfigError(
            f"no evals/ directory in {skill.dir}. Run `crucible init` to scaffold one."
        )

    config_path = evals_dir / "evals.yaml"
    config = _load_yaml(config_path) if config_path.is_file() else {}

    agent_cfg = config.get("agent") or {}
    agent = AgentConfig(
        provider=str(agent_cfg.get("provider", "claude-code")),
        model=str(model or agent_cfg.get("model", "sonnet")),
        timeout_seconds=int(agent_cfg.get("timeout_seconds", 600)),
        setting_sources=str(agent_cfg.get("setting_sources", "project")),
        isolation=str(agent_cfg.get("isolation", "default")),
        extra_args=list(agent_cfg.get("extra_args") or []),
    )

    run_cfg = config.get("run") or {}
    listed = config.get("tasks")
    if listed:
        task_paths = [evals_dir / str(name) for name in listed]
    else:
        task_paths = sorted(evals_dir.glob("task-*.yaml"))

    missing = [p for p in task_paths if not p.is_file()]
    if missing:
        raise ConfigError("task file not found: " + ", ".join(p.name for p in missing))

    tasks = [load_task(p, evals_dir) for p in task_paths]

    # Held-out groups: `groups: {development: [task-001], holdout: [task-002]}`.
    # Iterate a skill on the development group, then confirm the effect survives
    # on the holdout group it was never tuned against.
    groups = {str(k): [str(x) for x in (v or [])] for k, v in (config.get("groups") or {}).items()}
    if group:
        if group not in groups:
            raise ConfigError(
                f"unknown group '{group}'. Defined groups: "
                + (", ".join(sorted(groups)) or "(none)")
            )
        only_tasks = groups[group]

    if only_tasks:
        wanted = set(only_tasks)
        tasks = [t for t in tasks if t.id in wanted]
        unknown = wanted - {t.id for t in tasks}
        if unknown:
            raise ConfigError("unknown task id: " + ", ".join(sorted(unknown)))
    if not tasks:
        raise ConfigError(f"no task-*.yaml files found in {evals_dir}")

    return Suite(
        skill=skill,
        evals_dir=evals_dir,
        agent=agent,
        repeats=int(repeats or run_cfg.get("repeats", 5)),
        parallel=int(run_cfg.get("parallel", 2)),
        tasks=tasks,
        groups=groups,
    )


def looks_like_placeholder(text: str) -> bool:
    return PLACEHOLDER_SENTINEL in text.upper()
