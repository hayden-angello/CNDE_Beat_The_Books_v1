"""Whale watcher (experiment): the largest trades on Kalshi's public trade tape.

The tape names no trader, so a "whale" here is a large trade, never a person. One order that takes
several resting offers prints as several trades in the same instant, so trades are first grouped into
bursts: the same market, the same side taken, the same second. A burst's size is what the taker paid:
contracts times the price of the side taken (a contract pays $1, and the two prices sum to $1).

The one-second rule splits an order that keeps trading into the next second, and joining seconds
together does not fix it: during a game a busy market trades every second, so the chain never ends and
many traders become one "whale". So the rule stays, and each whale also carries following_dollars: what
the same side took on the same market in the CONTEXT_SECONDS seconds after it.

picks_by_game answers what the whales took in each game: their orders added up by market and side.

Once a market has settled, each order on it has an outcome. Kalshi's result for the market ('yes' or
'no') comes from stg.kalshi_live_markets, which holds it from the hour after the game. An order on the
side that was right 'won' and is paid $1 a contract, so its profit is contracts minus dollars; an order
on the other side 'lost' its dollars. That is what the order returns if it is held to the end. The tape
does not say whether an order opened a position or closed one, and Kalshi's fee is not taken off.
record adds the outcomes up by kind of market.

Each function runs one query on raw.stream_kalshi_trades and creates nothing in the warehouse. The
window ends at the newest trade loaded (newest_trade), not at the clock, so a load that is 30 minutes
behind never shows as an empty half hour.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import re
from dataclasses import dataclass

import pandas as pd

from warehouse.engine import Warehouse

TICKER_PREFIX = re.compile(r"[A-Z0-9]*")  # a series prefix such as KXNFL: it goes into the SQL as text
SOURCES = ("raw.stream_kalshi_trades", "raw.stream_kalshi_market_details")  # the live tables read here
CONTEXT_SECONDS = 10  # how long after a whale's second the same side's other trades are added up
NEAR_CERTAIN_PRICE = 0.95  # paying this much or more for a $1 contract buys an outcome that is nearly settled
PHASES = ("before kickoff", "after kickoff")  # when an order on a game's market was placed


@dataclass(frozen=True)
class Window:
    """Which trades to look at, and how large a burst must be to count as a whale."""
    until: pd.Timestamp  # the newest trade to include, UTC
    hours: int  # how far back from `until`
    minimum_dollars: float  # a burst that paid at least this much is a whale
    ticker_prefix: str = ""  # "KXNFL" for the NFL markets, "" for every market
    price_below: float | None = None  # a burst at this average price or more is not a whale; None keeps every price

    def __post_init__(self) -> None:
        if not TICKER_PREFIX.fullmatch(self.ticker_prefix):
            raise ValueError(f"not a ticker prefix: {self.ticker_prefix!r}")
        if self.price_below is not None and not 0 < self.price_below <= 1:
            raise ValueError(f"a contract's price is between 0 and 1, not {self.price_below!r}")


def missing_sources(wh: Warehouse) -> list[str]:
    """The live tables these queries read that this warehouse has not loaded."""
    have = set(wh.query("SELECT table_name FROM information_schema.tables WHERE LOWER(table_schema) = 'raw'")
               ["table_name"].str.lower())
    return [source for source in SOURCES if source.replace("raw.", "") not in have]


def newest_trade(wh: Warehouse) -> pd.Timestamp | None:
    """When the newest loaded trade happened (UTC), or None when no trade is loaded."""
    newest = wh.scalar("SELECT MAX(created_utc) FROM raw.stream_kalshi_trades")
    return None if pd.isna(newest) else pd.Timestamp(newest)


def bursts_cte(window: Window) -> str:
    """The WITH clause every query here starts from: the window's trades, once each, grouped into bursts."""
    until = pd.Timestamp(window.until)
    since = until - pd.Timedelta(hours=int(window.hours))
    market_filter = f"AND ticker LIKE '{window.ticker_prefix}%'" if window.ticker_prefix else ""
    return f"""
WITH trades AS (
    SELECT ticker, taker_side, created_utc, contracts,
           IFF(taker_side = 'yes', yes_price, no_price) AS price
    FROM raw.stream_kalshi_trades
    WHERE created_utc > '{since:%Y-%m-%d %H:%M:%S.%f}'::TIMESTAMP_NTZ
      AND created_utc <= '{until:%Y-%m-%d %H:%M:%S.%f}'::TIMESTAMP_NTZ {market_filter}
    QUALIFY ROW_NUMBER() OVER (PARTITION BY trade_id ORDER BY received_utc) = 1
),
bursts AS (
    SELECT ticker, taker_side, DATE_TRUNC('second', created_utc) AS traded_utc,
           COUNT(*) AS prints, SUM(contracts) AS contracts, SUM(contracts * price) AS dollars
    FROM trades
    GROUP BY ticker, taker_side, DATE_TRUNC('second', created_utc)
)"""


