"""Kalshi's trade tape (#28): the two queries on a hand-built tape, and the findings written from their results."""
import pandas as pd
import pytest

from evaluation import trade_flow as tf


def lead_lag(during: dict, before: dict | None = None, pairs: int = 400) -> pd.DataFrame:
    rows = []
    for phase, shares in (("during the game", during), ("before kickoff", before or {})):
        for lag, share in shares.items():
            rows.append({"phase": phase, "lag": lag, "window_pairs": pairs + 50, "moved_pairs": pairs,
                         "markets": 20, "correlation": 0.1, "same_direction_share": share})
    return pd.DataFrame(rows)


def test_the_finding_says_whether_flow_leads_follows_or_neither():
    leads = tf.lead_lag_finding(lead_lag({-1: 0.51, 0: 0.8, 1: 0.6}))
    assert "80%" in leads and "60%" in leads and "ran ahead of the price" in leads
    follows = tf.lead_lag_finding(lead_lag({-1: 0.62, 0: 0.8, 1: 0.5}))
    assert "followed the price" in follows
    neither = tf.lead_lag_finding(lead_lag({-1: 0.52, 0: 0.8, 1: 0.52}))   # 2 points from 50% on 400 pairs is chance
    assert "coin flip (52%)" in neither and "no head start" in neither
    assert tf.lead_lag_finding(lead_lag({})).startswith("Too few")
    assert "before kickoff" in tf.lead_lag_finding(lead_lag({}, {-1: 0.5, 0: 0.7, 1: 0.5}), "before kickoff")


def test_chance_shrinks_with_more_pairs():
    assert not tf.clear_of_chance(0.54, 400) and tf.clear_of_chance(0.54, 4000)
    assert not tf.clear_of_chance(float("nan"), 400) and not tf.clear_of_chance(0.9, 0)


def test_the_kickoff_summary_splits_before_and_after():
    kickoff = pd.DataFrame({"minutes_from_kickoff": [-120, -45, -15, 0, 15], "games": 2,
                            "trades_per_game": [1.0, 2.0, 3.0, 4.0, 5.0],
                            "contracts_per_game": [10.0, 20.0, 30.0, 25.0, 15.0]})
    summary = tf.kickoff_summary(kickoff)
    assert summary["games"] == 2 and summary["contracts_per_game"] == 100
    assert summary["share_during_game"] == 0.4 and summary["share_last_hour_before"] == 0.5
    assert summary["busiest_window_minutes_from_kickoff"] == -15
    assert "40% of NFL contracts" in tf.kickoff_finding(summary) and "15 minutes before kickoff" in \
        tf.kickoff_finding(summary)
    assert "No game is covered" in tf.kickoff_finding(tf.kickoff_summary(kickoff.iloc[0:0]))


def test_the_report_holds_the_sentences_and_the_table(tmp_path, monkeypatch):
    monkeypatch.setattr(tf, "REPORTS", tmp_path)
    kickoff = pd.DataFrame({"minutes_from_kickoff": [-15, 0], "games": 1, "trades_per_game": [3.0, 4.0],
                            "contracts_per_game": [30.0, 70.0]})
    text = tf.write_report(lead_lag({-1: 0.5, 0: 0.75, 1: 0.5}), kickoff, figure_drawn=False)
    assert "70% of NFL contracts on Kalshi traded after kickoff" in text
    assert "| during the game | 1 | 450 | 400 | 20 | 50.0% | 0.100 |" in text
    assert (tmp_path / "trade_flow.md").exists() and (tmp_path / "trade_flow.json").exists()


@pytest.fixture
def tape(tmp_path):
    """A warehouse holding one game's market, with each window's flow showing up in the next window's price."""
    pytest.importorskip("duckdb")
    from warehouse.engine import Warehouse

    kickoff = pd.Timestamp("2026-12-06 18:00")
    signs = [1, 1, -1, 1, -1, -1, 1, -1, 1, 1, -1, -1]                 # takers buy yes (+1) or no (-1)
    rows, price = [], 0.50
    for window, sign in enumerate(signs):                              # one trade a window, from kickoff on
        rows.append({"trade_id": f"t{window}", "ticker": "KXNFLGAME-26DEC06NYJMIA-NYJ", "is_nfl": True,
                     "created_utc": kickoff + pd.Timedelta(minutes=5 * window + 2), "yes_price": price,
                     "contracts": 10.0, "taker_side": "yes" if sign > 0 else "no"})
        price = round(price + 0.01 * sign, 2)                          # the move shows in the next window
    rows += [{"trade_id": "early", "ticker": "KXNFLGAME-26DEC06NYJMIA-NYJ", "is_nfl": True,   # tape covers the game
              "created_utc": kickoff - pd.Timedelta(hours=25), "yes_price": 0.5, "contracts": 5.0, "taker_side": "yes"},
             {"trade_id": "late", "ticker": "KXBTC-1", "is_nfl": False, "created_utc": kickoff + pd.Timedelta(hours=5),
              "yes_price": 0.5, "contracts": 1.0, "taker_side": "no"}]
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    wh.conn.register("tape_frame", pd.DataFrame(rows))
    for statement in ("CREATE SCHEMA raw", "CREATE SCHEMA stg", "CREATE SCHEMA mart",
                      "CREATE TABLE raw.stream_kalshi_trades (trade_id VARCHAR)",
                      "CREATE TABLE stg.kalshi_trades AS SELECT * FROM tape_frame",
                      "CREATE TABLE mart.dim_market AS SELECT 'KXNFLGAME-26DEC06NYJMIA-NYJ' AS ticker, 7 AS game_key",
                      "CREATE TABLE mart.dim_game AS SELECT 7 AS game_key, TIMESTAMP '2026-12-06 18:00:00' AS kickoff_utc"):
        wh.conn.execute(statement)
    yield wh
    wh.close()


def test_the_lead_lag_query_finds_flow_that_shows_up_in_the_next_window(tape):
    from warehouse import queries

    result = queries.run(tape, "kalshi_flow_lead_lag").set_index(["phase", "lag"])
    during = result.loc["during the game"]
    assert during.loc[1, "same_direction_share"] == 1.0 and during.loc[1, "correlation"] == pytest.approx(1.0)
    assert during.loc[0, "same_direction_share"] < 1.0               # the same window is not the point here
    assert "before kickoff" not in result.index.get_level_values(0)   # the 25-hours-early trade is outside the range


def test_the_kickoff_query_averages_over_covered_games(tape):
    from warehouse import queries

    result = queries.run(tape, "kalshi_trades_by_kickoff")
    assert set(result["games"]) == {1}
    assert result["trades_per_game"].sum() == 12 and result["contracts_per_game"].sum() == 120
    assert result["minutes_from_kickoff"].min() == 0 and result["minutes_from_kickoff"].max() == 45
