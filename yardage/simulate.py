"""Draw a yard total from team volume, a player's share, and a per-play bank.

Team opportunities are a gamma-Poisson (negative binomial) draw. Share is Beta.
Opportunities are binomial. Each opportunity adds one draw from the player's bank
or the position prior, then multiplied by the matchup factor m, clipped to
[0.75, 1.25].
"""
from __future__ import annotations

import numpy as np

M_LOW = 0.75
M_HIGH = 1.25


def clip_multiplier(multiplier: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(multiplier, dtype=float), M_LOW, M_HIGH)


def dispersion_theta(actual: np.ndarray, mean: np.ndarray) -> float:
    """Negative-binomial theta in var = mean + mean^2 / theta. Larger is tighter."""
    actual = np.asarray(actual, dtype=float)
    mean = np.clip(np.asarray(mean, dtype=float), 0, None)
    extra = np.maximum(np.sum((actual - mean) ** 2 - mean), 1.0)
    return float(np.sum(mean ** 2) / extra)


def beta_kappa(actual: np.ndarray, mean: np.ndarray) -> float:
    """Beta concentration. var = mean * (1 - mean) / (1 + kappa)."""
    actual = np.asarray(actual, dtype=float)
    mean = np.clip(np.asarray(mean, dtype=float), 1e-3, 1 - 1e-3)
    var = np.maximum(np.mean((actual - mean) ** 2), 1e-4)
    return float(max(np.mean(mean * (1 - mean)) / var - 1.0, 2.0))


def sum_counted_draws(counts: np.ndarray, draws: np.ndarray) -> np.ndarray:
    """Sum a variable number of already-flattened play values back to (rows, sims).

    `counts` is (rows, sims). `draws` has length counts.sum(), in ravel order.
    """
    counts = np.asarray(counts)
    flat = np.asarray(counts, dtype=np.int64).ravel()
    out = np.zeros(flat.shape[0], dtype=float)
    total = int(flat.sum())
    if total == 0:
        return out.reshape(counts.shape)
    if len(draws) != total:
        raise ValueError(f"expected {total} play draws, got {len(draws)}")
    ends = np.cumsum(flat)
    starts = ends - flat
    summed = np.cumsum(np.asarray(draws, dtype=float))
    has = flat > 0
    out[has] = summed[ends[has] - 1] - np.where(starts[has] > 0, summed[starts[has] - 1], 0.0)
    return out.reshape(counts.shape)


def simulate_yards(team_mean: np.ndarray, share_mean: np.ndarray, multiplier: np.ndarray,
                   play_bank: np.ndarray, prior_bank: np.ndarray, shrink_w: np.ndarray,
                   n_sims: int, rng: np.random.Generator, theta: float = 5.0,
                   kappa: float = 20.0) -> np.ndarray:
    """Return yard draws with shape (players, n_sims).

    play_bank is (players, bank). prior_bank is (players, bank) or a single row
    broadcast across players. shrink_w is the probability of drawing the player's
    own bank instead of the prior.
    """
    team_mean = np.clip(np.asarray(team_mean, dtype=float), 0, None)
    share_mean = np.clip(np.asarray(share_mean, dtype=float), 1e-3, 1 - 1e-3)
    multiplier = clip_multiplier(multiplier)
    rows = len(team_mean)
    theta = max(float(theta), 1.0)
    kappa = max(float(kappa), 2.0)
    lam = rng.gamma(theta, 1.0, size=(rows, n_sims)) * (team_mean / theta)[:, None]
    team = rng.poisson(lam)
    a = (share_mean * kappa)[:, None]
    b = ((1.0 - share_mean) * kappa)[:, None]
    share = rng.beta(np.broadcast_to(a, (rows, n_sims)), np.broadcast_to(b, (rows, n_sims)))
    opportunities = rng.binomial(team, share)
    return _yards_from_opportunities(opportunities, multiplier, play_bank, prior_bank, shrink_w, rng)


def _yards_from_opportunities(opportunities: np.ndarray, multiplier: np.ndarray,
                              play_bank: np.ndarray, prior_bank: np.ndarray,
                              shrink_w: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    multiplier = clip_multiplier(multiplier)
    flat_counts = opportunities.ravel()
    total = int(flat_counts.sum())
    if total == 0:
        return np.zeros(opportunities.shape, dtype=float)
    cell = np.arange(flat_counts.shape[0], dtype=np.int64)
    player = np.repeat(cell // opportunities.shape[1], flat_counts)
    # The ravel is row-major over (player, sim), and repeat follows that same order.
    own = rng.random(total) < np.asarray(shrink_w, dtype=float)[player]
    bank = np.asarray(play_bank)
    prior = np.asarray(prior_bank)
    if prior.ndim == 1:
        prior = np.broadcast_to(prior, (bank.shape[0], prior.shape[0])).copy()
    own_idx = rng.integers(0, bank.shape[1], total)
    prior_idx = rng.integers(0, prior.shape[1], total)
    values = np.where(own, bank[player, own_idx], prior[player, prior_idx]).astype(float)
    values *= np.asarray(multiplier, dtype=float)[player]
    return sum_counted_draws(opportunities, values)
