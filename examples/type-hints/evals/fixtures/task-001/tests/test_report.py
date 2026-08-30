import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from report import totals


def test_sums_by_key():
    assert totals([("a", 2), ("b", 3), ("a", 5)]) == {"a": 7, "b": 3}


def test_empty():
    assert totals([]) == {}
