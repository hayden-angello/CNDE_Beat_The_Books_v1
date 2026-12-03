"""Every trade on Kalshi, read from the public trade tape a few seconds after it happens.

GET /markets/trades with no ticker returns the trades of every market, newest first, and `min_ts` and
`max_ts` (whole Unix seconds) limit it to a window. Each read asks for everything since the last
read, less OVERLAP_SECONDS, follows the pages to the start of the window, drops the trade ids already
written and writes the rest oldest first, one slim line per trade (`kalshi_trades`).

A quote is gone once the price moves, but a trade can be asked for again later. So the time of the
newest trade in each landed part is saved, and a restart reads on from there: a redeploy leaves no gap.
After a long outage the tape is read WINDOW_SECONDS at a time, which keeps the catch-up's memory small.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone

from stream.kalshi import get, number

log = logging.getLogger("stream.kalshi_trades")

POSITION_KEY = "_state/kalshi_trades_position"  # microseconds: the newest trade in the last landed part
POLL_SECONDS = 2.0
# min_ts is whole seconds, so each read starts a little before the last one ended. Reading one window
# twice, 30 s apart, showed no trade appearing late (Dec 3, 2026); the ids already written are dropped.
OVERLAP_SECONDS = 2
WINDOW_SECONDS = 60  # the most tape read at once while catching up
MAX_CATCH_UP_SECONDS = 24 * 3600  # older trades can still be backfilled from the same public API
PAGE_SIZE = 1000  # the API's largest page
# trade line field -> field of Kalshi's trade object, read as a number
NUMBER_FIELDS = {"yes_price": "yes_price_dollars", "no_price": "no_price_dollars", "contracts": "count_fp"}
TEXT_FIELDS = ["trade_id", "ticker", "created_time", "taker_side", "taker_book_side", "taker_outcome_side",
               "is_block_trade"]
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def created_us(trade: dict) -> int | None:
    """When the trade happened, in microseconds since 1970, or None if the trade has no readable time."""
    try:
        when = datetime.fromisoformat(trade["created_time"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, ValueError):
        return None
    return (when - EPOCH) // timedelta(microseconds=1)


def trade_line(trade: dict, received_at: str) -> str:
    line = {"received_at": received_at}
    line.update({name: trade.get(name) for name in TEXT_FIELDS})
    line.update({name: number(trade.get(field)) for name, field in NUMBER_FIELDS.items()})
    return json.dumps(line, separators=(",", ":"))


def trades_between(start_s: int, end_s: int, fetch=get) -> list[dict]:
    """Every trade the tape shows from start_s to end_s, following the API's pages."""
    trades, cursor = [], None
    while True:
        params = {"limit": PAGE_SIZE, "min_ts": start_s, "max_ts": end_s}
        if cursor:
            params["cursor"] = cursor
        page = fetch("/markets/trades", params)
        trades += page.get("trades", [])
        cursor = page.get("cursor")
        if not cursor or not page.get("trades"):
            return trades


async def pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


def starting_point(saved: str | None, now: float) -> float:
    """Where reading starts, in seconds: the saved position, or now when nothing was saved."""
    if not (saved and saved.strip().isdigit()):
        return now
    position = int(saved) / 1_000_000
    if position < now - MAX_CATCH_UP_SECONDS:
        log.warning("the saved trade position is %.1f h old; reading from %.0f h back, so the trades before that "
                    "are not captured (they can still be backfilled)", (now - position) / 3600,
                    MAX_CATCH_UP_SECONDS / 3600)
        return now - MAX_CATCH_UP_SECONDS
    log.info("resuming the trade tape from %s", datetime.fromtimestamp(position, timezone.utc).isoformat())
    return position


async def follow(writer, sink, stop: asyncio.Event, interval: float = POLL_SECONDS, fetch=get) -> None:
    """Write every new trade until `stop` is set. A failed read is logged and retried from the same point."""
    read_to = starting_point(await asyncio.to_thread(sink.get_text, POSITION_KEY), time.time())
    seen: dict[str, int] = {}  # trade_id -> created time (us), for the trades the next read can return again
    while not stop.is_set():
        start_s = int(read_to) - OVERLAP_SECONDS
        end_s = min(start_s + WINDOW_SECONDS, int(time.time()))
        try:
            trades = await asyncio.to_thread(trades_between, start_s, end_s, fetch)
        except Exception as error:
            log.warning("reading trades from %d to %d failed, will retry: %s", start_s, end_s, error)
            await pause(stop, interval)
            continue
        received_at = datetime.now(timezone.utc)
        received_us = (received_at - EPOCH) // timedelta(microseconds=1)
        fresh = [trade for trade in trades if not trade.get("trade_id") or trade["trade_id"] not in seen]
        for trade in sorted(fresh, key=lambda t: created_us(t) or received_us):
            when = created_us(trade)
            writer.write(trade_line(trade, received_at.isoformat()), when)
            if trade.get("trade_id"):  # a trade without an id cannot be matched again, so it is never skipped
                seen[trade["trade_id"]] = received_us if when is None else when
        read_to = max(read_to, end_s)
        keep_from = (int(read_to) - OVERLAP_SECONDS - 1) * 1_000_000
        seen = {trade_id: when for trade_id, when in seen.items() if when >= keep_from}
        if end_s >= int(time.time()) - 1:  # caught up: wait for new trades
            await pause(stop, interval)
