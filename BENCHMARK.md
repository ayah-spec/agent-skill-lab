# Benchmark results

Real runs against a live Claude Code agent. These are the actual numbers this
tool produced — including the ones that show **no effect**. A benchmark you can
only pass is not a benchmark.

## How to reproduce

```bash
pip install agent-skill-lab
git clone https://github.com/ayah-spec/agent-skill-lab
cd agent-skill-lab
agent-skill test examples/error-handling -n 10
agent-skill test examples/negative-control -n 5
```

Each run copies the task fixture into a throwaway git repo, runs the agent once
without the skill and once with it installed to `.claude/skills/`, then checks
the result with deterministic assertions. Raw per-run records for every number
below are committed under each skill's `.agent-skill/runs/`.

## Conditions

| | |
|---|---|
| Agent / harness | Claude Code CLI, version 2.1.251 |
| Model | `claude-sonnet-4-5-20250929` (pinned) |
| OS | Windows |
| Python | 3.11.9 |
| Repeats (N) | per-condition, stated per row |
| Success test | Fisher exact on per-run outcomes, conclusive at p < 0.05 |
| Date | 2026-08-31 |

Numbers are model-, harness-, task-, and environment-dependent. The correct
reading of a row is *"on this eval suite, under this model and this Claude Code
version, the skill did X"* — not *"this skill makes the AI X% better"*.

## Task success

| Skill | N | Without | With | Δ | p-value | Verdict |
|---|---|---|---|---|---|---|
| error-handling | 5 | 0% | 40% | +40pp | 0.444 | inconclusive |
| **error-handling** | **10** | **0%** | **50%** | **+50pp** | **0.033** | **improvement** |
| sql-parameterization | 5 | 100% | 100% | 0pp | 1.000 | no effect |
| type-hints | 5 | 40% | 80% | +40pp | 0.524 | inconclusive |
| type-hints | 10 | 20% | 60% | +40pp | 0.170 | inconclusive |
| negative-control | 5 | 100% | 100% | 0pp | 1.000 | no effect (expected) |

## What these results actually say

**error-handling is the headline — and it is a lesson about sample size, not
just a win.** At N=5 the skill looked like a +40pp improvement, but Fisher's
exact test returned p=0.444: with five runs, 0/5 vs 2/5 is well within chance.
Only at N=10 (0/10 vs 5/10, p=0.033) did the effect cross into conclusive
territory. A tool that reported the N=5 point estimate as fact would have
published a "+40%" number that its own statistics did not support. This is the
single clearest demonstration of why the tool repeats runs and tests
significance instead of subtracting two scores.

**sql-parameterization shows no effect, honestly.** The baseline agent already
wrote parameterized queries and passed every assertion (1.00 → 1.00), so there
was nothing for the skill to add on this task. That is a true negative, not a
tuning failure — reported as-is.

**negative-control behaves exactly as a control should.** Its skill only changes
docstring wording, so it cannot affect whether the tests pass, and it didn't
(100% → 100%, p=1.000). Notably it *raised* token use (184k → 207k) and wall
time (61s → 92s): an irrelevant skill is not free, it is overhead. An instrument
that reported an improvement here would be untrustworthy everywhere.

**type-hints stays unproven even at N=10.** At N=5 it looked like +40pp
(p=0.524); at N=10 it was still +40pp but p=0.170 — and the baseline itself moved
(40% → 20%), which is exactly the run-to-run wobble that makes a single small
sample untrustworthy. Doubling the runs did not manufacture significance, and the
tool did not pretend otherwise. An honest "we cannot tell yet, spend more runs or
accept the uncertainty" is the correct scientific output here.

## Efficiency (with vs without, N shown above)

| Skill | Tokens | Wall time | Cost/run |
|---|---|---|---|
| error-handling (N=10) | 178k → 193k | 35s → 38s | $0.145 → $0.154 |
| sql-parameterization | 179k → 193k | 38s → 42s | $0.145 → $0.151 |
| type-hints | 260k → 258k | 70s → 61s | $0.185 → $0.178 |
| negative-control | 184k → 207k | 61s → 92s | $0.147 → $0.159 |

None of the token/time deltas here are statistically conclusive at these sample
sizes; they are reported for transparency, not as claims. (Token counts are
dominated by cheap cache reads, so per-run cost is the more meaningful figure.)

## Trigger evaluation — and an honest surprise

`agent-skill trigger` detects whether the agent invoked the **`Skill` tool** for
a skill. Run against these three convention skills, the result was the same each
time:

| Skill | Should-fire cases | Fired (Skill tool) | Quiet cases correct |
|---|---|---|---|
| error-handling | 2 | 0 | 2 / 2 |
| sql-parameterization | 2 | 0 | 2 / 2 |
| type-hints | 2 | 0 | 2 / 2 |

Taken alone that reads like "the skills never trigger". But the A/B section
proves error-handling **does** change behaviour (N=10, p=0.033). Both are true,
and reconciling them is the real finding:

**Capturing one such run's event stream shows why.** Given "Add error handling to
src/calc.py", sonnet-4-5 in headless mode used `Read` and `Edit` and finished the
task directly — it never called the `Skill` tool. The skill still shaped the
result (the with-skill condition followed the `code=` convention more often),
because Claude Code surfaces a simple convention skill by putting it in context,
not by making the model formally invoke it.

So explicit `Skill`-tool invocation is a **lower bound on influence, not a measure
of it.** Trigger evaluation is meaningful for skills *designed to be invoked* (a
multi-step procedure the model calls on demand — a canary skill with a unique
output was detected correctly in testing), and near-zero for convention skills
that work by being in context — even when, as here, they measurably help. The
true-negative side still holds: none of the skills fired on unrelated prompts
(math, docstring questions), so there were no false positives.

This is the kind of thing a benchmark exists to surface. The honest headline is
not "trigger recall is 0%" — it is "for these skills, influence and explicit
invocation are different things, and only the A/B test measures influence."

