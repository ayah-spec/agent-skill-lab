import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seq import last_n

def test_last_two():
    assert last_n([1, 2, 3, 4], 2) == [3, 4]

def test_last_all():
    assert last_n([1, 2, 3], 3) == [1, 2, 3]
