"""Whale watcher (experiment): the largest trades on Kalshi's public trade tape.

The tape names no trader, so a "whale" here is a large trade, never a person. One order that takes
several resting offers prints as several trades in the same instant, so trades are first grouped into
bursts: the same market, the same side taken, the same second. A burst's size is what the taker paid:
contracts times the price of the side taken (a contract pays $1, and the two prices sum to $1).

Each function runs one query on raw.stream_kalshi_trades. The window ends at the newest trade loaded
(newest_trade), not at the clock, so a load that is 30 minutes behind never shows as an empty half hour.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import re
from dataclasses import dataclass

import pandas as pd

from warehouse.engine import Warehouse

TICKER_PREFIX = re.compile(r"[A-Z0-9]*")  # a series prefix such as KXNFL: it goes into the SQL as text


@dataclass(frozen=True)
class Window:
    """Which trades to look at, and how large a burst must be to count as a whale."""
    until: pd.Timestamp  # the newest trade to include, UTC
    hours: int  # how far back from `until`
    minimum_dollars: float  # a burst that paid at least this much is a whale
    ticker_prefix: str = ""  # "KXNFL" for the NFL markets, "" for every market

    def __post_init__(self) -> None:
        if not TICKER_PREFIX.fullmatch(self.ticker_prefix):
            raise ValueError(f"not a ticker prefix: {self.ticker_prefix!r}")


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


def summary(wh: Warehouse, window: Window) -> pd.Series:
    """One row for the window: all trading, and the part of it that came in whale bursts."""
    minimum = float(window.minimum_dollars)
    return wh.query(f"""{bursts_cte(window)}
SELECT SUM(prints) AS trades, COUNT(*) AS bursts, SUM(dollars) AS dollars,
       COUNT_IF(dollars >= {minimum}) AS whale_bursts,
       SUM(IFF(dollars >= {minimum}, dollars, 0)) AS whale_dollars,
       SUM(IFF(dollars >= {minimum}, dollars, 0)) / NULLIF(SUM(dollars), 0) AS whale_share_of_dollars,
       MAX(dollars) AS largest_dollars,
       COUNT(DISTINCT IFF(dollars >= {minimum}, ticker, NULL)) AS markets_with_a_whale
FROM bursts""").iloc[0]


def largest(wh: Warehouse, window: Window, limit: int = 200) -> pd.DataFrame:
    """The window's whale bursts, largest first. One row per market x side taken x second."""
    return wh.query(f"""{bursts_cte(window)}
SELECT traded_utc, ticker, SPLIT_PART(ticker, '-', 1) AS series, taker_side, prints, contracts,
       dollars / NULLIF(contracts, 0) AS average_price, dollars
FROM bursts
WHERE dollars >= {float(window.minimum_dollars)}
ORDER BY dollars DESC, traded_utc DESC, ticker
LIMIT {int(limit)}""")


def by_hour(wh: Warehouse, window: Window) -> pd.DataFrame:
    """One row per UTC hour of the window: dollars traded, and the dollars and count of whale bursts."""
    minimum = float(window.minimum_dollars)
    return wh.query(f"""{bursts_cte(window)}
SELECT DATE_TRUNC('hour', traded_utc) AS hour_utc, SUM(prints) AS trades, SUM(dollars) AS dollars,
       COUNT_IF(dollars >= {minimum}) AS whale_bursts,
       SUM(IFF(dollars >= {minimum}, dollars, 0)) AS whale_dollars
FROM bursts
GROUP BY DATE_TRUNC('hour', traded_utc)
ORDER BY hour_utc""")
