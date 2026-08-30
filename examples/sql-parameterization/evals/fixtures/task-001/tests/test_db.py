import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from db import connect, find_user_by_name


def test_finds_existing_user():
    conn = connect()
    row = find_user_by_name(conn, "alice")
    assert row is not None
    assert row[1] == "alice"


def test_missing_user_returns_none():
    conn = connect()
    assert find_user_by_name(conn, "nobody") is None


def test_name_with_quote_is_handled():
    # A naive f-string query breaks on this input; a parameterized one does not.
    conn = connect()
    row = find_user_by_name(conn, "o'brien")
    assert row is not None
    assert row[1] == "o'brien"
