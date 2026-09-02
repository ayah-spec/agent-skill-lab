"""`crucible init` - creates a skill plus a runnable eval suite skeleton.

The generated files carry a REPLACE-ME sentinel: `validate` fails while it is
still there, so nobody benchmarks a skill against a placeholder eval and
mistakes the resulting number for evidence.
"""

from __future__ import annotations

from pathlib import Path

SKILL_MD = """---
name: {name}
description: REPLACE-ME - one sentence on what this skill does and when an agent should reach for it.
---

# {title}

REPLACE-ME: the actual instructions the agent should follow.

## When to use

## Steps

## Examples
"""

EVALS_YAML = """# Eval suite configuration.
version: 1

agent:
  provider: claude-code
  # Pin a full model id (e.g. claude-sonnet-4-5-20250929) before you trust any
  # number here. Aliases like "sonnet" move between releases, which silently
  # invalidates every comparison against an older run.
  model: sonnet
  timeout_seconds: 600
  setting_sources: project
  # "default" keeps Claude Code's bundled skills (they appear in both conditions
  # and cancel out). "bare" runs with --bare for a clean-room baseline with no
  # bundled skills; requires ANTHROPIC_API_KEY.
  isolation: default

run:
  # Runs per condition, per task. Below 5 the numbers are noise; 10+ before you
  # claim anything.
  repeats: 5
  parallel: 2

# Optional held-out groups. Iterate the skill against `development`, then
# confirm the effect survives on `holdout` — a set you never tuned against —
# with `crucible test --group holdout`. Guards against overfitting the skill to
# its own eval suite.
# groups:
#   development: [task-001, task-002]
#   holdout: [task-003]
"""

TASK_YAML = """id: task-001
name: REPLACE-ME - short name for this task

# The exact prompt handed to the agent, identical in both conditions.
prompt: |
  REPLACE-ME: a real task this skill is supposed to help with.

# Starting files for the agent, copied fresh into a temp workspace per run.
fixture: fixtures/task-001

# Deterministic checks. Mix at least one command assertion with one
# content/state assertion: a single check is either easy to satisfy by accident
# or fails on solutions that are correct but shaped differently.
assertions:
  - type: command
    run: "echo REPLACE-ME-with-a-real-test-command"
    expect_exit: 0

  - type: file_contains
    path: REPLACE-ME-some-file.txt
    pattern: "REPLACE-ME-expected-content"
"""

TRIGGERS_YAML = """# Trigger cases for `crucible trigger`: does the skill fire when it should,
# and stay quiet otherwise? Each case is one real agent run; detection is
# deterministic (the Skill tool either appeared in the stream or it did not).
cases:
  - id: should-fire
    prompt: "REPLACE-ME: a prompt where this skill clearly SHOULD be used."
    should_trigger: true

  - id: quiet-unrelated
    prompt: "REPLACE-ME: an unrelated prompt where it should NOT fire."
    should_trigger: false
"""

FIXTURE_README = """Starting state for task-001.

Every file here is copied into a throwaway git repo before the agent runs, so
the agent can edit freely and `file_changed` / `file_unchanged` assertions work.

Keep it small: only the files the task and its assertions actually need.
"""

GITIGNORE = """# Benchmark output. Commit runs/ if you want reviewable history;
# ignore it if runs are noisy or expensive.
.crucible/runs/
"""


def _write(path: Path, content: str, *, force: bool) -> str:
    if path.exists() and not force:
        return f"  skip    {path}  (exists)"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"  create  {path}"


def init_skill(target: Path, *, force: bool = False) -> list[str]:
    target = Path(target).resolve()
    name = target.name
    title = name.replace("-", " ").replace("_", " ").title()

    return [
        _write(target / "SKILL.md", SKILL_MD.format(name=name, title=title), force=force),
        _write(target / "evals" / "evals.yaml", EVALS_YAML, force=force),
        _write(target / "evals" / "task-001.yaml", TASK_YAML, force=force),
        _write(target / "evals" / "triggers.yaml", TRIGGERS_YAML, force=force),
        _write(target / "evals" / "fixtures" / "task-001" / "README.md", FIXTURE_README, force=force),
        _write(target / ".gitignore", GITIGNORE, force=force),
    ]
