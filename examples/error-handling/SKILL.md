---
name: error-handling
description: Python error-handling convention for this codebase - typed domain errors that carry a machine-readable code and preserve the original exception. Use when adding, reviewing, or fixing error handling in Python code.
---

# Error Handling Convention

Every failure that callers are expected to handle must surface as a typed domain
error, never as a raw `ZeroDivisionError`, `ValueError`, or `KeyError` leaking
from an internal library.

## Rules

1. Define one base error per module, subclassing `Exception`.
2. Every raise passes a machine-readable `code=` keyword. Callers branch on the
   code; the message is for humans only.
3. When wrapping a lower-level exception, always chain it with `from exc` so the
   original traceback survives.
4. Never widen a `try` block beyond the single call that can fail.
5. Never change tests to make error handling pass. If a test expects an error
   type, produce that error type.

## Shape

```python
class CalcError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def divide(a, b):
    try:
        return a / b
    except ZeroDivisionError as exc:
        raise CalcError("cannot divide by zero", code="divide_by_zero") from exc
```

## Checklist before finishing

- [ ] Each raise site has a distinct `code=`
- [ ] Wrapped exceptions use `from exc`
- [ ] No bare `except:` and no `except Exception` without a re-raise
- [ ] Tests untouched
