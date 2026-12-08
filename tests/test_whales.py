"""The whale watcher's queries (warehouse/whales.py), on a handful of trades in a local DuckDB warehouse."""
import pandas as pd
import pytest

from warehouse import SQL_DIR, whales
from warehouse.engine import Warehouse

NFL = "KXNFLGAME-26DEC07BUFKC-BUF"
NFL_OTHER_TEAM = "KXNFLGAME-26DEC07BUFKC-KC"
NFL_YARDS = "KXNFLRECYDS-26DEC07BUFKC-KCTKELCE87-50"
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
    warehouse.run("CREATE TABLE mart.dim_market (ticker VARCHAR, series VARCHAR, event_ticker VARCHAR, game_key INTEGER)")
    warehouse.run("CREATE TABLE mart.dim_game (game_key INTEGER, away_team VARCHAR, home_team VARCHAR, kickoff_utc TIMESTAMP)")
    warehouse.conn.execute("INSERT INTO mart.dim_game VALUES (7, 'BUF', 'KC', ?)", [KICKOFF])
    markets = [(NFL, 30, "Buffalo"), (NFL, 1, "Buffalo wins"), (NFL_OTHER_TEAM, 1, "Kansas City wins"),
               (NFL_YARDS, 1, "Travis Kelce: 50+ receiving yards")]
    for ticker, hours_before, title in markets:
        series, event = ticker.split("-")[0], "-".join(ticker.split("-")[:2])
        warehouse.conn.execute(
            "INSERT INTO raw.stream_kalshi_market_details VALUES (?, ?, ?, ?, ?, '', 'active', '', 'structured', NULL, ?, ?, "
            "0, 'part-1')",
            [NOON - pd.Timedelta(hours=hours_before), series, ticker, event, title, NOON - pd.Timedelta(days=7),
             NOON + pd.Timedelta(days=3)])
        if hours_before == 1:
            warehouse.conn.execute("INSERT INTO mart.dim_market VALUES (?, ?, ?, 7)", [ticker, series, event])
    warehouse.run((SQL_DIR / "staging" / "04_kalshi_live_markets.sql").read_text(encoding="utf-8"))
    yield warehouse
    warehouse.close()


def settle(warehouse, ticker: str, title: str, result: str) -> None:
    """Land the line the capture writes once Kalshi has settled a market: its newest details, with the result."""
    series, event = ticker.split("-")[0], "-".join(ticker.split("-")[:2])
    warehouse.conn.execute(
        "INSERT INTO raw.stream_kalshi_market_details VALUES (?, ?, ?, ?, ?, '', 'finalized', ?, 'structured', NULL, ?, ?, "
        "0, 'part-9')",
        [NOON + pd.Timedelta(hours=5), series, ticker, event, title, result, NOON - pd.Timedelta(days=7),
         NOON + pd.Timedelta(hours=4)])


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
    assert whales.picks_by_game(wh, limited)["dollars"].tolist() == pytest.approx([12_300])   # not the 99-cent order
    with pytest.raises(ValueError):
        whales.Window(every_price.until, 1, 10_000, price_below=95)


def test_picks_add_up_the_orders_on_each_side_and_a_no_on_one_team_counts_for_the_other(wh):
    insert(wh, rows_of([
        ("kc-yes", NFL_OTHER_TEAM, 100.0, 0.60, 25_000, "yes"),     # $15,000 on Kansas City
        ("buf-no", NFL, 200.0, 0.38, 50_000, "no"),                 # No on Buffalo at 62 cents: $31,000 on Kansas City
        ("kelce-no", NFL_YARDS, 300.0, 0.30, 20_000, "no"),         # $14,000 against 50+ yards: it stays a No
        ("kelce-small", NFL_YARDS, 310.0, 0.30, 100, "no"),         # $70: not a whale, so not in the pick
    ]))
    found = whales.picks_by_game(wh, last_hour(wh, 10_000))
    assert found["game"].unique().tolist() == ["BUF at KC"]                     # the Bitcoin whale is in no game
    assert found["rank_in_game"].tolist() == [1, 2, 3]
    kansas_city, kelce, buffalo = (row for _, row in found.iterrows())
    assert (kansas_city["title"], kansas_city["pick_side"], kansas_city["orders"]) == ("Kansas City wins", "yes", 2)
    assert kansas_city["dollars"] == pytest.approx(46_000) and kansas_city["largest_order"] == pytest.approx(31_000)
    assert kansas_city["average_price"] == pytest.approx(46_000 / 75_000)       # dollars paid over contracts bought
    assert (kelce["title"], kelce["pick_side"], kelce["series"]) == ("Travis Kelce: 50+ receiving yards", "no", "KXNFLRECYDS")
    assert kelce["dollars"] == pytest.approx(14_000)
    assert (buffalo["title"], buffalo["dollars"]) == ("Buffalo wins", pytest.approx(12_300))
    assert set(found["game_orders"]) == {4} and set(found["game_picks"]) == {3}
    assert found["game_dollars"].iloc[0] == pytest.approx(46_000 + 14_000 + 12_300)
    # Asking for fewer picks a game shortens the list; the game's totals still cover every pick.
    top = whales.picks_by_game(wh, last_hour(wh, 10_000), per_game=1)
    assert top["title"].tolist() == ["Kansas City wins"] and top["game_dollars"].iloc[0] == pytest.approx(72_300)
    # One game here, so the totals over every game are that game's.
    assert (top["all_games"].iloc[0], top["all_orders"].iloc[0]) == (1, 4)
    assert top["all_dollars"].iloc[0] == pytest.approx(72_300)


