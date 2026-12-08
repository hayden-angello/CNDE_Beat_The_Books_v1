"""Monte Carlo pieces. Draws are deterministic when every play is the same length."""
import numpy as np

from yardage.simulate import _yards_from_opportunities, clip_multiplier, simulate_yards, sum_counted_draws


def test_counted_draws_sum_back_to_each_simulation():
    counts = np.array([[2, 0], [1, 3]])
    draws = np.array([5, 5, 7, 1, 1, 1])
    got = sum_counted_draws(counts, draws)
    assert got.tolist() == [[10.0, 0.0], [7.0, 3.0]]


def test_multiplier_is_clipped_and_own_bank_is_used():
    opportunities = np.array([[4, 2]])
    bank = np.full((1, 8), 4.0)
    prior = np.full((1, 8), 100.0)
    got = _yards_from_opportunities(opportunities, np.array([2.0]), bank, prior, np.array([1.0]),
                                    np.random.default_rng(0))
    # 2.0 clips to 1.25, and 4 yards * 1.25 = 5 per play.
    assert got.tolist() == [[20.0, 10.0]]
    assert clip_multiplier(np.array([0.1, 0.9, 2.0])).tolist() == [0.75, 0.9, 1.25]


def test_simulation_mean_tracks_volume_times_share_times_yards():
    rng = np.random.default_rng(0)
    bank = np.full((1, 4), 3.0)
    draws = simulate_yards(np.array([10.0]), np.array([1.0]), np.array([1.0]), bank, bank,
                           np.array([1.0]), n_sims=4000, rng=rng, theta=400.0, kappa=400.0)
    assert abs(draws.mean() - 30.0) < 2.0
