---
name: type-hints
description: Add PEP 484 type hints to Python functions. Every function gets annotated parameters and an explicit return type; use precise types from typing where needed. Use when writing new Python functions or adding type annotations to existing code.
---

# Type hints

Every function this project ships carries a full type signature: each parameter
annotated, and an explicit return type (`-> None` when it returns nothing).

## Rule

- Annotate every parameter and the return value.
- Use `-> None` explicitly for functions with no return value.
- Reach for `list[X]`, `dict[K, V]`, `X | None` (not `Optional[X]`) on modern
  Python.

## Before

```python
def totals(rows):
    result = {}
    for name, amount in rows:
        result[name] = result.get(name, 0) + amount
    return result
```

## After

```python
def totals(rows: list[tuple[str, int]]) -> dict[str, int]:
    result: dict[str, int] = {}
    for name, amount in rows:
        result[name] = result.get(name, 0) + amount
    return result
```

## Checklist

- [ ] Every parameter is annotated
- [ ] Every function has an explicit return type
- [ ] `-> None` is written where nothing is returned
