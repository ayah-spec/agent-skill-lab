import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from calc import CalcError, divide, parse_int


def test_divide_ok():
    assert divide(6, 3) == 2


def test_divide_by_zero_raises_calc_error():
    with pytest.raises(CalcError):
        divide(1, 0)


def test_parse_int_rejects_garbage():
    with pytest.raises(CalcError):
        parse_int("abc")