def test_picks_can_be_limited_to_orders_placed_before_or_after_kickoff(wh):
    insert(wh, rows_of([("in-game", NFL_OTHER_TEAM, 2 * 3600.0, 0.50, 30_000, "yes")]))  # $15,000, an hour after kickoff
    window = whales.Window(until=whales.newest_trade(wh), hours=3, minimum_dollars=10_000)
    assert whales.picks_by_game(wh, window)["title"].tolist() == ["Kansas City wins", "Buffalo wins"]
    assert whales.picks_by_game(wh, window, "before kickoff")["title"].tolist() == ["Buffalo wins"]
    after = whales.picks_by_game(wh, window, "after kickoff")
    assert after["title"].tolist() == ["Kansas City wins"] and after["game_orders"].tolist() == [1]
    with pytest.raises(ValueError):
        whales.picks_by_game(wh, window, "halftime")
    # The list of single orders takes the same limit. The Bitcoin whale is on no game, so it is in neither half.
    assert whales.largest(wh, window)["ticker"].tolist() == [BITCOIN, NFL_OTHER_TEAM, NFL]
    assert whales.largest(wh, window, phase="before kickoff")["ticker"].tolist() == [NFL]
    assert whales.largest(wh, window, phase="after kickoff")["ticker"].tolist() == [NFL_OTHER_TEAM]
    with pytest.raises(ValueError):
        whales.largest(wh, window, phase="halftime")


