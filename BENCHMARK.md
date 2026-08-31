# Benchmark results

Real runs against a live agent, published as-is. Some skills helped, some did
nothing, one only cost tokens, and none reached statistical significance at this
sample size. That is the point: the numbers below are what the tool measured,
not what would look good.

## How this was run

| | |
|---|---|
| Tool | `agent-skill-lab` 0.3.0 |
| Agent | Claude Code `2.1.251` |
| Model | `claude-sonnet-4-5-20250929` (pinned) |
| Runtime | Python 3.11.9, Windows 10 |
| N | 5 runs per condition, per skill |
| Date | 2026-08-31 |
| Total cost | ≈ $8 across ~49 agent runs |

Every skill was tested identically: the same task prompt was given to a baseline
agent and to an agent with the skill installed at `.claude/skills/<name>/`,
five times each, in throwaway git workspaces. Deterministic assertions decided
success; the agent's own JSON reported tokens, time, and cost. No LLM judge.

Reproduce any row:

```bash
pip install agent-skill-lab
git clone https://github.com/ayah-spec/agent-skill-lab && cd agent-skill-lab
agent-skill test examples/type-hints -n 5      # A/B benchmark
agent-skill trigger examples/type-hints        # invocation precision/recall
```

Raw per-run records (every outcome, token count, and the environment block) are
committed under each skill's `.agent-skill/runs/`.

## A/B results (without → with skill)

Task success is judged by Fisher's exact test; other deltas by a 95% bootstrap
CI. **ns** = not significant (interval includes zero / p ≥ 0.05).

| Skill | Task success | Assertion score | Tokens | Verdict |
|---|---|---|---|---|
| error-handling | 0% → 40% (p=0.444, **ns**) | 0.67 → 0.80 (ns) | 193k → 193k (ns) | no conclusive effect |
| type-hints | 40% → 80% (p=0.524, **ns**) | 0.70 → 0.90 (ns) | 260k → 258k (ns) | no conclusive effect |
| sql-parameterization | 100% → 100% (p=1.000) | 1.00 → 1.00 | 179k → 193k (**+8.3%, conclusive**) | no benefit, costs tokens |
| negative-control | 100% → 100% (p=1.000) | 1.00 → 1.00 | 184k → 207k (**+12.7%, conclusive**) | no effect (by design) |

## Trigger results (does the skill fire when it should?)

One agent run per prompt; a trigger is a `Skill` tool-use event in the stream.

| Skill | Recall (should-fire that fired) | Precision | False positives | False negatives |
|---|---|---|---|---|
| error-handling | 0% (0/2) | n/a | 0 | 2 |
| sql-parameterization | 0% (0/2) | n/a | 0 | 2 |
| type-hints | 50% (1/2) | 100% | 0 | 1 |

## What the numbers actually say

**1. No skill produced a statistically conclusive improvement at N=5.** Two of
them (error-handling 0→40%, type-hints 40→80%) show a large, promising swing in
task success — but with five runs each, a swing that size is still inside what
chance produces (p ≈ 0.44–0.52). The honest read is *"suggestive, not proven;
re-run at N=10–15 to decide."* A tool that reported the point estimate alone
would have published a "+40 point improvement" headline that the data does not
support.

**2. The negative control behaved exactly as it must.** A skill that only rewords
docstrings moved task success and assertion score by **0.00** (p=1.000). The
instrument reads zero when the effect is zero — which is what makes its non-zero
readings worth anything.

**3. The only conclusive findings were costs, not benefits.** `sql-parameterization`
and `negative-control` both *conclusively* increased token usage (+8.3%, +12.7%).
`sql-parameterization` is the sharp case: the baseline agent **already** writes
parameterized queries (assertion score 1.00 without the skill), so the skill had
no room to help and simply added tokens. A benchmark that always "finds an
improvement" would be lying here.

**4. The skills were mostly never invoked — which may be why the effects are
weak.** Trigger evaluation found recall of 0–50%: on prompts where the skill
clearly *should* fire, the agent usually did not reach for it (false negatives,
zero false positives). Availability is not invocation. This is the most
actionable finding for a skill author: before tuning what a skill *says*, make
sure the agent *uses* it — an excellent skill that never triggers changes
nothing, and that is invisible to an A/B test that only looks at outcomes.

## Limitations

- **N=5 is a smoke test.** These results rule in *nothing* conclusively on the
  quality side. They are enough to show the method works and to surface the
  trigger problem; they are not enough to certify any of these skills.
- **One task per skill.** A single eval task is a narrow probe of a skill's
  value. Real adoption should use 8–15 tasks per skill.
- **Model-, harness-, and date-specific.** Run with Claude Code 2.1.251 and
  `claude-sonnet-4-5-20250929` on 2026-08-31. A newer model — which already
  parameterizes SQL unprompted — can erase a skill's benefit, as the
  `sql-parameterization` row shows. Re-run before trusting these numbers on a
  different setup.
