"""The second model reads its prices from the warehouse and writes its results back to it."""
import json

import pandas as pd
import pytest

from model_v2 import publish, quotes
from warehouse.engine import Warehouse

KICKOFF = pd.Timestamp("2026-12-06 18:00")
SERIES = "KXNFLRECYDS"


def at(minutes_before: float) -> pd.Timestamp:
    return KICKOFF - pd.Timedelta(minutes=minutes_before)


@pytest.fixture()
def league(tmp_path):
    """Three markets: one the stream quoted after the last candle, one with only an old candle, one opened late."""
    wh = Warehouse("duckdb", tmp_path / "v2.duckdb")
    wh.run("CREATE SCHEMA mart")
    wh.conn.register("markets", pd.DataFrame({
        "market_key": [1, 2, 3], "ticker": ["STREAMED", "STALE", "LATE"], "series": SERIES,
        "opened_before_kickoff": [True, True, False]}))
    wh.conn.execute("CREATE TABLE mart.dim_market AS SELECT * FROM markets")
    candles = [(1, at(25 * 60), 0.30, 0.34), (1, at(30), 0.40, 0.44), (2, at(180), 0.20, 0.24), (3, at(10), 0.5, 0.6)]
    wh.conn.register("candles", pd.DataFrame(candles, columns=["market_key", "period_end_utc", "yes_bid", "yes_ask"])
                     .assign(minutes_to_kickoff=lambda f: (KICKOFF - f["period_end_utc"]).dt.total_seconds() / 60))
    wh.conn.execute("CREATE TABLE mart.fact_market_price AS SELECT * FROM candles")
    yield wh
    wh.close()


def add_stream(wh):
    live = [("STREAMED", at(1), 0.50, 0.52), ("STREAMED", at(-5), 0.90, 0.92)]  # the second is after kickoff
    wh.conn.register("live", pd.DataFrame(live, columns=["ticker", "received_utc", "yes_bid", "yes_ask"])
                     .assign(series=SERIES,
                             minutes_to_kickoff=lambda f: (KICKOFF - f["received_utc"]).dt.total_seconds() / 60))
    wh.conn.execute("CREATE TABLE mart.fact_live_quote AS SELECT * FROM live")


def priced(wh):
    markets = pd.DataFrame({"ticker": ["STREAMED", "STALE", "LATE"]})
    return quotes.load_kalshi_quotes(markets, wh).set_index("ticker")


def test_a_stream_quote_after_the_last_candle_is_the_price(league):
    add_stream(league)
    got = priced(league)
    row = got.loc["STREAMED"]
    assert row["quote_source"] == "stream" and row["snapshot_age_min"] == pytest.approx(1)
    assert row["liquid"] and row["p_kalshi"] == pytest.approx(0.52 / (0.52 + 1 - 0.50))
    # an hour out, the latest quote is still the candle from 25 hours out; nothing after kickoff is ever used
    assert row["p_h24"] == row["p_h1"] == pytest.approx(0.34 / (0.34 + 1 - 0.30))


def test_without_the_stream_the_last_candle_is_the_price(league):
    got = priced(league)
    row = got.loc["STREAMED"]
    assert row["quote_source"] == "candle" and row["snapshot_age_min"] == pytest.approx(30)
    assert row["p_kalshi"] == pytest.approx(0.44 / (0.44 + 1 - 0.40))


def test_an_old_quote_is_not_liquid_and_a_market_opened_after_kickoff_is_not_priced(league):
    got = priced(league)
    assert not got.loc["STALE", "liquid"] and pd.isna(got.loc["STALE", "p_kalshi"])
    assert "LATE" not in got.index


def test_published_tables_read_back_from_the_warehouse(tmp_path, monkeypatch):
    path = tmp_path / "out.duckdb"
    monkeypatch.setattr("model_v2.publish.Warehouse", lambda target=None: Warehouse("duckdb", path))
    games = pd.DataFrame({"game_id": ["2026_15_A_B"], "game": ["A at B"],
                          "kickoff_utc": [pd.Timestamp("2026-12-14 18:00", tz="UTC")], "proj_margin": [2.5]})
    report = {"game": {"margin_mae": 9.4}, "gaps": ["none"]}
    rows = publish.publish({"model_v2_slate_games": games,
                            "model_v2_reports": publish.reports_frame(report, None)})
    assert rows == {"model_v2_slate_games": 1, "model_v2_reports": 1}
    wh = Warehouse("duckdb", path, read_only=True)
    back = wh.query("SELECT * FROM raw.model_v2_slate_games")
    body = wh.query("SELECT body FROM raw.model_v2_reports WHERE name = 'layer1'")["body"].iloc[0]
    wh.close()
    assert back["kickoff_utc"].iloc[0] == pd.Timestamp("2026-12-14 18:00")  # UTC, no zone, as every raw table
    assert json.loads(body) == report
