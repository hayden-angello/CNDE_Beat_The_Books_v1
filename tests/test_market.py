"""Bet simulation arithmetic on hand-built markets."""
import numpy as np
import pandas as pd
import pytest

from evaluation import market


def test_taker_fee_matches_kalshi_schedule():
    assert market.taker_fee(0.50, 100) == pytest.approx(1.75)
    assert market.taker_fee(0.60, 20) == pytest.approx(0.34)   # 0.336 rounds up to the next cent
    assert market.taker_fee(0.50, 1) == pytest.approx(0.02)
    assert market.taker_fee(0.10, 100) == pytest.approx(0.63)


def test_snapshot_takes_last_candle_before_the_target_and_drops_stale_ones():
    kickoff = pd.Timestamp("2026-10-04 17:00", tz="UTC")
    ends = pd.to_datetime(["2026-10-03 16:00", "2026-10-03 17:00", "2026-10-04 16:00", "2026-10-04 17:00",
                           "2026-10-04 18:00"], utc=True)
    prices = pd.DataFrame({"ticker": "A", "period_end_utc": ends, "yes_bid": [.30, .32, .40, .44, .90],
                           "yes_ask": [.34, .36, .44, .46, .95]})
    prices["mid"] = (prices["yes_bid"] + prices["yes_ask"]) / 2
    stale = prices.assign(ticker="B").iloc[:1]  # only a candle 25 hours old
    kickoffs = pd.DataFrame({"ticker": ["A", "B"], "kickoff_utc": [kickoff, kickoff]})
    close = market.snapshot(pd.concat([prices, stale]), kickoffs, hours_before=0)
    assert close.set_index("ticker").loc["A", "yes_ask"] == 0.46 and "B" not in set(close["ticker"])
    day_before = market.snapshot(prices, kickoffs, hours_before=24)
    assert day_before.loc[0, "yes_ask"] == 0.36


def frame(**cols):
    base = {"ticker": ["T1"], "game_id": ["G1"], "family": ["rec_yds"], "gsis_id": ["P1"]}
    return pd.DataFrame({**base, **{k: [v] for k, v in cols.items()}})


def test_yes_bet_pays_ask_plus_fee_and_clv_is_close_minus_price():
    bets = market.simulate_bets(frame(model_prob=0.60, yes_bid=0.38, yes_ask=0.40, close_mid=0.47, outcome=1.0))
    bet = bets.iloc[0]
    assert bet["side"] == "yes" and bet["price"] == pytest.approx(0.40)
    assert bet["fee"] == pytest.approx(0.0168)                       # 0.07 * 0.4 * 0.6
    assert bet["pnl"] == pytest.approx(1 - 0.40 - 0.0168)
    assert bet["clv"] == pytest.approx(0.07)


def test_no_bet_sells_into_the_bid():
    bets = market.simulate_bets(frame(model_prob=0.20, yes_bid=0.40, yes_ask=0.42, close_mid=0.30, outcome=0.0))
    bet = bets.iloc[0]
    assert bet["side"] == "no" and bet["price"] == pytest.approx(0.60)
    assert bet["pnl"] == pytest.approx(1 - 0.60 - 0.0168)
    assert bet["clv"] == pytest.approx(0.70 - 0.60)


def test_no_bet_when_edge_is_inside_costs_or_market_is_one_sided_or_wide():
    assert market.simulate_bets(frame(model_prob=0.45, yes_bid=0.38, yes_ask=0.42, close_mid=0.4, outcome=1.0)).empty
    assert market.simulate_bets(frame(model_prob=0.90, yes_bid=0.00, yes_ask=0.05, close_mid=0.03, outcome=1.0)).empty
    assert market.simulate_bets(frame(model_prob=0.90, yes_bid=0.30, yes_ask=0.50, close_mid=0.40, outcome=1.0)).empty


def test_one_bet_per_player_ladder_and_summary():
    ladder = pd.DataFrame({"ticker": ["T1", "T2", "T3"], "game_id": ["G1", "G1", "G2"],
                           "family": ["rec_yds"] * 3, "gsis_id": ["P1", "P1", "P2"],
                           "model_prob": [0.70, 0.55, 0.30], "yes_bid": [0.58, 0.30, 0.48],
                           "yes_ask": [0.60, 0.32, 0.50], "close_mid": [0.62, 0.40, 0.45], "outcome": [1.0, 0.0, 0.0]})
    bets = market.simulate_bets(ladder)
    assert sorted(bets["ticker"]) == ["T2", "T3"]                     # T2 has the larger edge of P1's two rungs
    summary = market.summarize_bets(bets)
    assert summary["bets"] == 2 and summary["games"] == 2
    assert summary["roi"] == pytest.approx(bets["pnl"].sum() / bets["cost"].sum(), abs=1e-4)
    assert summary["beat_close_rate"] == 1.0
