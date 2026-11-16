import numpy as np
import pytest

from evaluation import metrics


def test_brier_and_log_loss_basics():
    assert metrics.brier(np.array([0.5, 1.0]), np.array([1, 1])).tolist() == [0.25, 0.0]
    assert metrics.log_loss(np.array([0.5]), np.array([1]))[0] == pytest.approx(np.log(2))


def test_calibration_error_is_zero_for_a_calibrated_forecast():
    rng = np.random.default_rng(0)
    prob = rng.uniform(0, 1, 200_000)
    outcome = (rng.uniform(0, 1, prob.size) < prob).astype(float)
    assert metrics.calibration_error(prob, outcome) < 0.01
    assert metrics.calibration_error(np.clip(prob + 0.2, 0, 1), outcome) > 0.1


def test_cluster_bootstrap_interval_covers_the_point_and_detects_a_real_gap():
    rng = np.random.default_rng(1)
    clusters = np.repeat(np.arange(300), 10)
    loss_b = rng.uniform(0, 1, clusters.size)
    point, low, high = metrics.cluster_bootstrap_diff(loss_b - 0.05, loss_b, clusters)
    assert point == pytest.approx(-0.05) and low <= point <= high < 0