def is_whale(window: Window) -> str:
    """The SQL test that makes a burst a whale: it paid enough, at a price under the window's limit if it has one.

    Both tests compare whole numbers: dollars in cents, the average price in hundredths of a cent. A burst's
    dollars and contracts are sums of floats, and many orders are priced at exactly the limit (every print at
    95 cents). Compared as floats, such an order lands on either side of the limit by rounding error, and
    not on the same side every time the query runs.
    """
    test = f"ROUND(dollars * 100) >= {round(float(window.minimum_dollars) * 100)}"
    if window.price_below is not None:
        test += f" AND ROUND(DIV0(dollars, contracts) * 10000) < {round(float(window.price_below) * 10000)}"
    return test


def summary(wh: Warehouse, window: Window) -> pd.Series:
    """One row for the window: all trading, and the part of it that came in whale bursts."""
    whale = is_whale(window)
    return wh.query(f"""{bursts_cte(window)}
SELECT SUM(prints) AS trades, COUNT(*) AS bursts, SUM(dollars) AS dollars,
       COUNT_IF({whale}) AS whale_bursts,
       SUM(IFF({whale}, dollars, 0)) AS whale_dollars,
       SUM(IFF({whale}, dollars, 0)) / NULLIF(SUM(dollars), 0) AS whale_share_of_dollars,
       MAX(IFF({whale}, dollars, NULL)) AS largest_dollars,
       COUNT(DISTINCT IFF({whale}, ticker, NULL)) AS markets_with_a_whale
FROM bursts""").iloc[0]


def checked_phase(phase: str | None) -> str | None:
    """phase as given, after checking it is one of PHASES or None."""
    if phase is not None and phase not in PHASES:
        raise ValueError(f"phase is one of {PHASES} or None, not {phase!r}")
    return phase


def outcome_sql(side: str, result: str) -> str:
    """SQL for how an order on `side` ended: 'won', 'lost', or NULL while the market has no yes or no result."""
    return f"CASE WHEN {result} = {side} THEN 'won' WHEN {result} IN ('yes', 'no') THEN 'lost' END"


def profit_sql(side: str, result: str, order: str = "w") -> str:
    """SQL for what an order returns if held to the end: $1 a contract when its side is right, nothing when not."""
    return (f"CASE WHEN {result} = {side} THEN {order}.contracts - {order}.dollars "
            f"WHEN {result} IN ('yes', 'no') THEN -{order}.dollars END")


def largest(wh: Warehouse, window: Window, limit: int = 200, phase: str | None = None) -> pd.DataFrame:
    """The window's whale bursts, largest first. One row per market x side taken x second.

    outcome ('won' or 'lost') and profit are empty until the market has settled yes or no.

    phase keeps only the orders placed 'before kickoff' or 'after kickoff', which leaves out every
    market with no game; None keeps them all.

    title is Kalshi's name for the market, and game, kickoff_utc and phase ('before kickoff' or
    'after kickoff') come from the game it is on. All four are empty for a market the quote capture
    does not follow, which is every market outside the per-game NFL series.
    following_dollars is what the same side took on the same market in the CONTEXT_SECONDS seconds
    after the burst's own second, inside the window.
    """
    placed_when = f"WHERE phase = '{phase}'" if checked_phase(phase) else ""
    return wh.query(f"""{bursts_cte(window)},
whales AS (
    SELECT * FROM bursts WHERE {is_whale(window)}
),
followed AS (
    SELECT w.ticker, w.taker_side, w.traded_utc, SUM(b.dollars) AS following_dollars
    FROM whales w
    JOIN bursts b ON b.ticker = w.ticker AND b.taker_side = w.taker_side
                 AND b.traded_utc > w.traded_utc
                 AND b.traded_utc <= DATEADD('second', {CONTEXT_SECONDS}, w.traded_utc)
    GROUP BY w.ticker, w.taker_side, w.traded_utc
),
described AS (
    SELECT w.traded_utc, w.ticker, SPLIT_PART(w.ticker, '-', 1) AS series, l.title,
           g.away_team || ' at ' || g.home_team AS game, g.kickoff_utc,
           CASE WHEN g.kickoff_utc IS NULL THEN NULL
                WHEN w.traded_utc < g.kickoff_utc THEN 'before kickoff' ELSE 'after kickoff' END AS phase,
           w.taker_side, w.prints, w.contracts, w.dollars / NULLIF(w.contracts, 0) AS average_price, w.dollars,
           COALESCE(f.following_dollars, 0) AS following_dollars,
           {outcome_sql('w.taker_side', 'l.result')} AS outcome,
           {profit_sql('w.taker_side', 'l.result')} AS profit
    FROM whales w
    LEFT JOIN followed f ON f.ticker = w.ticker AND f.taker_side = w.taker_side AND f.traded_utc = w.traded_utc
    LEFT JOIN stg.kalshi_live_markets l ON l.ticker = w.ticker
    LEFT JOIN mart.dim_market m ON m.ticker = w.ticker
    LEFT JOIN mart.dim_game g ON g.game_key = m.game_key
)
SELECT *
FROM described
{placed_when}
ORDER BY dollars DESC, traded_utc DESC, ticker
LIMIT {int(limit)}""")