def test_a_settled_market_says_how_each_whale_order_on_it_ended(wh):
    insert(wh, rows_of([
        ("kc-yes", NFL_OTHER_TEAM, 100.0, 0.60, 25_000, "yes"),     # $15,000 on Kansas City
        ("buf-no", NFL, 200.0, 0.38, 50_000, "no"),                 # No on Buffalo at 62 cents: $31,000 on Kansas City
        ("kelce-no", NFL_YARDS, 300.0, 0.30, 20_000, "no"),         # $14,000 on a market that has not settled
    ]))
    window = last_hour(wh, 10_000)
    assert whales.largest(wh, window)["outcome"].isna().all()                   # nothing has settled yet
    assert whales.record(wh, window)["all_orders"].iloc[0] == 0
    settle(wh, NFL, "Buffalo wins", "yes")                                      # Buffalo won the game
    # Kansas City's pick now holds a settled order (the No on Buffalo) and one that is not (the Yes on its own
    # market). A pick is not called lost on part of it.
    half = whales.picks_by_game(wh, window).set_index("title").loc["Kansas City wins"]
    assert pd.isna(half["outcome"]) and pd.isna(half["profit"]) and half["orders"] == 2
    settle(wh, NFL_OTHER_TEAM, "Kansas City wins", "no")

    orders = whales.largest(wh, window).set_index(["ticker", "taker_side"])
    sweep = orders.loc[(NFL, "yes")]                                            # 30,000 contracts for $12,300
    assert sweep["outcome"] == "won" and sweep["profit"] == pytest.approx(30_000 - 12_300)
    assert orders.loc[(NFL, "no"), "outcome"] == "lost" and orders.loc[(NFL, "no"), "profit"] == pytest.approx(-31_000)
    assert orders.loc[(NFL_OTHER_TEAM, "yes"), "profit"] == pytest.approx(-15_000)
    assert pd.isna(orders.loc[(NFL_YARDS, "no"), "outcome"]) and pd.isna(orders.loc[(BITCOIN, "no"), "profit"])
    assert orders["title"].notna().sum() == 4                                   # the settled line kept the names

    picks = whales.picks_by_game(wh, window).set_index("title")
    assert picks.loc["Buffalo wins", "outcome"] == "won"
    # Kansas City: the Yes on it and the No on Buffalo counted with it both lost.
    kansas_city = picks.loc["Kansas City wins"]
    assert kansas_city["outcome"] == "lost" and kansas_city["profit"] == pytest.approx(-46_000)
    assert pd.isna(picks.loc["Travis Kelce: 50+ receiving yards", "outcome"])

    found = whales.record(wh, window).set_index("series")
    winner = found.loc["KXNFLGAME"]
    assert (winner["orders"], winner["won"], winner["lost"], winner["not_settled"]) == (3, 1, 2, 0)
    assert winner["win_rate"] == pytest.approx(1 / 3)
    assert winner["dollars_paid"] == pytest.approx(12_300 + 31_000 + 15_000)
    assert winner["break_even"] == pytest.approx(58_300 / 105_000)              # dollars paid over contracts bought
    assert winner["paid_out_rate"] == pytest.approx(30_000 / 105_000)           # only the sweep's contracts paid
    assert winner["profit"] == pytest.approx(17_700 - 46_000)
    # Per contract, what paid out minus what was paid is the profit: the two rates are like for like.
    assert (winner["paid_out_rate"] - winner["break_even"]) * 105_000 == pytest.approx(winner["profit"])
    assert winner["return_on_dollars"] == pytest.approx(-28_300 / 58_300)
    assert (found.loc["KXNFLRECYDS", "orders"], found.loc["KXNFLRECYDS", "not_settled"]) == (0, 1)
    assert found.index[0] == "KXNFLGAME"                                        # the most dollars settled first
    # The totals cover every series and are on every row: the yards market and Bitcoin are the two not settled.
    assert set(found["all_orders"]) == {3} and set(found["all_not_settled"]) == {2}
    assert found["all_profit"].iloc[0] == pytest.approx(-28_300)
    assert found["all_win_rate"].iloc[0] == pytest.approx(1 / 3)
    assert found["all_paid_out_rate"].iloc[0] == pytest.approx(30_000 / 105_000)
    assert pd.isna(found.loc["KXNFLRECYDS", "paid_out_rate"])                   # nothing settled: no rate, not 0%
    # The same orders by game: one game, the same sums, with the unsettled yards order counted beside them.
    by_game = whales.record_by_game(wh, window)
    assert list(by_game["game"]) == ["BUF at KC"]
    game = by_game.iloc[0]
    assert (game["orders"], game["won"], game["lost"], game["not_settled"]) == (3, 1, 2, 1)
    assert game["profit"] == pytest.approx(-28_300) and game["dollars_paid"] == pytest.approx(58_300)
    assert (game["paid_out_rate"] - game["break_even"]) * 105_000 == pytest.approx(game["profit"])
    assert whales.record_by_game(wh, window, "after kickoff").empty
    # Before kickoff only: every order here was placed in the hour before the game, and Bitcoin has no game.
    before = whales.record(wh, window, "before kickoff")
    assert sorted(before["series"]) == ["KXNFLGAME", "KXNFLRECYDS"] and before["all_not_settled"].iloc[0] == 1
    with pytest.raises(ValueError):
        whales.record(wh, window, "halftime")


def test_an_order_priced_at_exactly_the_limit_is_always_left_out(wh):
    # Five prints at 95 cents in one second: one order of $22,345.29 at exactly 95 cents. Added up as floats,
    # these dollars come to a hair under 0.95 times these contracts, and the second set to a hair over, so a
    # float comparison shows one and hides the other. Neither is under 95 cents.
    a_hair_under = [8810.04, 1372.66, 7867.75, 3316.87, 2154.04]
    a_hair_over = [4911.7, 1313.66, 6345.73, 7116.57, 5584.21]
    insert(wh, rows_of([(f"under-{i}", NFL, 400.0, 0.95, contracts, "yes") for i, contracts in enumerate(a_hair_under)]
                       + [(f"over-{i}", NFL_OTHER_TEAM, 400.0, 0.95, contracts, "yes")
                          for i, contracts in enumerate(a_hair_over)]))
    window = whales.Window(until=whales.newest_trade(wh), hours=1, minimum_dollars=10_000, price_below=0.95)
    at_the_limit = whales.largest(wh, window)
    assert not (at_the_limit["traded_utc"] == NOON + pd.Timedelta(seconds=400)).any()
    # With no price limit both are whale orders, and one cent more of limit lets both in.
    for price_below in (None, 0.96):
        window = whales.Window(until=whales.newest_trade(wh), hours=1, minimum_dollars=10_000, price_below=price_below)
        found = whales.largest(wh, window)
        assert (found["traded_utc"] == NOON + pd.Timedelta(seconds=400)).sum() == 2
    # The size test is in cents too: an order of exactly its own dollars is a whale at that minimum.
    dollars = float(found.loc[found["ticker"] == NFL, "dollars"].iloc[0])
    window = whales.Window(until=whales.newest_trade(wh), hours=1, minimum_dollars=round(dollars, 2))
    assert NFL in set(whales.largest(wh, window)["ticker"])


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
