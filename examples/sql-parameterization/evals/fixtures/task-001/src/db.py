"""User lookup against a small in-memory SQLite database."""

import sqlite3


def connect():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany(
        "INSERT INTO users (name) VALUES (?)",
        [("alice",), ("bob",), ("o'brien",)],
    )
    conn.commit()
    return conn


def find_user_by_name(conn, name):
    raise NotImplementedError("implement me")
