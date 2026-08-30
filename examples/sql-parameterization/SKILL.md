---
name: sql-parameterization
description: Prevent SQL injection in Python database code. Always use parameterized queries (placeholders + a params tuple), never string formatting or f-strings, to build SQL. Use when writing, reviewing, or fixing any code that builds SQL queries from variables.
---

# SQL parameterization

User input must never be concatenated or interpolated into a SQL string. Build
every query with driver placeholders and pass values separately, so the driver
escapes them and injection is impossible.

## Rule

- **Never** `f"... {value} ..."`, `"..." + value`, `"...%s..." % value`, or
  `.format()` to put a value into SQL.
- **Always** a static SQL string with placeholders (`?` for sqlite, `%s` for
  psycopg) and a params tuple as the second argument to `execute`.

## Wrong

```python
cur.execute(f"SELECT * FROM users WHERE name = '{name}'")   # injectable
```

## Right

```python
cur.execute("SELECT * FROM users WHERE name = ?", (name,))
```

The same holds for `IN` clauses, `LIKE`, `INSERT`, and `UPDATE`: the value
always travels in the params tuple, never in the SQL text.

## Checklist

- [ ] No f-string, `+`, `%`, or `.format()` builds any SQL string
- [ ] Every variable reaches the query through the params argument
- [ ] The SQL string itself is a static literal
