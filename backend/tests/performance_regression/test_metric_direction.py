"""Behavioral tests for directional performance regression handling.

Exercises the shared conftest helpers directly: no benchmark plugin, database,
timing, shell, or network. Baselines come from the fixture, so updating the
baseline file does not require editing this module.
"""

import pytest

from . import conftest as performance_conftest

LATENCY = "api_canvas_create_latency"  # lower-is-better
HIT_RATE = "cache_hit_rate"  # higher-is-better
THRESHOLD = 0.2


@pytest.mark.parametrize(
    "metric, factor, accepted",
    [
        (LATENCY, 0.5, True),  # improvement
        (LATENCY, 1 + THRESHOLD, True),  # exact upper threshold
        (LATENCY, 1 + THRESHOLD + 0.01, False),
        (HIT_RATE, 1.01, True),  # improvement
        (HIT_RATE, 1 - THRESHOLD, True),  # exact lower threshold
        (HIT_RATE, 1 - THRESHOLD - 0.01, False),
    ],
)
def test_check_regression_matrix(
    metric, factor, accepted, check_regression, performance_baseline
):
    value = performance_baseline[metric] * factor
    if accepted:
        check_regression(value, metric, threshold=THRESHOLD)
    else:
        with pytest.raises(AssertionError, match=metric):
            check_regression(value, metric, threshold=THRESHOLD)


@pytest.mark.parametrize("metric, value", [(LATENCY, 999.0), (HIT_RATE, 0.0)])
def test_missing_baseline_is_skipped(metric, value, check_regression):
    # A missing metric has no direction to evaluate and must never fail.
    check_regression(value, "unregistered_" + metric, threshold=THRESHOLD)


@pytest.mark.parametrize(
    "metric, factor, threshold, expected",
    [
        (LATENCY, 0.5, 0.1, True),
        (LATENCY, 1 - 0.1, 0.1, False),  # exact improvement threshold
        (LATENCY, 0.89, 0.1, True),
        (LATENCY, 1.2, 0.1, False),
        (HIT_RATE, 1 + 0.01 + 0.001, 0.01, True),
        (HIT_RATE, 1 + 0.01, 0.01, False),  # exact improvement threshold
        (HIT_RATE, 0.99, 0.01, False),
    ],
)
def test_update_baseline_matrix(
    metric, factor, threshold, expected, performance_baseline
):
    baseline = performance_baseline[metric]
    current = baseline * factor
    assert (
        performance_conftest.update_baseline_on_improvement(
            metric, current, baseline, threshold
        )
        is expected
    )
