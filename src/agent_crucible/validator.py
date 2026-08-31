"""Static checks on a skill and its eval suite, run before any agent is spawned."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .assertions import KNOWN_TYPES
from .config import ConfigError, Suite, load_skill, load_suite, looks_like_placeholder

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,5})`")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")


@dataclass
class Check:
    ok: bool
    message: str
    level: str = "error"  # error | warn


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, ok: bool, message: str, level: str = "error") -> None:
        self.checks.append(Check(ok, message, level))

    @property
    def errors(self) -> list[Check]:
        return [c for c in self.checks if not c.ok and c.level == "error"]

    @property
    def warnings(self) -> list[Check]:
        return [c for c in self.checks if not c.ok and c.level == "warn"]

    @property
    def passed(self) -> bool:
        return not self.errors


def _clean(matches: list[str]) -> list[str]:
    found: list[str] = []
    for match in matches:
        ref = match.strip().split("#", 1)[0].strip()
        if not ref or ref.startswith(SKIP_PREFIXES) or ref.startswith("/"):
            continue
        if re.match(r"^[a-zA-Z]:[\\/]", ref):  # absolute Windows path
            continue
        if ref not in found:
            found.append(ref)
    return found


def linked_paths(body: str) -> list[str]:
    """Markdown links - a strong signal that the file ships with the skill."""
    return _clean(MD_LINK_RE.findall(body))


def mentioned_paths(body: str) -> list[str]:
    """Paths in backticks. Weak signal: a skill saying "edit `src/app.py`" is
    talking about the user's codebase, not about a bundled resource, so a miss
    here is a warning rather than an error."""
    linked = set(linked_paths(body))
    return [ref for ref in _clean(BACKTICK_PATH_RE.findall(body)) if ref not in linked]


def referenced_paths(body: str) -> list[str]:
    return linked_paths(body) + mentioned_paths(body)


def validate_skill(skill_dir: Path, report: Report | None = None) -> Report:
    report = report or Report()
    skill_dir = Path(skill_dir)

    if not skill_dir.is_dir():
        report.add(False, f"directory not found: {skill_dir}")
        return report
    report.add(True, f"directory valid: {skill_dir}")

    try:
        skill = load_skill(skill_dir)
    except ConfigError as exc:
        report.add(False, str(exc))
        return report

    report.add(True, "SKILL.md exists")
    report.add(bool(skill.frontmatter), "valid YAML frontmatter")

    name = skill.frontmatter.get("name")
    report.add(bool(name), "frontmatter has 'name'")
    if name:
        report.add(
            bool(NAME_RE.match(str(name))),
            f"name '{name}' is lowercase-hyphenated",
            level="warn",
        )
        report.add(
            str(name) == skill_dir.name,
            f"name '{name}' matches directory name '{skill_dir.name}'",
            level="warn",
        )

    description = str(skill.frontmatter.get("description") or "")
    report.add(bool(description.strip()), "frontmatter has 'description'")
    if description:
        report.add(
            len(description) <= 1024,
            f"description length {len(description)} <= 1024 chars",
            level="warn",
        )
        report.add(
            not looks_like_placeholder(description),
            "description is not placeholder text",
        )

    body_len = len(skill.body.strip())
    report.add(body_len > 0, "SKILL.md has body content")

    linked = linked_paths(skill.body)
    missing_links = [r for r in linked if not (skill_dir / r).exists()]
    if linked:
        report.add(
            not missing_links,
            f"linked files exist ({len(linked) - len(missing_links)}/{len(linked)})",
        )
        for ref in missing_links:
            report.add(False, f"linked file missing: {ref}")
    else:
        report.add(True, "no linked resource files to check")

    for ref in mentioned_paths(skill.body):
        if not (skill_dir / ref).exists():
            report.add(
                False,
                f"path `{ref}` mentioned in the body is not bundled with the skill "
                "(fine if it refers to the user's project)",
                level="warn",
            )

    return report


def validate_suite(suite: Suite, report: Report | None = None) -> Report:
    report = report or Report()

    report.add(True, f"eval suite found: {len(suite.tasks)} task(s)")

    command_tasks = [t.id for t in suite.tasks if any(a.type == "command" for a in t.assertions)]
    if command_tasks:
        report.add(
            False,
            "command assertions run on the HOST, not in a container. Read this "
            f"suite's assertions before testing a skill you did not write "
            f"({', '.join(command_tasks)} contain command assertions).",
            level="warn",
        )
    report.add(
        suite.agent.model_is_pinned,
        f"model '{suite.agent.model}' is a pinned version (aliases drift between releases)",
        level="warn",
    )
    report.add(
        suite.repeats >= 5,
        f"repeats={suite.repeats} (>=5 recommended; below that the result is noise)",
        level="warn",
    )

    for task in suite.tasks:
        prefix = f"[{task.id}]"

        report.add(
            not looks_like_placeholder(task.prompt),
            f"{prefix} prompt is customised, not the scaffold placeholder",
        )
        report.add(bool(task.assertions), f"{prefix} has at least one assertion")

        unknown = {a.type for a in task.assertions} - KNOWN_TYPES
        report.add(not unknown, f"{prefix} assertion types are known" + (f": unknown {sorted(unknown)}" if unknown else ""))

        kinds = {a.type for a in task.assertions}
        mixed = bool(kinds & {"command"}) and bool(kinds - {"command"})
        report.add(
            mixed,
            f"{prefix} mixes a command assertion with a content/state assertion "
            "(a single check is easy to game or to fail spuriously)",
            level="warn",
        )

        if task.fixture is not None:
            report.add(task.fixture.is_dir(), f"{prefix} fixture exists: {task.fixture.name}")

        for assertion in task.assertions:
            if assertion.type == "command" and not assertion.spec.get("run"):
                report.add(False, f"{prefix} command assertion has no 'run'")
            if assertion.type in {"file_exists", "file_absent", "file_contains", "file_changed", "file_unchanged"}:
                if not assertion.spec.get("path"):
                    report.add(False, f"{prefix} {assertion.type} assertion has no 'path'")

    return report


def validate(skill_dir: Path, *, include_suite: bool = True) -> Report:
    report = validate_skill(skill_dir)
    if not include_suite or not report.passed:
        return report
    try:
        suite = load_suite(skill_dir)
    except ConfigError as exc:
        report.add(False, str(exc), level="warn")
        return report
    return validate_suite(suite, report)
