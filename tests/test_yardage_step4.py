"""CDF, fee, devig, and quote timing. No lake and no network."""
import numpy as np
import pandas as pd
import pytest

from evaluation.market import taker_fee
from yardage.distribution import cdf_values, prob_at_least
from yardage.pricing import american_devig, kelly_stake, mark_bets, quote_asof, quote_edges, settle


def _quantiles():
    return np.array([[10.0, 20.0, 40.0, 60.0, 80.0, 100.0, 110.0]])


def test_cdf_passes_through_the_knots_and_the_tail_decays():
    q = _quantiles()
    assert cdf_values(q, np.array([60.0]))[0] == 0.50
    assert cdf_values(q, np.array([110.0]))[0] == 0.95
    # Right-tail scale is q95 - q90 = 10. Ten yards past q95 leaves 0.05 / e.
    survival = prob_at_least(q, np.array([120.0]))[0]
    assert survival == pytest.approx(np.exp(-1) * 0.05)
    grid = np.arange(0, 200)
    probs = prob_at_least(np.repeat(q, len(grid), axis=0), grid)
    assert np.all((probs >= 0) & (probs <= 1))
    assert np.all(np.diff(probs) <= 1e-12)


def test_inverse_cdf_round_trips_the_knots():
    from yardage.distribution import ppf
    q = _quantiles()
    for prob, yard in ((0.05, 10.0), (0.50, 60.0), (0.95, 110.0)):
        assert ppf(q, np.array([prob]))[0] == pytest.approx(yard)


def test_point_mass_includes_the_atom():
    q = np.full((1, 7), 15.0)
    assert prob_at_least(q, np.array([15.0]))[0] == 1.0
    assert prob_at_least(q, np.array([16.0]))[0] == 0.0
    assert cdf_values(q, np.array([14.0]))[0] == 0.0


def test_fee_matches_the_published_half_price_example():
    # 100 contracts at 50 cents: 0.07 * 100 * 0.5 * 0.5 = 1.75 dollars, already on a cent.
    assert taker_fee(np.array([0.50]), contracts=100)[0] == 1.75
    # One contract at 50 cents is 1.75 cents, rounded up to 2 cents.
    assert taker_fee(np.array([0.50]), contracts=1)[0] == 0.02


def test_devig_of_a_balanced_book_sums_to_one():
    over, under = american_devig(pd.Series([-110.0]), pd.Series([-110.0]))
    assert over.iloc[0] + under.iloc[0] == 1.0
    assert abs(over.iloc[0] - 0.5) < 1e-12


def test_quote_uses_the_candle_at_or_before_the_decision():
    left = pd.DataFrame({
        "ticker": ["M", "M"],
        "decision_ts": pd.to_datetime(["2026-12-12 16:00", "2026-12-12 18:00"], utc=True),
    })
    candles = pd.DataFrame({
        "ticker": ["M", "M", "M"],
        "period_end_utc": pd.to_datetime(
            ["2026-12-12 16:00", "2026-12-12 17:00", "2026-12-12 19:00"], utc=True),
        "yes_bid": [0.40, 0.55, 0.90],
        "yes_ask": [0.42, 0.57, 0.92],
    })
    got = quote_asof(left, candles, "decision_ts", "q", exact=True)
    # 18:00 does not see the 19:00 candle.
    assert list(got["q_yes_bid"]) == [0.40, 0.55]


def test_one_strike_per_player_and_scalar_payoff():
    frame = pd.DataFrame({
        "game_id": ["G", "G"], "player_id": ["P", "P"], "stat": ["rush", "rush"],
        "venue": ["kalshi", "kalshi"], "snapshot": ["T", "T"], "ticker": ["A", "B"],
        "p_model": [0.80, 0.20], "yes_bid": [0.40, 0.40], "yes_ask": [0.42, 0.44],
        "settlement_value": [1.0, 0.30],
    })
    priced = settle(mark_bets(quote_edges(frame), min_edge=0.0))
    assert priced["bet"].sum() == 1
    assert priced.loc[priced["bet"], "side"].item() == "yes"
    # The unbet row still has a side. Its scalar settlement is not a win or a loss.
    assert set(priced["result"]) == {"win", "scalar"}
    scalar = priced[priced["result"] == "scalar"].iloc[0]
    assert scalar["side"] == "no"
    stake = kelly_stake(priced)
    assert stake[priced["bet"]].item() > 0
    assert stake[~priced["bet"]].item() == 0