def picks_by_game(wh: Warehouse, window: Window, phase: str | None = None, per_game: int = 5) -> pd.DataFrame:
    """What the whales took in each NFL game: the game's largest picks, newest kickoff first.

    A pick is a market and the side taken on it, with every whale order on it in the window added
    up. Each game has a winner market for each team, so No on one team is a bet on the other and is
    counted there. The two are the same bet unless the game ends in a tie.
    phase keeps only the orders placed 'before kickoff' or 'after kickoff'; None keeps both.
    outcome is how the pick's orders ended ('won', 'lost', or 'mixed' when a tie settles a No on one
    team and a Yes on the other differently) and profit is their profits added up. Both are empty until
    the market has settled.
    One row per game x pick, the per_game largest by dollars. game_orders, game_dollars and
    game_picks cover every pick in the game, not only the rows returned. all_games, all_orders and
    all_dollars cover every game, and are the same on every row.
    Markets with no game (a season award, anything outside the NFL) are not here.
    """
    placed_when = f"WHERE phase = '{phase}'" if checked_phase(phase) else ""
    return wh.query(f"""{bursts_cte(window)},
whales AS (
    SELECT * FROM bursts WHERE {is_whale(window)}
),
placed AS (
    SELECT g.game_key, g.away_team, g.home_team, g.kickoff_utc, w.traded_utc, w.dollars, w.contracts,
           IFF(m.series = 'KXNFLGAME' AND w.taker_side = 'no' AND other.ticker IS NOT NULL, other.ticker, w.ticker)
               AS pick_ticker,
           IFF(m.series = 'KXNFLGAME' AND w.taker_side = 'no' AND other.ticker IS NOT NULL, 'yes', w.taker_side)
               AS pick_side,
           IFF(w.traded_utc < g.kickoff_utc, 'before kickoff', 'after kickoff') AS phase,
           {outcome_sql('w.taker_side', 'own.result')} AS outcome,
           {profit_sql('w.taker_side', 'own.result')} AS profit
    FROM whales w
    JOIN mart.dim_market m ON m.ticker = w.ticker
    JOIN mart.dim_game g ON g.game_key = m.game_key
    LEFT JOIN mart.dim_market other ON m.series = 'KXNFLGAME' AND other.series = 'KXNFLGAME'
                                   AND other.event_ticker = m.event_ticker AND other.ticker <> m.ticker
    LEFT JOIN stg.kalshi_live_markets own ON own.ticker = w.ticker
),
picks AS (
    SELECT game_key, away_team, home_team, kickoff_utc, pick_ticker, pick_side,
           COUNT(*) AS orders, SUM(dollars) AS dollars, SUM(dollars) / NULLIF(SUM(contracts), 0) AS average_price,
           MAX(dollars) AS largest_order, MAX(traded_utc) AS last_order_utc,
           CASE WHEN MIN(outcome) = MAX(outcome) THEN MIN(outcome) WHEN MIN(outcome) IS NOT NULL THEN 'mixed' END
               AS outcome,
           SUM(profit) AS profit
    FROM placed
    {placed_when}
    GROUP BY game_key, away_team, home_team, kickoff_utc, pick_ticker, pick_side
),
ranked AS (
    SELECT p.*, SUM(p.orders) OVER (PARTITION BY p.game_key) AS game_orders,
           SUM(p.dollars) OVER (PARTITION BY p.game_key) AS game_dollars,
           COUNT(*) OVER (PARTITION BY p.game_key) AS game_picks,
           COUNT(DISTINCT p.game_key) OVER () AS all_games, SUM(p.orders) OVER () AS all_orders,
           SUM(p.dollars) OVER () AS all_dollars,
           ROW_NUMBER() OVER (PARTITION BY p.game_key ORDER BY p.dollars DESC, p.pick_ticker, p.pick_side) AS rank_in_game
    FROM picks p
)
SELECT r.away_team || ' at ' || r.home_team AS game, r.kickoff_utc, r.all_games, r.all_orders, r.all_dollars,
       r.game_orders, r.game_dollars, r.game_picks, r.rank_in_game, r.pick_side, l.title,
       SPLIT_PART(r.pick_ticker, '-', 1) AS series, r.pick_ticker AS ticker, r.orders, r.dollars, r.average_price,
       r.largest_order, r.last_order_utc, r.outcome, r.profit
FROM ranked r
LEFT JOIN stg.kalshi_live_markets l ON l.ticker = r.pick_ticker
WHERE r.rank_in_game <= {int(per_game)}
ORDER BY r.kickoff_utc DESC, game, r.rank_in_game""")


