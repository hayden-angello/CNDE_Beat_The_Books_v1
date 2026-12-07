"""The whale watcher's queries (warehouse/whales.py), on a handful of trades in a local DuckDB warehouse."""
import pandas as pd
import pytest

from warehouse import SQL_DIR, whales
from warehouse.engine import Warehouse

NFL = "KXNFLGAME-26DEC07BUFKC-BUF"
BITCOIN = "KXBTC15M-26DEC0412-B98000"
NOON = pd.Timestamp("2026-12-04 12:00:00")
KICKOFF = NOON + pd.Timedelta(hours=1)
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


def rows_of(trades):
    return [(trade_id, ticker, NOON + pd.Timedelta(seconds=seconds), NOON + pd.Timedelta(seconds=seconds + 2),
             yes_price, 1 - yes_price, contracts, side, "bid" if side == "yes" else "ask", side, False, "part-1")
            for trade_id, ticker, seconds, yes_price, contracts, side in trades]


def insert(warehouse, rows):
    warehouse.conn.executemany("INSERT INTO raw.stream_kalshi_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)


@pytest.fixture()
def wh(tmp_path):
    warehouse = Warehouse("duckdb", tmp_path / "whales.duckdb")
    for schema in ("raw", "stg", "mart"):
        warehouse.run(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    warehouse.run("CREATE TABLE raw.stream_kalshi_trades (trade_id VARCHAR, ticker VARCHAR, created_utc TIMESTAMP, "
                  "received_utc TIMESTAMP, yes_price DOUBLE, no_price DOUBLE, contracts DOUBLE, taker_side VARCHAR, "
                  "taker_book_side VARCHAR, taker_outcome_side VARCHAR, is_block_trade BOOLEAN, _part VARCHAR)")
    rows = rows_of(TRADES)
    rows.append(rows[0][:3] + (NOON + pd.Timedelta(seconds=300),) + rows[0][4:11] + ("part-2",))  # delivered twice
    insert(warehouse, rows)
    # The market's details as the quote capture lands them (an older copy and the latest), and its game.
    warehouse.run("CREATE TABLE raw.stream_kalshi_market_details (received_utc TIMESTAMP, series VARCHAR, ticker VARCHAR, "
                  "event_ticker VARCHAR, title VARCHAR, subtitle VARCHAR, status VARCHAR, result VARCHAR, "
                  "strike_type VARCHAR, floor_strike DOUBLE, open_utc TIMESTAMP, close_utc TIMESTAMP, volume DOUBLE, "
                  "_part VARCHAR)")
    for hours_before, title in ((30, "Buffalo"), (1, "Buffalo wins")):
        warehouse.conn.execute(
            "INSERT INTO raw.stream_kalshi_market_details VALUES (?, 'KXNFLGAME', ?, 'KXNFLGAME-26DEC07BUFKC', ?, 'Buffalo', "
            "'active', '', 'structured', NULL, ?, ?, 0, 'part-1')",
            [NOON - pd.Timedelta(hours=hours_before), NFL, title, NOON - pd.Timedelta(days=7), NOON + pd.Timedelta(days=3)])
    warehouse.run((SQL_DIR / "staging" / "04_kalshi_live_markets.sql").read_text(encoding="utf-8"))
    warehouse.run("CREATE TABLE mart.dim_market (ticker VARCHAR, game_key INTEGER)")
    warehouse.run("CREATE TABLE mart.dim_game (game_key INTEGER, away_team VARCHAR, home_team VARCHAR, kickoff_utc TIMESTAMP)")
    warehouse.conn.execute("INSERT INTO mart.dim_market VALUES (?, 7)", [NFL])
    warehouse.conn.execute("INSERT INTO mart.dim_game VALUES (7, 'BUF', 'KC', ?)", [KICKOFF])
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


def test_a_whale_carries_its_market_name_its_game_and_whether_it_came_before_kickoff(wh):
    insert(wh, rows_of([("in-game", NFL, 2 * 3600.0, 0.50, 30_000, "yes")]))  # $15,000, an hour after kickoff
    window = whales.Window(until=whales.newest_trade(wh), hours=3, minimum_dollars=10_000)
    found = whales.largest(wh, window).set_index("dollars")
    early, late, bitcoin = found.loc[12_300.0], found.loc[15_000.0], found.loc[20_000.0]
    assert (early["title"], early["game"], early["phase"]) == ("Buffalo wins", "BUF at KC", "before kickoff")
    assert early["kickoff_utc"] == KICKOFF and late["phase"] == "after kickoff"
    # A market the quote capture does not follow has no name and no game here, and is still listed.
    assert pd.isna(bitcoin["title"]) and pd.isna(bitcoin["game"]) and pd.isna(bitcoin["phase"])


def test_following_dollars_is_the_same_side_on_the_same_market_in_the_next_ten_seconds(wh):
    insert(wh, rows_of([
        ("follow-1", NFL, 3.20, 0.40, 1_000, "yes"),       # $400, counted
        ("follow-2", NFL, 10.90, 0.40, 2_000, "yes"),      # $800: second 10 is the last one counted
        ("too-late", NFL, 11.00, 0.40, 5_000, "yes"),      # second 11
        ("other-way", NFL, 2.00, 0.40, 5_000, "no"),       # the other side
        ("elsewhere", BITCOIN, 4.00, 0.50, 5_000, "yes"),  # another market
    ]))
    found = whales.largest(wh, last_hour(wh, 10_000)).set_index("ticker")
    assert found.loc[NFL, "following_dollars"] == pytest.approx(4 + 400 + 800)  # with the $4 trade at second 5
    assert found.loc[NFL, "dollars"] == pytest.approx(12_300)                     # the whale itself is unchanged
    assert found.loc[BITCOIN, "following_dollars"] == 0                           # nothing followed it


def test_a_price_limit_leaves_out_orders_for_an_outcome_that_is_nearly_settled(wh):
    insert(wh, rows_of([
        ("sure-yes", NFL, 20.0, 0.99, 50_000, "yes"),      # $49,500 paid at 99 cents
        ("sure-no", BITCOIN, 30.0, 0.02, 20_000, "no"),    # $19,600: the no side costs 98 cents
    ]))
    every_price = last_hour(wh, 10_000)
    limited = whales.Window(every_price.until, 1, 10_000, price_below=whales.NEAR_CERTAIN_PRICE)
    assert whales.summary(wh, every_price)["whale_bursts"] == 4
    totals = whales.summary(wh, limited)
    assert (totals["whale_bursts"], totals["largest_dollars"]) == (2, pytest.approx(20_000))
    assert totals["dollars"] == pytest.approx(32_904 + 49_500 + 19_600)        # all trading still counts every order
    assert totals["whale_share_of_dollars"] == pytest.approx(32_300 / (32_904 + 49_500 + 19_600))
    assert sorted(whales.largest(wh, limited)["dollars"]) == pytest.approx([12_300, 20_000])
    hour = whales.by_hour(wh, limited).iloc[0]
    assert hour["whale_dollars"] == pytest.approx(32_300) and hour["whale_share_of_dollars"] == pytest.approx(
        totals["whale_share_of_dollars"])
    with pytest.raises(ValueError):
        whales.Window(every_price.until, 1, 10_000, price_below=95)


def test_missing_sources_names_the_live_tables_this_warehouse_has_not_loaded(wh):
    assert whales.missing_sources(wh) == []
    wh.run("DROP VIEW stg.kalshi_live_markets")
    wh.run("DROP TABLE raw.stream_kalshi_market_details")
    assert whales.missing_sources(wh) == ["raw.stream_kalshi_market_details"]


def test_an_empty_table_has_no_newest_trade_and_a_prefix_must_be_a_prefix(wh):
    wh.run("DELETE FROM raw.stream_kalshi_trades")
    assert whales.newest_trade(wh) is None
    with pytest.raises(ValueError):
        whales.Window(until=NOON, hours=1, minimum_dollars=1, ticker_prefix="KX' OR '1'='1")
