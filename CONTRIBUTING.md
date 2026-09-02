# Contributing

The most useful thing you can contribute is **an eval** — you do not need to
understand the statistics engine to do it, and every good eval makes the whole
tool more trustworthy.

## The easy path: contribute an eval

An eval is a task that a skill is supposed to help with, plus deterministic
checks for whether the agent did it. Adding one is a self-contained PR.

1. Pick a skill and a real task it should help with — ideally something you
   actually hit, not invented for the skill.
2. Scaffold and fill it in:
   ```bash
   crucible init examples/your-skill
   # edit SKILL.md, evals/task-001.yaml, and the fixture under evals/fixtures/
   ```
3. Make sure the suite can actually measure work — this spends no tokens:
   ```bash
   crucible validate examples/your-skill
   crucible test examples/your-skill --dry-run
   ```
   `validate` must pass, and `--dry-run` must not flag a measuring assertion as
   `[TRIVIAL]` (that means it passes before the agent runs, so it proves
   nothing). [docs/writing-good-evals.md](docs/writing-good-evals.md) explains
   what makes a task representative.
4. Open a PR. You do **not** need to run the real benchmark (that costs tokens);
   a reviewer can. If you did run it, attach the `.crucible/runs/*.json`.

A good eval mixes an outcome check (a `command` assertion — did it work) with a
manner check (a `file_contains` / `file_changed` — did it do it the right way),
plus a guard (`file_unchanged` on the tests). The `examples/` skills are the
template.

## Code contributions

```bash
pip install -e ".[dev]"
python -m pytest -q          # 94 tests, no API key needed (the agent is stubbed)
```

Two rules specific to this project:

- **The statistics are load-bearing.** Any change to `scoring.py` (Fisher, Holm,
  permutation, cost-per-success, MDE) must keep `tests/test_statistics.py` green,
  and new statistical behavior needs a test there pinned to a hand-checkable
  value. If the evaluator's maths drifts, every result it ever produced is
  suspect.
- **Scope is a feature.** Cross-agent adapters, LLM-judge scoring, and security
  auditing are deliberately roadmap, not core (see the README). PRs that add them
  to core will be asked to become separate layers. Bug fixes, better error
  messages, docs, and evals are always welcome.

## Good first issues

- Add an eval fixture for a new skill domain (see above).
- Improve an error message or a `validate` check.
- Add an assertion type with tests.
- Tighten or clarify a section of the docs.

Keep PRs small and focused. Match the surrounding style; the existing modules are
the reference.
