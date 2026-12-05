"""The whale watcher's queries (warehouse/whales.py), on a handful of trades in a local DuckDB warehouse."""
import pandas as pd
import pytest

from warehouse import whales
from warehouse.engine import Warehouse

NFL = "KXNFLGAME-26DEC07BUFKC-BUF"
BITCOIN = "KXBTC15M-26DEC0412-B98000"
NOON = pd.Timestamp("2026-12-04 12:00:00")
# trade_id, ticker, seconds after noon, yes price, contracts, side taken
TRADES = [
    ("sweep-1", NFL, 0.10, 0.40, 10_000, "yes"),      # one order taking three offers in the same second:
    ("sweep-2", NFL, 0.20, 0.41, 10_000, "yes"),      # $4,000 + $4,100 + $4,200 = $12,300
    ("sweep-3", NFL, 0.90, 0.42, 10_000, "yes"),
    ("other-side", NFL, 0.50, 0.40, 1_000, "no"),     # the same second, the other side: its own burst, $600
    ("small", NFL, 5.00, 0.40, 10, "yes"),            # $4
    ("bitcoin", BITCOIN, 60.0, 0.50, 40_000, "no"),   # $20,000
    ("yesterday", NFL, -86_400.0, 0.50, 100_000, "yes"),
]


@pytest.fixture()
def wh(tmp_path):
    warehouse = Warehouse("duckdb", tmp_path / "whales.duckdb")
    warehouse.run("CREATE SCHEMA IF NOT EXISTS raw")
    warehouse.run("CREATE TABLE raw.stream_kalshi_trades (trade_id VARCHAR, ticker VARCHAR, created_utc TIMESTAMP, "
                  "received_utc TIMESTAMP, yes_price DOUBLE, no_price DOUBLE, contracts DOUBLE, taker_side VARCHAR, "
                  "taker_book_side VARCHAR, taker_outcome_side VARCHAR, is_block_trade BOOLEAN, _part VARCHAR)")
    rows = [(trade_id, ticker, NOON + pd.Timedelta(seconds=seconds), NOON + pd.Timedelta(seconds=seconds + 2),
             yes_price, 1 - yes_price, contracts, side, "bid" if side == "yes" else "ask", side, False, "part-1")
            for trade_id, ticker, seconds, yes_price, contracts, side in TRADES]
    rows.append(rows[0][:3] + (NOON + pd.Timedelta(seconds=300),) + rows[0][4:11] + ("part-2",))  # delivered twice
    warehouse.conn.executemany("INSERT INTO raw.stream_kalshi_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    yield warehouse
    warehouse.close()


def last_hour(wh: Warehouse, minimum_dollars: float, ticker_prefix: str = "") -> whales.Window:
    return whales.Window(until=whales.newest_trade(wh), hours=1, minimum_dollars=minimum_dollars,
                         ticker_prefix=ticker_prefix)


def test_one_order_that_prints_as_several_trades_is_one_burst(wh):
    found = whales.largest(wh, last_hour(wh, 10_000, "KXNFL"))
    assert len(found) == 1                                               # no single print reaches $10,000
    burst = found.iloc[0]
    assert (burst["prints"], burst["taker_side"], burst["contracts"]) == (3, "yes", 30_000)
    assert burst["dollars"] == pytest.approx(12_300) and burst["average_price"] == pytest.approx(0.41)
    assert burst["traded_utc"] == NOON and burst["series"] == "KXNFLGAME"


def test_the_window_ends_at_the_newest_trade_and_counts_each_trade_once(wh):
    assert whales.newest_trade(wh) == NOON + pd.Timedelta(seconds=60)
    totals = whales.summary(wh, last_hour(wh, 10_000))
    assert totals["trades"] == 6                                         # not yesterday's, not the second delivery
    assert totals["bursts"] == 4
    assert totals["dollars"] == pytest.approx(12_300 + 600 + 4 + 20_000)
    assert (totals["whale_bursts"], totals["markets_with_a_whale"]) == (2, 2)
    assert totals["whale_dollars"] == pytest.approx(32_300) and totals["largest_dollars"] == pytest.approx(20_000)
    assert totals["whale_share_of_dollars"] == pytest.approx(32_300 / 32_904)


def test_a_no_taker_pays_the_no_price(wh):
    found = whales.largest(wh, last_hour(wh, 500)).set_index(["ticker", "taker_side"])["dollars"]
    assert found[(NFL, "no")] == pytest.approx(1_000 * 0.60)
    assert found[(BITCOIN, "no")] == pytest.approx(40_000 * 0.50)


def test_hours_add_up_to_the_summary(wh):
    window = whales.Window(until=whales.newest_trade(wh), hours=48, minimum_dollars=10_000)
    hours = whales.by_hour(wh, window)
    assert list(hours["hour_utc"]) == [NOON - pd.Timedelta(days=1), NOON]
    assert hours["whale_bursts"].tolist() == [1, 2]
    assert hours["dollars"].sum() == pytest.approx(whales.summary(wh, window)["dollars"])


def test_an_empty_table_has_no_newest_trade_and_a_prefix_must_be_a_prefix(wh):
    wh.run("DELETE FROM raw.stream_kalshi_trades")
    assert whales.newest_trade(wh) is None
    with pytest.raises(ValueError):
        whales.Window(until=NOON, hours=1, minimum_dollars=1, ticker_prefix="KX' OR '1'='1")
