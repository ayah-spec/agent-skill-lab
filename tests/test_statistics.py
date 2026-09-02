"""Anti-regression tests for the evaluator's own maths.

Crucible's whole value is the trust in these numbers. If the statistics drift,
every result it has ever produced is suspect — so the maths is pinned to known
values here, independently of any agent run.
"""

from __future__ import annotations

import math

import pytest

from agent_crucible.scoring import (
    ALPHA,
    fisher_exact,
    holm_bonferroni,
    min_detectable_effect,
    permutation_p_value,
    summarise,
)
from agent_crucible.runner import RunResult


# --- Fisher exact: pinned to hand-checkable 2x2 tables -----------------------

def test_fisher_complete_separation_5v5():
    # 0/5 vs 5/5. Two-sided p = 2/C(10,5) = 2/252.
    assert fisher_exact(0, 5, 5, 0) == pytest.approx(2 / 252, rel=1e-9)


def test_fisher_complete_separation_5v5_is_significant():
    assert fisher_exact(0, 5, 5, 0) < ALPHA


def test_fisher_no_difference_is_one():
    assert fisher_exact(3, 2, 3, 2) == pytest.approx(1.0)


def test_fisher_degenerate_column_is_one():
    assert fisher_exact(0, 5, 0, 5) == 1.0
    assert fisher_exact(5, 0, 5, 0) == 1.0


def test_fisher_3v5_not_significant():
    # 0/5 vs 3/5 — the lucky-looking split that must NOT clear 0.05.
    assert fisher_exact(0, 5, 3, 2) > ALPHA


# --- Holm-Bonferroni: pinned to the reviewer's worked example ----------------

def test_holm_on_known_pvalues():
    raw = {"a": 0.001, "b": 0.012, "c": 0.031, "d": 0.047, "e": 0.20}
    adj = holm_bonferroni(raw)
    # m=5. Step-down multipliers 5,4,3,2,1 with monotonic enforcement.
    assert adj["a"] == pytest.approx(0.005)   # 0.001*5
    assert adj["b"] == pytest.approx(0.048)   # 0.012*4
    assert adj["c"] == pytest.approx(0.093)   # 0.031*3
    assert adj["d"] == pytest.approx(0.094)   # 0.047*2 -> 0.094 (>=prev)
    assert adj["e"] == pytest.approx(0.20)    # 0.20*1


def test_holm_is_monotonic_nondecreasing():
    raw = {"a": 0.001, "b": 0.012, "c": 0.031, "d": 0.047, "e": 0.20}
    adj = holm_bonferroni(raw)
    ordered = sorted(raw, key=lambda k: raw[k])
    vals = [adj[k] for k in ordered]
    assert vals == sorted(vals)


def test_holm_caps_at_one():
    adj = holm_bonferroni({"a": 0.5, "b": 0.6, "c": 0.9})
    assert all(v <= 1.0 for v in adj.values())


def test_holm_makes_a_borderline_secondary_nonsignificant():
    # A raw p=0.03 that would pass alone fails once corrected among 5.
    adj = holm_bonferroni({"a": 0.03, "b": 0.04, "c": 0.04, "d": 0.05, "e": 0.06})
    assert adj["a"] > ALPHA


# --- Minimum detectable effect (power) --------------------------------------

def test_mde_pinned_values():
    # These drive the --estimate power table and must not drift.
    assert min_detectable_effect(3) is None    # 0/3 vs 3/3 is only p=0.10
    assert min_detectable_effect(5) == 80.0     # needs 0/5 vs 4/5
    assert min_detectable_effect(10) == 50.0    # 0/10 vs 5/10, p=0.033
    assert min_detectable_effect(20) == 25.0


def test_mde_is_consistent_with_fisher():
    # Whatever MDE claims, that split must actually be significant and one step
    # smaller must not be.
    n = 10
    mde = min_detectable_effect(n)
    k = round(mde / 100 * n)
    assert fisher_exact(0, n, k, n - k) < ALPHA
    assert fisher_exact(0, n, k - 1, n - (k - 1)) >= ALPHA


# --- Permutation test --------------------------------------------------------

def test_permutation_identical_samples_is_one():
    assert permutation_p_value([1, 1, 1, 1], [1, 1, 1, 1]) == 1.0


def test_permutation_clear_separation_is_small():
    p = permutation_p_value([0.0] * 8, [10.0] * 8)
    assert p < 0.05


def test_permutation_is_deterministic():
    a = permutation_p_value([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    b = permutation_p_value([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    assert a == b


def test_permutation_never_zero():
    assert permutation_p_value([0.0] * 10, [100.0] * 10) > 0.0


# --- End-to-end through summarise -------------------------------------------

def _runs(with_skill, successes, cost=0.1, tokens=1000, ms=1000):
    out = []
    for i, ok in enumerate(successes, 1):
        out.append(RunResult(
            task_id="t", with_skill=with_skill, repeat=i, success=ok,
            assertion_score=1.0 if ok else 0.5, tokens=tokens,
            input_tokens=tokens // 2, output_tokens=tokens // 2,
            cost_usd=cost, duration_ms=ms, num_turns=1,
        ))
    return out


def test_summary_primary_uses_fisher_and_gates():
    results = _runs(False, [False] * 5) + _runs(True, [True] * 5)
    s = summarise(results)
    prim = s.deltas["success"]
    assert prim.tier == "primary"
    assert prim.p_value == pytest.approx(2 / 252, rel=1e-9)
    assert prim.conclusive


def test_summary_secondary_carries_adjusted_p():
    results = _runs(False, [True] * 6, cost=0.1) + _runs(True, [True] * 6, cost=0.5)
    s = summarise(results)
    cost = s.deltas["cost_usd"]
    assert cost.tier == "secondary"
    assert cost.adjusted_p is not None
    # Every secondary metric carries an adjusted p once corrected.
    for m in ("assertion_score", "tokens", "duration_ms", "cost_usd"):
        assert s.deltas[m].adjusted_p is not None


def test_cost_per_success_math():
    # baseline 70% at $0.10/run -> $0.1/0.7; skill 80% at $0.40/run -> $0.4/0.8.
    results = _runs(False, [True] * 7 + [False] * 3, cost=0.10)
    results += _runs(True, [True] * 8 + [False] * 2, cost=0.40)
    s = summarise(results)
    assert s.per_success["without"]["cost"] == pytest.approx(0.10 / 0.7)
    assert s.per_success["with"]["cost"] == pytest.approx(0.40 / 0.8)


def test_cost_per_success_is_none_when_nothing_succeeds():
    results = _runs(False, [False] * 5) + _runs(True, [False] * 5)
    s = summarise(results)
    assert s.per_success["without"]["cost"] is None
    assert s.per_success["with"]["cost"] is None


def test_no_success_effect_leaves_primary_inconclusive():
    results = _runs(False, [True, False, True, False, True])
    results += _runs(True, [True, False, True, False, True])
    s = summarise(results)
    assert not s.deltas["success"].conclusive
    assert s.deltas["success"].absolute == 0.0