def record(wh: Warehouse, window: Window, phase: str | None = None) -> pd.DataFrame:
    """How the window's whale orders ended, added up by kind of market (the ticker's series).

    orders, won and lost count the orders whose market has settled yes or no. not_settled counts the rest:
    a game still to be played, a result not loaded yet, or a market Kalshi settled another way.
    paid_out_rate is the share of the contracts bought that paid their $1. It reads against break_even,
    the average price paid for a contract: both are per contract, so profit is their difference times the
    contracts bought. win_rate is the share of orders that won, whatever their size, so it does not read
    against break_even: a few large losing orders can outweigh many small winning ones.
    profit is dollars returned minus dollars paid, before Kalshi's fee, and return_on_dollars is profit
    over dollars_paid.
    The all_ columns are the same sums over every series, and are the same on every row.
    One row per series with a whale order in the window, the most dollars settled first.
    """
    placed_when = f"WHERE phase = '{phase}'" if checked_phase(phase) else ""
    return wh.query(f"""{bursts_cte(window)},
whales AS (
    SELECT * FROM bursts WHERE {is_whale(window)}
),
judged AS (
    SELECT SPLIT_PART(w.ticker, '-', 1) AS series, w.traded_utc, w.dollars, w.contracts,
           CASE WHEN g.kickoff_utc IS NULL THEN NULL
                WHEN w.traded_utc < g.kickoff_utc THEN 'before kickoff' ELSE 'after kickoff' END AS phase,
           {outcome_sql('w.taker_side', 'l.result')} AS outcome,
           {profit_sql('w.taker_side', 'l.result')} AS profit
    FROM whales w
    LEFT JOIN stg.kalshi_live_markets l ON l.ticker = w.ticker
    LEFT JOIN mart.dim_market m ON m.ticker = w.ticker
    LEFT JOIN mart.dim_game g ON g.game_key = m.game_key
),
by_series AS (
    SELECT series, COUNT(outcome) AS orders, COUNT_IF(outcome = 'won') AS won, COUNT_IF(outcome = 'lost') AS lost,
           COUNT_IF(outcome IS NULL) AS not_settled,
           COALESCE(SUM(IFF(outcome IS NULL, NULL, dollars)), 0) AS dollars_paid,
           COALESCE(SUM(IFF(outcome IS NULL, NULL, contracts)), 0) AS contracts,
           COALESCE(SUM(IFF(outcome = 'won', contracts, NULL)), 0) AS contracts_paid_out,
           COALESCE(SUM(profit), 0) AS profit,
           MIN(traded_utc) AS first_order_utc, MAX(traded_utc) AS last_order_utc
    FROM judged
    {placed_when}
    GROUP BY series
)
SELECT series, orders, won, lost, DIV0(won, orders) AS win_rate,
       DIV0(contracts_paid_out, contracts) AS paid_out_rate, DIV0(dollars_paid, contracts) AS break_even,
       dollars_paid, profit, DIV0(profit, dollars_paid) AS return_on_dollars, not_settled,
       SUM(orders) OVER () AS all_orders, SUM(won) OVER () AS all_won, SUM(lost) OVER () AS all_lost,
       DIV0(SUM(won) OVER (), SUM(orders) OVER ()) AS all_win_rate,
       DIV0(SUM(contracts_paid_out) OVER (), SUM(contracts) OVER ()) AS all_paid_out_rate,
       DIV0(SUM(dollars_paid) OVER (), SUM(contracts) OVER ()) AS all_break_even,
       SUM(dollars_paid) OVER () AS all_dollars_paid, SUM(profit) OVER () AS all_profit,
       DIV0(SUM(profit) OVER (), SUM(dollars_paid) OVER ()) AS all_return_on_dollars,
       SUM(not_settled) OVER () AS all_not_settled,
       MIN(first_order_utc) OVER () AS first_order_utc, MAX(last_order_utc) OVER () AS last_order_utc
FROM by_series
ORDER BY dollars_paid DESC, series""")
