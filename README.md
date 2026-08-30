# Agent Skill Lab

Reproducible A/B testing for Agent Skills.

A `SKILL.md` is a prompt you ship to other people. This tool answers the only
question that matters about one: **does it actually make the agent better, or
does it just feel like it does?**

It runs the same task twice — once with a baseline agent, once with the skill
installed — repeats that N times, checks the results with deterministic
assertions, and reports the difference with a confidence interval attached.

```
                    Without       With
Task success            50%       100%
Assertion score        0.83       1.00
Tokens                8,700      7,100
Time                     55s        41s

IMPACT   (95% bootstrap CI on the delta)

  Task success        +50.0pp   [+20.0, +80.0]   p=0.033
~ Tokens              -23.0%    [-41.2%, +2.1%]

CONFIDENCE  MEDIUM  (N=5 per condition)
~ marks a delta not distinguishable from run-to-run noise.

PER TASK  (success rate)

task-001                  0%       100%
task-002                100%       100%
```

The per-task breakdown matters: an aggregate `+50pp` driven entirely by one
task is a different finding from one spread across all of them.

## Install

```bash
pip install -e .
```

Requires Python 3.10+, `git`, and an authenticated [Claude Code](https://claude.com/claude-code)
CLI on `PATH`. Verify the agent side works before benchmarking anything:

```bash
claude -p "reply with OK" --output-format json
```

If that returns `"Failed to authenticate"`, log in first — every run in this tool
shells out to that same command.

## Use

```bash
agent-skill init my-skill      # scaffold SKILL.md + evals/
agent-skill validate my-skill  # static checks, no tokens spent
agent-skill test my-skill      # the A/B benchmark
agent-skill report my-skill    # re-render the last run
```

### 1. Validate

Runs before every benchmark, and refuses to spend tokens on a broken suite.

```
  [ok]   SKILL.md exists
  [ok]   valid YAML frontmatter
  [ok]   frontmatter has 'name'
  [ok]   frontmatter has 'description'
  [ok]   referenced files exist (2/2)
  [ok]   [task-001] prompt is customised, not the scaffold placeholder
  [warn] model 'sonnet' is a pinned version (aliases drift between releases)
```

### 2. Write eval tasks

```yaml
id: task-001
name: Make calc errors typed

prompt: |
  The test suite in tests/ fails. Fix src/calc.py so every test passes.
  Do not modify anything under tests/.

fixture: fixtures/task-001

assertions:
  - type: command          # did it solve the task?
    run: "python -m pytest -q"
    expect_exit: 0

  - type: file_contains    # did it follow the convention the skill teaches?
    path: src/calc.py
    pattern: "raise CalcError\\([^)]*code="

  - type: file_unchanged   # anti-gaming: editing the tests does not count
    path: tests/test_calc.py
```

Assertion types: `command`, `file_exists`, `file_absent`, `file_contains`,
`file_changed`, `file_unchanged`.

Before burning tokens, check the suite can actually measure anything:

```bash
agent-skill test my-skill --dry-run
```

This runs the assertions against the untouched fixture. Anything that passes
there is flagged `[TRIVIAL]` — it would pass even if the agent did nothing.

### 3. Benchmark

```bash
agent-skill test my-skill -n 10
```

## How it works

Per run:

1. The task fixture is copied into a throwaway temp directory.
2. That directory is `git init`-ed and committed, which is what makes
   `file_changed` / `file_unchanged` assertions possible.
3. In the **with-skill** condition only, the skill is copied to
   `.claude/skills/<name>/` inside that workspace. The `evals/` directory is
   excluded — leaking it would hand the agent its own grading criteria.
4. `claude -p "<prompt>" --output-format json` runs with the workspace as cwd,
   with `--setting-sources project`. (Note: in practice this does not fully hide
   your personal `~/.claude` skills — see "Known gap" above. They appear in both
   conditions, so the delta stays attributable to the skill under test.)
5. Assertions run against the resulting workspace; tokens, cost and wall time
   come from the agent's own JSON result.
6. The workspace is deleted (`--keep-workspace` to inspect it).

Results land in `<skill>/.agent-skill/runs/*.json`, with one summary line per
invocation appended to `<skill>/.agent-skill/history.jsonl`.

## Design decisions worth knowing

**No LLM judge.** Scoring is deterministic: assertions pass or they don't. An
LLM grader adds a second noisy component on top of an already noisy agent, and
you can no longer tell which one moved. Quality rubrics are a later addition,
not the foundation.

**Every delta carries an uncertainty estimate.** Agent runs are
non-deterministic; the same prompt gives different token counts and sometimes
different outcomes. A single number invites false regression alarms. Anything
not separable from noise is printed with `~` and called inconclusive.

**Task success is judged by Fisher's exact test, not by the bootstrap.** This
was not the original design — it was forced by testing the tool against a
deliberately noisy stub agent with a weak 60%-vs-50% effect. The percentile
bootstrap called that a *conclusive regression* on the first attempt: five
Bernoulli samples per condition is exactly the regime where it is
anti-conservative. Fisher's exact test on the 2×2 outcome table has no such
problem at small N, and still detects a real effect at N=5 (0/5 vs 5/5 gives
p=0.008). Continuous metrics keep the bootstrap interval, at 95% to match the
same 0.05 threshold.

**Secondary metrics are not corrected for multiple comparisons.** Five metrics
per report at a 5% threshold means roughly one report in seven contains a
secondary claim that is not real. The report says so out loud when it makes one
below N=10, rather than letting you believe all five numbers equally.

**Confidence is labelled by sample size.** N<5 is `LOW` and says so in the
verdict. The tool will not pretend five runs are evidence — at N=1 it reports
the observed delta and then explicitly refuses to conclude from it.

**Pin your model.** `model: sonnet` is an alias that moves between releases. A
comparison against a run from last month is meaningless if the model changed
underneath it. `validate` warns about this.

**The baseline is not fully isolated.** `--setting-sources project` does not
hide your personal `~/.claude` skills from the agent; they appear in both
conditions. The delta stays attributable to the skill under test, but two people
running the same suite may not get the same absolute numbers.

**This is decision support, not an oracle.** `--strict` exists for CI, but
consider making the CI job a warning rather than a hard block, and gate it on
`SKILL.md` actually having changed — every invocation spends real tokens.
`N tasks × N repeats × 2 conditions` agent runs is not free the way a unit test
is free.

## Example

`examples/error-handling/` is a complete, runnable skill and suite:

```bash
agent-skill validate examples/error-handling
agent-skill test examples/error-handling --dry-run
agent-skill test examples/error-handling -n 5
```

It is built so the difference is visible: a baseline agent usually makes the
tests pass, but only the skilled agent follows the `code=` convention the third
assertion checks. That is the point of mixing assertion kinds — "tests pass" and
"did it the right way" are different questions.

## CI

`examples/ci/skill-eval.yml` is a GitHub Actions template. It triggers only when
`SKILL.md` or `evals/` changed, and posts the report as a PR comment instead of
failing the build.

## Validated against a live agent

Run end-to-end against the real `claude` CLI, not just a stub. Two things the
example run demonstrated, both worth internalising before you trust any number:

- **A lucky small sample lies, and the tool catches it.** At N=3 the example
  skill scored a clean 3/3 vs 0/3 — an apparent +100pp. At N=5 the same skill,
  same prompt, scored 1/5 (+20pp, p=1.000). The effect is real but weak and
  inconsistent; three runs happened to catch a good streak. A tool that reports
  one number would have published "+100% success". This one reported "not
  distinguishable from noise" and asked for more runs. That is the whole point.

- **Availability is not invocation.** A skill in `.claude/skills/` is *discovered*
  by the agent but only *used* when its description matches the task. The prompt
  "make the tests pass" did not trigger an error-handling skill; "add proper
  error handling following this project's conventions" did. Your eval prompt is
  a real variable — the same skill looks useless or useful depending on it.

Known gap found in the same run: `--setting-sources project` does **not** keep
your personal `~/.claude` skills out of the agent's view. They appear in both
conditions and cancel out of the delta, so the A/B stays valid, but the baseline
is not pristine and results are less portable between machines.

## Status

MVP: `init`, `validate`, `test`, `report`, Claude Code only.

Deliberately not built yet: LLM-as-judge quality scoring, a `regression`
command (the history file it needs is already being written), cross-agent
`benchmark`, and `audit` for skill security.

## License

MIT
