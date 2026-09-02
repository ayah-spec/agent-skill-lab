# Writing an eval suite that measures the right thing

Crucible's numbers are only as good as the tasks you give it. The tool can prove
a skill changed an outcome; it cannot know whether that outcome represents how
the skill is actually used. That part is on you, and no framework can fully
automate it. This is the honest limit of the whole approach — so treat suite
design as the real work.

`crucible test --dry-run` catches one failure mode (assertions that already pass
on the untouched fixture, proving nothing). Everything below it cannot.

## The trap: optimizing the skill to the eval, not the job

If you iterate skill → benchmark → skill → benchmark against the same tasks, you
will eventually raise the number without improving the skill — you will have
fit the skill to its own test. Guard against it:

- Split tasks into `development` and `holdout` groups in `evals.yaml`. Iterate on
  development; only ever *check* on holdout. If the effect is real it survives the
  holdout; if it was overfitting it won't.
- Keep the holdout genuinely unseen. Do not read its failures and tweak the skill
  in response — the moment you do, it stops being a holdout.

```yaml
groups:
  development: [task-001, task-002, task-003]
  holdout: [task-004, task-005]
```

```bash
crucible test my-skill --group development   # iterate here
crucible test my-skill --group holdout       # the honest check
```

## What makes a task representative

- **Derived from real use, not invented for the skill.** The best tasks are ones
  you actually hit: a bug you fixed, a review comment you kept making, a thing the
  agent got wrong. Invented tasks tend to test what the skill already says.
- **Assertions that check the outcome, not the path.** Prefer "the tests pass and
  the query is parameterized" over "the file contains this exact line." A skill
  that helps should survive a solution shaped differently from the one you
  imagined.
- **Mix an outcome check with a manner check.** One command assertion (did it
  work) plus one content/state assertion (did it do it the right way). Either
  alone is gameable or brittle — this is why the examples always pair them.
- **Include a guard.** `file_unchanged: tests/...` stops the agent from passing by
  editing the test. `file_absent` / negative `file_contains` state a constraint
  that must keep holding.

## Turn every real failure into a permanent task

When a skill misbehaves in real use, add that case to the suite before you fix
it. Over time the suite becomes a regression corpus of things that actually went
wrong — far more representative than tasks written up front. This is the single
highest-leverage habit for keeping a suite honest.

## Right-size N before you spend

`crucible test --estimate` prints a power-vs-cost table: at each N, the smallest
task-success effect it could ever call conclusive, and what it will cost. N=5 can
only detect near-total effects (≥80pp even in the best case); N=10 gets you to
~50pp; ~20 to ~25pp. If you expect a moderate effect, a cheap small-N run will
come back "inconclusive" no matter how real the effect is — spend for the N the
effect size needs, or accept that the answer is "not proven yet."

## What this does not measure

- Whether the task matters to anyone (only you know that).
- Semantic quality — is the explanation clearer, the design better? Deterministic
  assertions do not see it. That is a deliberate boundary, not an oversight.
- Behavior on paraphrased, ambiguous, or adversarial prompts, unless you add such
  tasks yourself.

A high score on a narrow or unrepresentative suite is a confident, meaningless
number. The statistics are honest; make the tasks honest too.
