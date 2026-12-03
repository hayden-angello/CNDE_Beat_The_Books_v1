"""Kalshi's open NFL markets, polled on a fixed interval.

Kalshi's live WebSocket needs a verified account; its REST API does not, so the quotes are read
by asking for every open market in each series every few seconds. Two outputs: `kalshi_quotes`
is one slim line per market per poll (prices, sizes, volume), and `kalshi_market_details` is the
full market object the first time a market is seen and once an hour after that, which is where
titles, strikes and settlement rules come from.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import asyncio
import json
import logging
import time
from datetime import datetime, timezone

log = logging.getLogger("stream.kalshi")

API = "https://api.elections.kalshi.com/trade-api/v2"
# quote line field -> field of Kalshi's market object
QUOTE_FIELDS = {"yes_bid": "yes_bid_dollars", "yes_ask": "yes_ask_dollars", "no_bid": "no_bid_dollars",
                "no_ask": "no_ask_dollars", "last_price": "last_price_dollars", "yes_bid_size": "yes_bid_size_fp",
                "yes_ask_size": "yes_ask_size_fp", "volume": "volume_fp", "volume_24h": "volume_24h_fp",
                "open_interest": "open_interest_fp"}
DETAILS_EVERY_SECONDS = 3600


def get(path: str, params: dict | None = None) -> dict:
    """GET with a short backoff when Kalshi says to slow down."""
    import requests

    for attempt in range(5):
        response = requests.get(f"{API}{path}", params=params, timeout=15)
        if response.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError(f"rate limited on {path}")


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def quote_line(market: dict, series: str, received_at: str) -> str:
    quote = {"received_at": received_at, "series": series, "ticker": market.get("ticker"),
             "status": market.get("status"), "updated_time": market.get("updated_time")}
    quote.update({name: number(market.get(field)) for name, field in QUOTE_FIELDS.items()})
    return json.dumps(quote, separators=(",", ":"))


def open_markets(series: str, fetch=get) -> list[dict]:
    """Every open market in a series, following the API's pages."""
    markets, cursor = [], None
    while True:
        params = {"series_ticker": series, "status": "open", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        page = fetch("/markets", params)
        markets += page.get("markets", [])
        cursor = page.get("cursor")
        if not cursor:
            return markets


async def poll(quote_writer, details_writer, series: list[str], interval: float, stop: asyncio.Event,
               fetch=get) -> None:
    """Poll until `stop` is set. A failed poll is logged and skipped; the next one runs on schedule."""
    details_written: dict[str, float] = {}
    while not stop.is_set():
        started = time.monotonic()
        for name in series:
            if stop.is_set():  # a sweep of 30+ series takes seconds: stop between series, not after the sweep
                break
            try:
                markets = await asyncio.to_thread(open_markets, name, fetch)
            except Exception as error:
                log.warning("poll of %s failed: %s", name, error)
                continue
            now = datetime.now(timezone.utc)
            received_at, time_us = now.isoformat(), int(now.timestamp() * 1_000_000)
            for market in markets:
                quote_writer.write(quote_line(market, name, received_at), time_us)
                ticker = market.get("ticker")
                if started - details_written.get(ticker, -DETAILS_EVERY_SECONDS) >= DETAILS_EVERY_SECONDS:
                    details_writer.write(json.dumps({"received_at": received_at, "series": name, "market": market},
                                                    separators=(",", ":")), time_us)
                    details_written[ticker] = started
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(0.0, interval - (time.monotonic() - started)))
        except asyncio.TimeoutError:
            pass
