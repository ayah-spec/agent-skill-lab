import pytest

from agent_skill_lab.runner import RunResult
from agent_skill_lab.scoring import (
    bootstrap_delta_ci,
    confidence_label,
    fisher_exact,
    summarise,
    verdict_lines,
)


def make_run(with_skill: bool, repeat: int, success: bool, tokens: int, ms: int = 40000) -> RunResult:
    return RunResult(
        task_id="task-001",
        with_skill=with_skill,
        repeat=repeat,
        success=success,
        assertion_score=1.0 if success else 0.5,
        tokens=tokens,
        input_tokens=tokens // 2,
        output_tokens=tokens // 2,
        cost_usd=0.01,
        duration_ms=ms,
        num_turns=3,
    )


def test_confidence_label_thresholds():
    assert confidence_label(3) == "LOW"
    assert confidence_label(5) == "MEDIUM"
    assert confidence_label(12) == "HIGH"


def test_bootstrap_ci_is_wide_for_identical_samples():
    low, high = bootstrap_delta_ci([1, 0, 1, 0, 1], [1, 0, 1, 0, 1])
    assert low < 0 < high  # cannot distinguish identical distributions


def test_bootstrap_ci_excludes_zero_for_clear_separation():
    low, high = bootstrap_delta_ci([0.0] * 10, [1.0] * 10)
    assert low > 0


def test_bootstrap_ci_is_deterministic():
    a = bootstrap_delta_ci([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    b = bootstrap_delta_ci([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    assert a == b


def test_summarise_computes_means_and_deltas():
    results = [make_run(False, i, False, 10000) for i in range(1, 6)]
    results += [make_run(True, i, True, 6000) for i in range(1, 6)]

    summary = summarise(results)
    assert summary.n_per_condition == 5
    assert summary.n_tasks == 1
    assert summary.confidence == "MEDIUM"
    assert summary.without["success"] == 0.0
    assert summary.with_skill["success"] == 1.0
    assert summary.deltas["tokens"].absolute == -4000
    assert summary.deltas["tokens"].improved is True


def test_fisher_exact_matches_known_values():
    # Textbook 2x2: complete separation at 5 vs 5.
    assert fisher_exact(0, 5, 5, 0) == pytest.approx(2 / 252, rel=1e-6)
    # No difference at all.
    assert fisher_exact(3, 2, 3, 2) == pytest.approx(1.0)
    # A degenerate column (nobody succeeded) carries no information.
    assert fisher_exact(0, 5, 0, 5) == 1.0


def test_small_sample_weak_effect_is_not_called_conclusive():
    # 3/5 vs 2/5 is the kind of split random noise produces constantly.
    # Percentile bootstrap used to call this a conclusive regression.
    results = [make_run(False, i, i <= 3, 9000) for i in range(1, 6)]
    results += [make_run(True, i, i <= 2, 9000) for i in range(1, 6)]
    summary = summarise(results)
    assert not summary.deltas["success"].conclusive
    assert summary.deltas["success"].p_value > 0.05
    assert any("No conclusive effect" in line for line in verdict_lines(summary))


def test_clear_effect_is_still_detected_at_five_runs():
    results = [make_run(False, i, False, 9000) for i in range(1, 6)]
    results += [make_run(True, i, True, 9000) for i in range(1, 6)]
    summary = summarise(results)
    assert summary.deltas["success"].conclusive
    assert summary.deltas["success"].p_value < 0.05


def test_verdict_flags_inconclusive_results():
    results = [make_run(False, i, i % 2 == 0, 10000) for i in range(1, 6)]
    results += [make_run(True, i, i % 2 == 0, 10000) for i in range(1, 6)]
    lines = verdict_lines(summarise(results))
    assert any("No conclusive effect" in line for line in lines)


def test_verdict_reports_regression():
    results = [make_run(False, i, True, 10000) for i in range(1, 11)]
    results += [make_run(True, i, False, 10000) for i in range(1, 11)]
    lines = verdict_lines(summarise(results))
    assert any("REDUCES" in line for line in lines)
