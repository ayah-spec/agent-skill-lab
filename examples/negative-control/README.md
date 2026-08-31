# negative-control

A deliberate null result. This skill gives real advice that is **irrelevant to
whether the task's assertions pass** — it is about the wording of docstrings,
while task success is decided by whether the tests pass.

The point is to check the tool's honesty: run `agent-skill test` here and the
verdict should be **"no conclusive effect on task success"**. If a benchmark
tool ever reports a big improvement from a skill that cannot possibly help, its
positive results are not trustworthy either. A good measurement instrument reads
zero when the effect is zero.

```bash
agent-skill test examples/negative-control -n 5
# expect: ~ No conclusive effect on task success
```
