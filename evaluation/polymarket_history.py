"""Polymarket's past NFL game events and the whole trade tape of each game's moneyline market, from the public APIs.

Run:
    python -m evaluation.polymarket_history

Our own collector (stream/polymarket.py) started on Dec 8, 2026, so it holds no played game. This module reads
the past instead, for test 8 (does Polymarket's price add anything to Kalshi's?), and writes under
data/polymarket_history/ (git-ignored):

  events.parquet   One row per NFL game event whose end time is from 2025-09-01 to now: the event, its moneyline
                   market (the market whose slug is the event's slug) and both outcomes' names, tokens and final
                   prices. Events are listed one week at a time, 50 to a page, until an empty page.
  trades.parquet   One row per trade on those markets (data-api /v2/trades, condition=<conditionId>,
                   takerOnly=true: one row per trade, from the side that took liquidity), oldest first. No wallet
                   or profile field is written.
  trades/          One file per market, the resumable part: a market whose file exists is not read again.
  run.json         Requests, seconds and counts of this run.
  HISTORY_READY    Written last.

Why trades and not /v2/prices-history: its 10-minute buckets reach back only about two months, the 2025
season has 12-hour points only, and every answer ends with a point stamped inside the window that carries
the market's final, resolved price (Dec 10, 2026).

The tape takes no time filter and no offset: a page is the newest 1,000 rows before a signed cursor. A closed
market's tape no longer changes, so it is read from the newest page back until a page says there is no more.
A page that hands back the cursor it was asked with stops the run with an error.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Callable

import pandas as pd
import requests

from ingest import REPO_ROOT
from stream.polymarket import DATA_TRADES, GAMMA_EVENTS, moment, request_json

log = logging.getLogger("evaluation.polymarket_history")

HISTORY = REPO_ROOT / "data" / "polymarket_history"
TRADE_PARTS = HISTORY / "trades"
FIRST_DAY = datetime(2025, 9, 1, tzinfo=timezone.utc)
WINDOW = timedelta(days=7)
EVENTS_PER_PAGE = 50  # a larger limit is refused unless gzip is accepted
TRADES_PER_PAGE = 1000
MAX_PAGES_PER_MARKET = 500  # half a million trades; a tape this long is logged and kept as read
SECONDS_BETWEEN_REQUESTS = 0.125  # across all workers: at most 8 requests a second
WORKERS = 4
GAME_SLUG = re.compile(r"^nfl-[a-z]+-[a-z]+-\d{4}-\d{2}-\d{2}$")
TRADE_COLUMNS = ["condition_id", "token_id", "outcome", "outcome_index", "side", "size", "price", "trade_utc",
                 "transaction_hash"]

pace_lock = threading.Lock()
pace = {"next_at": 0.0, "requests": 0, "http_429": 0}


def paced_send(method: str, url: str, **kwargs) -> requests.Response:
    """requests.request, started at most once every SECONDS_BETWEEN_REQUESTS over all threads; counts every
    request and logs every 429."""
    with pace_lock:
        wait = pace["next_at"] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        pace["next_at"] = time.monotonic() + SECONDS_BETWEEN_REQUESTS
        pace["requests"] += 1
    response = requests.request(method, url, **kwargs)
    if response.status_code == 429:
        with pace_lock:
            pace["http_429"] += 1
        log.warning("HTTP 429 from %s (Retry-After %r)", url, response.headers.get("Retry-After"))
    return response


def fetch_events(params: dict) -> list[dict]:
    return request_json("GET", GAMMA_EVENTS, params=params, send=paced_send)


def fetch_trades(params: dict) -> dict:
    return request_json("GET", DATA_TRADES, params=params, send=paced_send)


def utc_text(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_window(window_start: datetime, window_end: datetime, fetch: Callable[[dict], list[dict]]) -> list[dict]:
    """Every closed NFL event whose end time is in [window_start, window_end], paged by offset to an empty page."""
    events, offset = [], 0
    while True:
        page = fetch({"tag_slug": "nfl", "closed": "true", "end_date_min": utc_text(window_start),
                      "end_date_max": utc_text(window_end), "limit": EVENTS_PER_PAGE, "offset": offset})
        if not page:
            return events
        events.extend(page)
        offset += len(page)


def moneyline_market(event: dict) -> dict | None:
    """The event's market whose slug is the event's own slug (the game's moneyline), or None."""
    return next((market for market in event.get("markets") or [] if market.get("slug") == event.get("slug")), None)


def text_list(value) -> list:
    """Gamma sends `outcomes`, `outcomePrices` and `clobTokenIds` as JSON lists written as text."""
    return json.loads(value) if isinstance(value, str) else list(value or [])


def drop_reason(event: dict) -> str | None:
    """Why an event is not a game event with a two-outcome moneyline market, or None when it is one."""
    if not GAME_SLUG.match(event.get("slug") or ""):
        return "not a game slug"
    market = moneyline_market(event)
    if market is None:
        return "no moneyline market"
    if len(text_list(market.get("outcomes"))) != 2 or len(text_list(market.get("clobTokenIds"))) != 2:
        return "not two outcomes"
    return None


def event_row(event: dict) -> dict:
    """One events.parquet row for a game event that drop_reason accepts."""
    market = moneyline_market(event)
    names, tokens = text_list(market["outcomes"]), text_list(market["clobTokenIds"])
    prices = text_list(market.get("outcomePrices")) or [None, None]
    row = {"event_id": str(event["id"]), "slug": event["slug"], "end_utc": moment(event.get("endDate")),
           "game_start_utc": moment(market.get("gameStartTime")) or moment(event.get("gameStartTime")),
           "market_id": str(market.get("id")), "condition_id": market.get("conditionId"),
           "volume": float(market.get("volume") or 0)}
    for index in range(2):
        row[f"outcome_{index}_name"] = names[index]
        row[f"outcome_{index}_token_id"] = str(tokens[index])
        row[f"outcome_{index}_final_price"] = None if prices[index] is None else float(prices[index])
    return row


def list_game_events(until: datetime, fetch: Callable[[dict], list[dict]]) -> pd.DataFrame:
    """Every game event from FIRST_DAY to `until`, one row each; every dropped event is logged with its reason."""
    rows, seen = {}, set()
    window_start = FIRST_DAY
    while window_start < until:
        window_end = min(window_start + WINDOW, until) - timedelta(seconds=1)
        events = list_window(window_start, window_end, fetch)
        games = 0
        for event in events:
            if str(event["id"]) in seen:
                log.info("event %s %s listed again in a later window; kept once", event["id"], event.get("slug"))
                continue
            seen.add(str(event["id"]))
            reason = drop_reason(event)
            if reason:
                log.info("dropped event %s %s: %s", event["id"], event.get("slug"), reason)
                continue
            rows[str(event["id"])] = event_row(event)
            games += 1
        log.info("window %s to %s: %d events, %d games", utc_text(window_start), utc_text(window_end), len(events),
                 games)
        window_start += WINDOW
    frame = pd.DataFrame(list(rows.values()))
    for column in ("end_utc", "game_start_utc"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    log.info("game events: %d rows x %d columns from %d listed events", *frame.shape, len(seen))
    return frame


def read_market_tape(condition_id: str, fetch: Callable[[dict], dict]) -> tuple[list[dict], bool]:
    """Every taker trade of one market, newest first, and whether the page cap stopped the read."""
    rows, cursor = [], None
    for _ in range(MAX_PAGES_PER_MARKET):
        params = {"condition": condition_id, "limit": TRADES_PER_PAGE, "takerOnly": "true"}
        if cursor:
            params["cursor"] = cursor
        body = fetch(params)
        page = body.get("data") or []
        rows.extend(page)
        pagination = body.get("pagination") or {}
        next_cursor = pagination.get("next_cursor")
        if not page or not pagination.get("has_more") or not next_cursor:
            return rows, False
        if next_cursor == cursor:
            raise RuntimeError(f"trades of {condition_id}: a page handed back the cursor it was asked with")
        cursor = next_cursor
    log.warning("trades of %s: stopped at the cap of %d pages (%d rows read); the older trades are not read",
                condition_id, MAX_PAGES_PER_MARKET, len(rows))
    return rows, True


def trade_frame(condition_id: str, rows: list[dict]) -> pd.DataFrame:
    """The kept fields of one market's trades, oldest first. Rows of another market are logged and left out."""
    frame = pd.DataFrame(rows, columns=["condition_id", "token_id", "outcome", "outcome_index", "side", "size",
                                        "price", "timestamp", "transaction_hash"])
    other = frame["condition_id"] != condition_id
    if other.any():
        log.warning("trades of %s: left out %d rows of another market", condition_id, int(other.sum()))
    frame = frame[~other].iloc[::-1].reset_index(drop=True)  # the tape is newest first
    frame["trade_utc"] = pd.to_datetime(frame["timestamp"].astype("int64"), unit="s", utc=True)
    return frame.astype({"token_id": str, "outcome": str, "side": str, "size": float, "price": float,
                         "outcome_index": "int64"})[TRADE_COLUMNS]


def download_market(condition_id: str) -> dict:
    """Read one market's tape into its part file, unless the file is already there."""
    path = TRADE_PARTS / f"{condition_id}.parquet"
    if path.exists():
        return {"condition_id": condition_id, "reused": True, "capped": False}
    rows, capped = read_market_tape(condition_id, fetch_trades)
    frame = trade_frame(condition_id, rows)
    partial = path.with_suffix(".partial")
    frame.to_parquet(partial, index=False)
    partial.replace(path)  # a file under its final name is always a whole tape
    return {"condition_id": condition_id, "reused": False, "capped": capped}


def main() -> None:
    started = time.monotonic()
    until = datetime.now(timezone.utc)
    HISTORY.mkdir(parents=True, exist_ok=True)
    TRADE_PARTS.mkdir(exist_ok=True)
    (HISTORY / "HISTORY_READY").unlink(missing_ok=True)
    events = list_game_events(until, fetch_events)
    event_requests = pace["requests"]
    events.to_parquet(HISTORY / "events.parquet", index=False)
    conditions = events["condition_id"].dropna().unique().tolist()
    log.info("reading the trade tapes of %d markets with %d workers", len(conditions), WORKERS)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = []
        for number, result in enumerate(pool.map(download_market, conditions), start=1):
            results.append(result)
            if number % 50 == 0:
                log.info("tapes: %d of %d markets, %d requests so far", number, len(conditions), pace["requests"])
    trades = pd.concat([pd.read_parquet(TRADE_PARTS / f"{condition}.parquet") for condition in conditions],
                       ignore_index=True)
    trades.to_parquet(HISTORY / "trades.parquet", index=False)
    log.info("trades: %d rows x %d columns from %d markets", *trades.shape, len(conditions))
    summary = {"listed_from": utc_text(FIRST_DAY), "listed_until": utc_text(until),
               "game_events": len(events), "markets": len(conditions), "trades": len(trades),
               "markets_read_this_run": sum(not result["reused"] for result in results),
               "markets_reused_from_an_earlier_run": sum(result["reused"] for result in results),
               "markets_stopped_at_page_cap": [result["condition_id"] for result in results if result["capped"]],
               "requests": pace["requests"], "event_requests": event_requests,
               "trade_requests": pace["requests"] - event_requests, "http_429": pace["http_429"],
               "seconds": round(time.monotonic() - started, 1)}
    (HISTORY / "run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (HISTORY / "HISTORY_READY").write_text("", encoding="utf-8")
    log.info("done: %s", summary)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
