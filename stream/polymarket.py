"""Polymarket's NFL events and markets, their order books and its whole trade tape, read from the public APIs.

No key and no account: three public REST services are polled and every object is landed as it arrives, one
JSON document per line, in the parts and manifests of stream/sink.py. It runs as its own Cloud Run service,
apart from mvm-capture, so this code can neither slow nor crash the streams the analysis already uses.

Run: python -m stream.polymarket --sink gs://BUCKET/landing      (Cloud Run)
     python -m stream.polymarket --sink capture                  (a laptop, into ./capture)
Settings can also come from the environment: STREAM_SINK, PART_SECONDS, PORT.

Five streams:

  polymarket_events   Every open NFL event (gamma-api, tag "nfl"), about every 5 minutes: one line per event
                      per pass, {"received_at", "event": the event as received without its "markets" list}.
  polymarket_markets  Every market of those events, in the same pass: one line per market, {"received_at",
                      "event_id", "event_slug", "market": the whole market as received}. The event is not
                      repeated beside each of its markets. Lines written from one page of the list share one
                      received_at, so (event_id, received_at) joins a market to the event read with it. An
                      event that lists no market has its event line only.
                      A resolved event leaves the open list, so once an hour the events that closed in the last
                      3 days are read too. There an event, and each of its markets, is written when first seen
                      closed and again only when a field of its own has changed: the market's line then carries
                      the final result. A market line of an event that did not change joins to that event's
                      last line before it.
                      The CDN keeps each page for 300 s, so a pass can show prices up to 5 minutes old.
  polymarket_books    The full order book of every open market that has one (clob /books), every 5 minutes: one
                      line per book, {"received_at", "book": as returned}. Only the FIRST outcome token of each
                      market is asked for: the second token's book is the same orders seen from the other side
                      (its bids are the first token's asks at 1 - price, with equal sizes). Of 780 markets with
                      both books 776 were exact mirrors; the other 4 differed by one or two levels for under a
                      minute, as the two views are refreshed separately (Dec 8, 2026). A market with no resting
                      order returns a book for neither token, also when asked again on its own; every pass logs
                      how many were asked for, returned and missing.
  polymarket_trades   Every trade on every Polymarket market (data-api /v2/trades), one row per trade, from
                      the side that took liquidity. This is the tape the API returns by default.
  polymarket_fills    The same tape asked with takerOnly=false: one row for every wallet in every trade, the
                      taker's row and each maker's: 35,567 rows for 13,134 trades, 2.7 a trade, over 14
                      minutes of Dec 8, 2026 (2.6 in two earlier runs). No field says which row is the taker's;
                      a fill is the taker's when the same row is in polymarket_trades.

A trade line is `received_at` and the fields listed in KEPT_TRADE_FIELDS, in the API's order: the wallet
address and everything about the trade itself. Nothing else is written. The trader's profile fields (name,
pseudonym, bio, profile images) are left out by decision. A field the API adds later is left out as well,
counted, and named in a warning, until someone has checked that it does not describe the trader and added it
to the list.

How the tape is read. /v2/trades takes no time filter and no offset: it returns the newest 1,000 rows and a
signed cursor to the page before. The cursor is a position on the tape, not an offset from its head: over 11
pages asked 3 s apart no row was out of order inside a page, every page's newest second was at or before the
oldest second of the page before, and no row repeated a row of the page before (Dec 8, 2026). So each read
walks back from the newest row to the second already written and writes what is new, oldest first. A read is
given up, with nothing written, when a page begins later than the page before it ended or the API hands back
the cursor it was asked with; and a tape that ends before the position is not believed until the third read in
a row says so. Rows have no id, and in the fills two rows can be equal in every field (12 of 6,000 were), so a
row read twice could not be told from a true pair. No row is ever read for writing twice: only whole seconds
are written, each once, and the tape's newest SETTLE_SECONDS are left for a later read, because the newest
rows still change (a chain reorganisation can replace several 2-second blocks). Measured on Dec 8, 2026: a
7-minute window of each tape, read again 5.5 and 16 minutes later, had no row join or leave it except in its
newest 5 seconds (4,967 trade rows and 10,856 fill rows compared); in the newest second of the one-row-per-
trade tape 9 rows were replaced by 9 others. When the tape's newest row is ahead of the clock, the margin is
counted back from the clock, so a row stamped a little early cannot carry the line past trades still to come.
A row whose time cannot be read, or is later than the clock allows, is written under its neighbour's second
and counted, so it can never move a position into the future. So is a lone row stamped out of the tape's
order: every row is written under the median of the second listed before it, its own and the second listed
after it, which changes nothing on a tape in order, and its line keeps the timestamp it came with. Where the
tape's head is, and where a walk ends, are taken from two rows, never from one.
The second of the newest row in each landed part is saved, and a restart reads on from the second after it.
The CDN keeps the first page for 300 s, so trades land up to about 7 minutes after they happen; nothing is lost
by that.

One writer at a time. On a redeploy the new instance starts while the old one still runs, so a new instance
that finds a saved position waits HANDOVER_SECONDS before its first read and then takes the position the old
one saved as it stopped. If the old instance outlives that wait, both write the same seconds for a while, and
a service that dies between landing a part and saving its place writes that part's seconds again. As only
whole seconds are written, a second found in two parts of a stream is a full copy of it in each, and a query
keeps the rows of one part. A stream's parts are uploaded in the order they were written, so an upload that
fails delays a place and never leaves a gap behind it; and a saved place is never moved back: the stored value
is read first and kept when it is the later one.

Limits, by decision. While a stream has MAX_PARTS_WAITING closed parts waiting to upload, nothing more is read
for it, so parts cannot pile up without end when the bucket cannot be reached: a tape then reads on from its
position when parts land, and the polled streams miss the passes in between. The final flush has no deadline:
a bucket call that hangs at the moment of a redeploy can cost the polled streams their open part, while the
tapes read those seconds again. Event and market objects are written as received, with no list of kept fields:
in 48,022 landed market lines and 1,108 event lines the only addresses were 3 accounts that submitted markets,
4 that resolved them and 2 token contracts, none a trader's (Dec 8, 2026).
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import time
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import AsyncIterator, Callable

import requests

from stream.sink import PartWriter, open_sink

log = logging.getLogger("stream.polymarket")

GAMMA_EVENTS = "https://gamma-api.polymarket.com/events"
CLOB_BOOKS = "https://clob.polymarket.com/books"
DATA_TRADES = "https://data-api.polymarket.com/v2/trades"
HEADERS = {"User-Agent": "market-data-reader/1.0"}  # generic on purpose: nothing about the project or its people
REQUEST_TIMEOUT_SECONDS = 30
ATTEMPTS = 4  # per request, with 1, 2 and 4 s between them
LONGEST_WAIT_SECONDS = 30  # the most a Retry-After header is obeyed for
SHUTDOWN_WAIT_SECONDS = 3.0  # of Cloud Run's 10 s after SIGTERM; the final upload needs the rest
FLUSH_EVERY_SECONDS = 2
MAX_PARTS_WAITING = 12  # closed parts a stream may have waiting to upload (an hour of 5-minute parts) and still be read
PARTS_WAITING_SAID_EVERY_SECONDS = 60
CLOCK_SLACK_SECONDS = 120  # a time later than now by more than this is not believed

TAG = "nfl"
EVENTS_PER_PAGE = 50  # Gamma serves at most 100
MAX_PAGES_PER_PASS = 400  # 20,000 events: a list that long is not the list that was asked for
MARKETS_EVERY_SECONDS = 300  # after a pass ends, so no page is asked for again inside the CDN's 300 s
CLOSED_EVERY_SECONDS = 3600
CLOSED_LOOKBACK_SECONDS = 3 * 86400
BOOKS_EVERY_SECONDS = 300
BOOKS_PER_REQUEST = 500  # 501 is refused: "Payload exceeds the limit" (Dec 8, 2026)
BOOKS_PAUSE_SECONDS = 0.2  # between batches: 23 requests a pass against a limit of 500 per 10 s
RETRY_SECONDS = 30  # after a pass that failed
SHORT_PASSES_REFUSED_IN_A_ROW = 2  # an open list under half the last accepted one is believed on the third such pass

PAGE_SIZE = 1000  # the tape's largest page
PAGE_PAUSE_SECONDS = 0.2  # between pages of one read: 5 requests a second against a limit of 30
TRADES_POLL_SECONDS = 30  # a read of an unchanged tape is one request, answered by the CDN
SETTLE_SECONDS = 60  # the tape's newest seconds wait for a later read: a reorganisation can replace several blocks
FIRST_READ_SECONDS = 600  # with no saved position, how far back the first read starts
HANDOVER_SECONDS = 120  # a new instance's wait before its first read, for the instance it replaces to stop
MAX_CATCH_UP_PAGES = 1000  # a million rows, held compressed in about 80 MB; older ones are logged as not read
ENDS_REFUSED_IN_A_ROW = 2  # a tape that ends before the position is believed on the third read in a row
WRITE_ROWS_BETWEEN_YIELDS = 2000

PROFILE_FIELDS = frozenset({"name", "pseudonym", "bio", "profile_image", "profile_image_optimized"})
# The fields of a trade that are written, in the order the API sends them (Dec 8, 2026). No other field is.
KEPT_TRADE_FIELDS = ("proxy_wallet", "side", "token_id", "condition_id", "size", "price", "timestamp", "title",
                     "slug", "icon", "event_slug", "outcome", "outcome_index", "transaction_hash")

AT_POSITION, AT_PAGE_CAP, AT_TAPE_END = "the position", "the page limit", "the end of the tape"


@dataclass(frozen=True)
class Tape:
    """One view of Polymarket's trade tape: where its rows land, how it is asked for, where its place is kept."""
    source: str
    params: tuple[tuple[str, str], ...]
    position_key: str  # microseconds: the second of the newest row in the last landed part


TRADES = Tape("polymarket_trades", (("takerOnly", "true"),), "_state/polymarket_trades_position")
FILLS = Tape("polymarket_fills", (("takerOnly", "false"),), "_state/polymarket_fills_position")
TAPES = (TRADES, FILLS)
EVENTS_SOURCE, MARKETS_SOURCE, BOOKS_SOURCE = "polymarket_events", "polymarket_markets", "polymarket_books"


# ---------- the three services ----------
def request_json(method: str, url: str, params: dict | None = None, body=None, send=requests.request,
                 sleep=time.sleep):
    """One JSON answer. A 429, a 5xx or a failed connection is waited out and asked again, ATTEMPTS times."""
    problem = "nothing"
    for attempt in range(ATTEMPTS):
        wait = float(2 ** attempt)
        try:
            response = send(method, url, params=params, json=body, headers=HEADERS,
                            timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as error:
            problem = f"{type(error).__name__}: {error}"
        else:
            if response.status_code != 429 and response.status_code < 500:
                response.raise_for_status()
                return response.json()
            problem = f"HTTP {response.status_code}"
            asked = response.headers.get("Retry-After", "")
            if asked.isdigit():
                wait = min(float(asked), LONGEST_WAIT_SECONDS)
        if attempt < ATTEMPTS - 1:
            sleep(wait)
    raise RuntimeError(f"{method} {url} failed {ATTEMPTS} times, the last with {problem}")


def get_events(params: dict) -> list[dict]:
    """One page of Gamma's list of events."""
    return request_json("GET", GAMMA_EVENTS, params=params)


def post_books(token_ids: list[str]) -> list[dict]:
    """The order books of up to BOOKS_PER_REQUEST outcome tokens. Tokens with no resting order are left out."""
    return request_json("POST", CLOB_BOOKS, body=[{"token_id": token_id} for token_id in token_ids])


def get_trades(params: dict) -> dict:
    """One page of the trade tape: {"data": rows newest first, "pagination": {"next_cursor", "has_more"}}."""
    return request_json("GET", DATA_TRADES, params=params)


# ---------- small helpers ----------
def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def received_now() -> tuple[str, int]:
    """Now, as the text put on a line and as the microseconds a part's manifest keeps. A polled object's time
    in the manifest is when it was read, as for the polled Kalshi streams."""
    now = utc_now()
    return now.isoformat(), int(now.timestamp() * 1_000_000)


def second_text(second: float | None) -> str:
    """A Unix second as UTC text for a log line, or the bare value when no calendar holds it."""
    try:
        return datetime.fromtimestamp(second, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return str(second)


def compact(document: dict) -> str:
    return json.dumps(document, separators=(",", ":"))


def fingerprint(document: dict) -> str:
    """A digest of every field of an event or a market, to tell whether it has changed since it was written."""
    return hashlib.md5(json.dumps(document, sort_keys=True).encode("utf-8")).hexdigest()


async def pause(stop: asyncio.Event, seconds: float) -> None:
    """Return after `seconds`, or as soon as `stop` is set."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=max(0.0, seconds))
    except asyncio.TimeoutError:
        pass


def moment(text) -> datetime | None:
    """A UTC time from the forms Gamma writes ('2026-12-08T04:27:23Z', '2026-11-03 20:16:26.43264+00'), or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    cleaned = re.sub(r"\.\d+", "", text.strip().replace(" ", "T").replace("Z", "+00:00"))
    if re.search(r"T[\d:]+[+-]\d\d$", cleaned):  # an offset given in hours alone
        cleaned += ":00"
    try:
        when = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


# ---------- events and markets ----------
def open_events_query(offset: int) -> dict:
    return {"tag_slug": TAG, "closed": "false", "limit": EVENTS_PER_PAGE, "offset": offset}


def closed_events_query(offset: int) -> dict:
    """Closed events, the most recently closed first."""
    return {"tag_slug": TAG, "closed": "true", "limit": EVENTS_PER_PAGE, "offset": offset, "order": "closedTime",
            "ascending": "false"}


def without_markets(event: dict) -> dict:
    """An event as received, less its list of markets: each market has a line of its own."""
    return {name: value for name, value in event.items() if name != "markets"}


def event_identity(event: dict) -> str:
    return str(event.get("id") or event.get("slug"))


def event_line(event: dict, received_at: str) -> str:
    """One event: when it was read, and the event as received without its list of markets."""
    return compact({"received_at": received_at, "event": without_markets(event)})


def market_line(event: dict, market: dict, received_at: str) -> str:
    """One market, whole, with the id and the slug of the event it was listed under. `received_at` is the one
    on that event's line from the same page, so the two join on (event_id, received_at)."""
    return compact({"received_at": received_at, "event_id": event.get("id"), "event_slug": event.get("slug"),
                    "market": market})


def closed_at(event: dict) -> datetime | None:
    """When an event closed, or None when Gamma gives no close time. The list is ordered by this field alone,
    so no other date of the event can say where in the list it stands."""
    return moment(event.get("closedTime"))


def first_token(market: dict) -> str | None:
    """A market's first outcome token (clobTokenIds is a JSON list inside a string), or None if unreadable."""
    tokens = market.get("clobTokenIds")
    if isinstance(tokens, str):
        try:
            tokens = json.loads(tokens)
        except ValueError:
            return None
    if isinstance(tokens, list) and tokens and isinstance(tokens[0], str) and tokens[0]:
        return tokens[0]
    return None


def has_open_book(market: dict) -> bool:
    return bool(market.get("enableOrderBook")) and not market.get("closed")


def market_key(market: dict) -> str:
    return str(market.get("id") or market.get("conditionId") or fingerprint(market))


def new_or_changed(written: dict[str, str], key: str, document: dict) -> bool:
    """True when `document` differs from what was last written under `key`; it is then remembered as written."""
    digest = fingerprint(document)
    if written.get(key) == digest:
        return False
    written[key] = digest
    return True


# ---------- order books ----------
def book_batches(token_ids: list[str]) -> list[list[str]]:
    return [token_ids[start:start + BOOKS_PER_REQUEST] for start in range(0, len(token_ids), BOOKS_PER_REQUEST)]


def book_line(book: dict, received_at: str) -> str:
    return compact({"received_at": received_at, "book": book})


# ---------- the trade tape ----------
def trade_line(trade: dict, received_at: str) -> str:
    """When a trade was read, then its kept fields in the API's order. No other field of the row is written:
    not the trader's profile fields, and not a field added since KEPT_TRADE_FIELDS was last checked."""
    line = {"received_at": received_at}
    line.update({name: trade[name] for name in KEPT_TRADE_FIELDS if name in trade})
    return compact(line)


def fields_not_written(trade: dict) -> list[str]:
    """The fields of a row that are neither kept nor known profile fields: ones the API has added."""
    return [name for name in trade if name not in KEPT_TRADE_FIELDS and name not in PROFILE_FIELDS]


def trade_second(trade: dict, latest_s: float) -> int | None:
    """The whole Unix second a trade happened in. None when its timestamp cannot be read, or gives a time
    after `latest_s`: one such row must not be able to carry a tape's position into the future."""
    value = trade.get("timestamp")
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    if value > 1e11:  # milliseconds
        value /= 1000
    return int(value) if 1e9 < value <= latest_s else None


def seconds_in_tape_order(own_seconds: list[int | None], carried: int | None) -> list[int]:
    """The second each row of a page is written under, in the tape's order (newest first). `own_seconds` holds
    each row's own second, or None when it has none that can be used: such a row takes the second of the row
    listed before it (`carried` is the last second of the page before), or of the next one when it leads the
    tape, so it is still written, once."""
    if carried is None and all(second is None for second in own_seconds):
        raise ValueError("no trade on the tape's first page has a readable time")
    seconds, last = [], carried
    for second in own_seconds:
        last = last if second is None else second
        seconds.append(last)
    following = None
    for index in range(len(seconds) - 1, -1, -1):  # only the head of the first page can still be unset
        if seconds[index] is None:
            seconds[index] = following
        else:
            following = seconds[index]
    return seconds


def smoothed_seconds(seconds: list[int], carried: int | None) -> list[int]:
    """The second each row of a page is written under once a lone row stamped out of the tape's order is put
    back among its neighbours: every row takes the median of the second listed before it, its own and the
    second listed after it. A page in order comes back as it is; one row stamped ahead takes the newer
    neighbour's second, one stamped behind the older neighbour's. `carried`, the last second of the page
    before, stands before the page's first row; the tape's very first row has nothing before it and takes the
    median of its own second and the two after it. A page's last row has nothing after it and takes its own
    second, or the smoothed second before it when that is the earlier."""
    if len(seconds) == 1:
        return [seconds[0] if carried is None else min(seconds[0], carried)]
    before_first = carried if carried is not None else seconds[min(2, len(seconds) - 1)]
    smoothed = [sorted((before_first, seconds[0], seconds[1]))[1]]
    for index in range(1, len(seconds) - 1):
        smoothed.append(sorted(seconds[index - 1:index + 2])[1])
    smoothed.append(min(seconds[-1], smoothed[-1]))
    return smoothed


class TapeStopped(Exception):
    """A read of the tape was cut short because the service is stopping."""


class TapeOutOfOrder(RuntimeError):
    """The pages of a read did not follow one another back in time. Nothing from such a read is written."""


@dataclass
class TapeRead:
    """What one walk down the tape found."""
    newest_s: int | None = None  # the tape's newest second when it was read
    settled_s: int | None = None  # rows up to this second were kept; newer ones wait for the next read
    reached_s: int | None = None  # the oldest second kept
    pages: list[bytes] = field(default_factory=list)  # compressed [[second, line], ...], newest page first
    rows: int = 0
    pages_asked: int = 0
    ended_at: str = AT_POSITION  # AT_POSITION, or AT_PAGE_CAP or AT_TAPE_END when the walk ended before it
    unreadable_times: int = 0
    stamped_out_of_order: int = 0  # rows kept under a neighbour's second though their own could be read
    out_of_order_steps: int = 0  # rows still listed after an older row once lone rows are smoothed: runs of them
    fields_not_written: Counter = field(default_factory=Counter)  # a field the API has added -> rows carrying it


def read_tape(after_s: int, fetch: Callable[[dict], dict], params: dict, stopped: Callable[[], bool] = lambda: False,
              max_pages: int = MAX_CATCH_UP_PAGES, pause_seconds: float = PAGE_PAUSE_SECONDS,
              settle_seconds: int = SETTLE_SECONDS, clock: Callable[[], float] = time.time) -> TapeRead:
    """Walk the tape from its newest row back to second `after_s`, keeping the rows of the whole seconds
    after it that have settled: those `settle_seconds` or more behind the tape's newest row, or behind the
    clock when that row is ahead of it. Rows are held as finished lines, compressed a page at a time, each
    under its smoothed second (see smoothed_seconds). The walk ends on the page whose last two rows are at or
    before `after_s`. Raises TapeOutOfOrder when a page begins later than the page before it ended, or when
    the API answers with the cursor it was asked with."""
    read = TapeRead()
    cursor, carried, ended, now = None, None, None, None  # ended: the later of the last two seconds of a page
    while True:
        query = dict(params, limit=PAGE_SIZE)
        if cursor:
            query["cursor"] = cursor
        body = fetch(query)
        received_at = utc_now().isoformat()
        read.pages_asked += 1
        trades = body.get("data") or []
        pagination = body.get("pagination") or {}
        if not trades:  # an empty tape has nothing to miss; an empty later page is the tape's far end
            read.ended_at = AT_POSITION if read.pages_asked == 1 else AT_TAPE_END
            return read
        if now is None:
            now = clock()  # taken once, when the first page has come: the rest of the walk is older still
        own_seconds = [trade_second(trade, now + CLOCK_SLACK_SECONDS) for trade in trades]
        seconds = smoothed_seconds(seconds_in_tape_order(own_seconds, carried), carried)
        if ended is not None and seconds[0] > ended:
            raise TapeOutOfOrder(f"page {read.pages_asked} begins at {second_text(seconds[0])}, later than "
                                 f"{second_text(ended)}, where the page before it ended")
        carried, ended = seconds[-1], max(seconds[-2:])
        read.out_of_order_steps += sum(1 for before, after in zip(seconds, seconds[1:]) if after > before)
        if read.newest_s is None:
            read.newest_s = seconds[0]  # smoothed, so one row stamped ahead cannot say where the tape's head is
            read.settled_s = min(read.newest_s, int(now)) - settle_seconds
        kept = [(second, trade, own) for second, trade, own in zip(seconds, trades, own_seconds)
                if after_s < second <= read.settled_s]
        if kept:
            lines = [[second, trade_line(trade, received_at)] for second, trade, _ in kept]
            read.pages.append(zlib.compress(json.dumps(lines).encode("utf-8"), 1))
            read.rows += len(kept)
            oldest = min(second for second, _, _ in kept)
            read.reached_s = oldest if read.reached_s is None else min(read.reached_s, oldest)
            for second, trade, own in kept:
                read.unreadable_times += own is None
                read.stamped_out_of_order += own is not None and own != second
                read.fields_not_written.update(fields_not_written(trade))
        if ended <= after_s:
            return read
        next_cursor = pagination.get("next_cursor")
        if not next_cursor or pagination.get("has_more") is False:
            read.ended_at = AT_TAPE_END
            return read
        if next_cursor == cursor:
            raise TapeOutOfOrder(f"page {read.pages_asked} came with the cursor it was asked with")
        if read.pages_asked >= max_pages:
            read.ended_at = AT_PAGE_CAP
            return read
        if stopped():
            raise TapeStopped()
        cursor = next_cursor
        time.sleep(pause_seconds)


def saved_microseconds(text: str | None) -> int | None:
    """A saved position as a number of microseconds, or None when nothing readable is saved."""
    if text is None or not text.strip().isdigit():
        return None
    return int(text)


def starting_second(saved: str | None, now: float, name: str = "a tape") -> int:
    """The second after which reading starts: the saved position, or FIRST_READ_SECONDS back when none is
    saved, or when the saved one cannot be read or lies in the future."""
    fresh_start = int(now) - FIRST_READ_SECONDS
    if saved is None or not saved.strip():
        return fresh_start
    position_us = saved_microseconds(saved)
    if position_us is None:
        log.warning("%s: the saved position %r cannot be read; reading starts %d s back", name, saved[:40],
                    FIRST_READ_SECONDS)
        return fresh_start
    position = position_us // 1_000_000
    if position > now + CLOCK_SLACK_SECONDS:
        log.warning("%s: the saved position %s is a time that has not come; reading starts %d s back", name,
                    second_text(position), FIRST_READ_SECONDS)
        return fresh_start
    log.info("%s: resuming after %s", name, second_text(position))
    return position


def stored_position_stands(stored: str | None, landed_us: int, now: float) -> bool:
    """True when the position already stored is at or after `landed_us` and is not a time that has not come:
    it is then left as it is, so a place is never moved back."""
    stored_us = saved_microseconds(stored)
    if stored_us is None or stored_us < landed_us:
        return False
    return stored_us <= (now + CLOCK_SLACK_SECONDS) * 1_000_000


class TapeFollower:
    """Reads one tape for as long as the service runs and writes each settled second once, oldest first."""

    def __init__(self, tape: Tape, writer: PartWriter, sink, stop: asyncio.Event,
                 fetch: Callable[[dict], dict] = get_trades, interval: float = TRADES_POLL_SECONDS,
                 page_pause: float = PAGE_PAUSE_SECONDS, handover: float = HANDOVER_SECONDS,
                 held: Callable[[], bool] = lambda: False):
        self.tape, self.writer, self.sink, self.stop = tape, writer, sink, stop
        self.fetch, self.interval, self.page_pause, self.handover = fetch, interval, page_pause, handover
        self.held = held  # true while this tape's parts are not landing: nothing more is read until they do
        self.position: int | None = None  # every second up to this one has been written
        self.last_read_at: str | None = None  # when the last read that was written finished
        self.unreadable_times = self.stamped_out_of_order = 0
        self.reads = self.failed_reads = self.ends_before_position = 0
        self.fields_not_written: Counter = Counter()  # a field the API has added -> rows that carried it

    async def write(self, read: TapeRead) -> None:
        """Write a read's rows oldest first. The loop is given back only between two seconds, so a part,
        which can only be closed then, never ends in the middle of one."""
        since_yield, last_second = 0, None
        for page in reversed(read.pages):
            rows = json.loads(zlib.decompress(page))
            for second, line in reversed(rows):
                if second != last_second and since_yield >= WRITE_ROWS_BETWEEN_YIELDS:
                    await asyncio.sleep(0)
                    since_yield = 0
                self.writer.write(line, second * 1_000_000)
                last_second = second
                since_yield += 1

    def end_is_believed(self, read: TapeRead) -> bool:
        """False for the first ENDS_REFUSED_IN_A_ROW reads in a row that end at the tape's end before the
        position: an empty answer from the API would otherwise open a gap. The read after those is believed,
        so a real far end of the cursor cannot stall the tape."""
        if read.ended_at != AT_TAPE_END:
            self.ends_before_position = 0
            return True
        self.ends_before_position += 1
        if self.ends_before_position > ENDS_REFUSED_IN_A_ROW:
            self.ends_before_position = 0
            return True
        return False

    def note(self, read: TapeRead) -> None:
        """Log what a read found that someone should know about. Nothing is left out without a line here."""
        name = self.tape.source
        if read.ended_at != AT_POSITION:
            reached = read.reached_s if read.reached_s is not None else read.settled_s
            log.warning("%s: the tape was read back %d pages, to %s, and not as far as the position %s (the "
                        "read ended at %s); the trades between are not captured by this reader", name,
                        read.pages_asked, second_text(reached), second_text(self.position), read.ended_at)
        if read.unreadable_times:
            self.unreadable_times += read.unreadable_times
            log.warning("%s: %d rows had no readable time, or one that has not come; each is kept, under the "
                        "second of the row listed beside it (%d so far)", name, read.unreadable_times,
                        self.unreadable_times)
        if read.stamped_out_of_order:
            self.stamped_out_of_order += read.stamped_out_of_order
            log.warning("%s: %d rows were stamped out of the tape's order and are written under a neighbour's "
                        "second (%d so far)", name, read.stamped_out_of_order, self.stamped_out_of_order)
        if read.out_of_order_steps and read.rows:  # said when rows are written, not at every look at a page
            log.warning("%s: %d rows are still listed after an older row once lone rows are put back: rows "
                        "stamped out of order in a run, which this reader can miss", name, read.out_of_order_steps)
        fresh = sorted(set(read.fields_not_written) - set(self.fields_not_written))
        self.fields_not_written.update(read.fields_not_written)
        if fresh:
            log.warning("%s: the API sends fields that are not written: %s (%d rows in this read). To keep "
                        "one, add it to KEPT_TRADE_FIELDS once it is checked that it does not describe the "
                        "trader", name, ", ".join(fresh), max(read.fields_not_written[added] for added in fresh))

    async def saved_position(self) -> str | None:
        """What is saved as this tape's position. A read of it that fails is logged and tried again, like a
        failed read of the tape, until it succeeds; TapeStopped when the service stops first."""
        while True:
            try:
                return await asyncio.to_thread(self.sink.get_text, self.tape.position_key)
            except Exception as error:
                self.failed_reads += 1
                log.warning("%s: reading the saved position failed, will retry: %s", self.tape.source, error)
                await pause(self.stop, self.interval)
                if self.stop.is_set():
                    raise TapeStopped() from error

    async def take_over(self) -> int:
        """The second to read on from. When a position is saved, an instance may still be running and about
        to save a later one as it stops: wait HANDOVER_SECONDS, then take the position saved by then."""
        saved = await self.saved_position()
        if saved and saved.strip() and self.handover > 0:
            log.info("%s: first read in %.0f s, so an instance this one replaces can stop and save its place",
                     self.tape.source, self.handover)
            await pause(self.stop, self.handover)
            saved = await self.saved_position()
        return starting_second(saved, time.time(), self.tape.source)

    async def follow(self) -> None:
        """Write every new settled row until `stop` is set. A failed read is logged and repeated from the same
        second; nothing is written from a read that did not finish, or whose end is not believed. Nothing is
        read while `held` says the tape's parts are not landing: the position stays where it is."""
        if self.position is None:
            try:
                self.position = await self.take_over()
            except TapeStopped:
                return
        params = dict(self.tape.params)
        while not self.stop.is_set():
            if self.held():
                await pause(self.stop, self.interval)
                continue
            self.reads += 1
            try:
                read = await asyncio.to_thread(read_tape, self.position, self.fetch, params, self.stop.is_set,
                                               MAX_CATCH_UP_PAGES, self.page_pause)
            except TapeStopped:
                return
            except Exception as error:
                self.failed_reads += 1
                log.warning("%s: reading the tape after second %d failed, will retry: %s", self.tape.source,
                            self.position, error)
                await pause(self.stop, self.interval)
                continue
            if not self.end_is_believed(read):
                self.failed_reads += 1
                log.warning("%s: the tape ended %d pages back, before the position %s; nothing is written from "
                            "this read (%d in a row; the end is taken as real after %d)", self.tape.source,
                            read.pages_asked, second_text(self.position), self.ends_before_position,
                            ENDS_REFUSED_IN_A_ROW)
                await pause(self.stop, self.interval)
                continue
            self.note(read)
            await self.write(read)
            if read.settled_s is not None:
                self.position = max(self.position, read.settled_s)
            self.last_read_at = utc_now().isoformat()
            await pause(self.stop, self.interval)


# ---------- the service ----------
class Polymarket:
    def __init__(self, sink_uri: str, part_seconds: float = 300, markets_every: float = MARKETS_EVERY_SECONDS,
                 closed_every: float = CLOSED_EVERY_SECONDS, books_every: float = BOOKS_EVERY_SECONDS,
                 trades_every: float = TRADES_POLL_SECONDS, fetch_events: Callable[[dict], list[dict]] = get_events,
                 fetch_books: Callable[[list[str]], list[dict]] = post_books,
                 fetch_trades: Callable[[dict], dict] = get_trades, tmp_dir: str | None = None,
                 handover: float = HANDOVER_SECONDS):
        self.sink = open_sink(sink_uri)
        self.markets_every, self.closed_every, self.books_every = markets_every, closed_every, books_every
        self.fetch_events, self.fetch_books = fetch_events, fetch_books
        self.stop = asyncio.Event()
        self.started = time.time()
        sources = [EVENTS_SOURCE, MARKETS_SOURCE, BOOKS_SOURCE] + [tape.source for tape in TAPES]
        self.writers = {name: PartWriter(name, self.sink, part_seconds, tmp_dir=tmp_dir) for name in sources}
        self.followers = {tape.source: TapeFollower(tape, self.writers[tape.source], self.sink, self.stop,
                                                    fetch_trades, trades_every, handover=handover,
                                                    held=partial(self.is_held, tape.source))
                          for tape in TAPES}
        self.position_keys = {tape.source: tape.position_key for tape in TAPES}
        self.pending: dict[str, list[dict]] = {name: [] for name in sources}  # closed parts to upload, oldest first
        self.flushing = asyncio.Lock()  # one flush at a time: a part is never uploaded by two of them
        self.held_said_at: dict[str, float] = {}  # stream -> when its count of waiting parts was last logged
        self.landed_through: dict[str, int] = {}  # tape -> microsecond of the newest row in its landed parts
        self.saved_through: dict[str, int] = {}  # tape -> the landed position this instance last dealt with
        self.last_minute = {name: 0 for name in self.writers}
        self.book_tokens: dict[str, str] = {}  # market -> first outcome token, from the last accepted open pass
        self.tokens_listed = asyncio.Event()  # set once the first open pass has finished
        self.open_events_accepted = 0  # how many events the last accepted open pass listed
        self.short_open_passes = 0  # open passes in a row that listed under half of that
        self.closed_events_written: dict[str, str] = {}  # closed event -> fingerprint of the line written for it
        self.closed_markets_written: dict[str, str] = {}  # closed market -> the same
        self.passes: dict[str, dict] = {}  # what the last pass of each kind found, for the status page
        # uploads get their own threads, so a slow answer from Polymarket can never hold back the final upload
        self.uploads = ThreadPoolExecutor(max_workers=len(sources), thread_name_prefix="upload")

    # ---------- events and markets ----------
    async def pages_of_events(self, query: Callable[[int], dict], found: dict) -> AsyncIterator[tuple]:
        """A list of events, page by page until an empty page: (the page's events not seen earlier in this
        pass, received_at, its microseconds). `found["read_to_the_end"]` is set at the empty page. The offset
        moves on by the events received, so a short page cannot end a pass early. A full page that brings
        nothing new means the offset is being ignored, and MAX_PAGES_PER_PASS pages mean the list does not
        end: both raise, so the pass fails, is logged and is tried again. A short page of events all seen
        before is the list having grown between two pages: the offset moves on, and the empty page ends it."""
        seen: set[str] = set()
        offset = 0
        while not self.stop.is_set():
            if found["pages"] >= MAX_PAGES_PER_PASS:
                raise RuntimeError(f"{MAX_PAGES_PER_PASS} pages of events were read and the list has not ended")
            asked = query(offset)
            page = await asyncio.to_thread(self.fetch_events, asked)
            received_at, received_us = received_now()
            found["pages"] += 1
            if not page:
                found["read_to_the_end"] = True
                return
            fresh = []
            for event in page:
                identity = event_identity(event)
                if identity in seen:  # the list moved between two pages; the event was written a page ago
                    found["events_listed_twice"] += 1
                else:
                    seen.add(identity)
                    fresh.append(event)
            if not fresh and len(page) >= asked["limit"]:
                raise RuntimeError(f"the {len(page)} events at offset {offset} were all listed before: the offset "
                                   "is being ignored")
            offset += len(page)
            if fresh:
                yield fresh, received_at, received_us

    async def read_open_markets(self) -> None:
        """One pass over every open NFL event: a line per event, a line per market, and the tokens the book
        pass will ask for."""
        events_writer, markets_writer = self.writers[EVENTS_SOURCE], self.writers[MARKETS_SOURCE]
        started = time.monotonic()
        tokens: dict[str, str] = {}
        found = {"events": 0, "markets": 0, "events_listed_twice": 0, "events_without_markets": 0,
                 "books_without_a_readable_token": 0, "pages": 0, "read_to_the_end": False}
        async for events, received_at, received_us in self.pages_of_events(open_events_query, found):
            for event in events:
                markets = event.get("markets") or []
                found["events"] += 1
                found["markets"] += len(markets)
                found["events_without_markets"] += 0 if markets else 1
                events_writer.write(event_line(event, received_at), received_us)
                for market in markets:
                    markets_writer.write(market_line(event, market, received_at), received_us)
                    if has_open_book(market):
                        token = first_token(market)
                        if token:
                            tokens[market_key(market)] = token
                        else:
                            found["books_without_a_readable_token"] += 1
                await asyncio.sleep(0)  # a large event is megabytes to compress: let the other loops run
        if not found.pop("read_to_the_end"):
            return  # stopped part-way: keep the token list of the last full pass
        accepted = self.list_is_accepted(found["events"])
        if accepted:
            self.book_tokens = tokens
        self.tokens_listed.set()
        found.update(markets_with_an_open_book=len(tokens), books_keep_the_tokens_of_the_pass_before=not accepted,
                     seconds=round(time.monotonic() - started, 1), at=utc_now().isoformat())
        self.passes["open_markets"] = found
        log.info("open_markets pass: %s", json.dumps(found))

    def list_is_accepted(self, events: int) -> bool:
        """False for the first SHORT_PASSES_REFUSED_IN_A_ROW open passes in a row that list under half the
        events of the last accepted pass: more likely a list cut short than half the season's events closing
        in five minutes, so the books keep the tokens they have. The pass after those is accepted and becomes
        the measure, so a real drop is not refused for ever. The lines a refused pass wrote stay."""
        if events * 2 >= self.open_events_accepted:
            self.short_open_passes = 0
        else:
            self.short_open_passes += 1
            if self.short_open_passes <= SHORT_PASSES_REFUSED_IN_A_ROW:
                log.warning("open_markets pass listed %d events, under half of the %d of the last accepted pass; "
                            "the books keep the tokens of that pass (%d in a row; the list is taken as real "
                            "after %d)", events, self.open_events_accepted, self.short_open_passes,
                            SHORT_PASSES_REFUSED_IN_A_ROW)
                return False
            self.short_open_passes = 0
        self.open_events_accepted = events
        return True

    async def read_closed_markets(self) -> None:
        """One pass over the NFL events that closed in the last CLOSED_LOOKBACK_SECONDS, the most recently
        closed first. An event, and each of its markets, is written the first time it is seen closed and again
        only when a field of its own has changed."""
        events_writer, markets_writer = self.writers[EVENTS_SOURCE], self.writers[MARKETS_SOURCE]
        started = time.monotonic()
        cutoff = utc_now() - timedelta(seconds=CLOSED_LOOKBACK_SECONDS)
        found = {"events": 0, "events_written": 0, "markets": 0, "markets_written": 0,
                 "events_with_no_close_time": 0, "events_listed_twice": 0, "pages": 0, "read_to_the_end": False}
        events_seen: set[str] = set()
        markets_seen: set[str] = set()
        pages = self.pages_of_events(closed_events_query, found)
        async for events, received_at, received_us in pages:
            for event in events:
                when = closed_at(event)
                if when is None:  # it cannot say whether the window has ended: kept, counted, and the pass goes on
                    found["events_with_no_close_time"] += 1
                elif when < cutoff:  # this event and all after it closed before the window
                    found["read_to_the_end"] = True
                    break
                found["events"] += 1
                identity = event_identity(event)
                events_seen.add(identity)
                if new_or_changed(self.closed_events_written, identity, without_markets(event)):
                    events_writer.write(event_line(event, received_at), received_us)
                    found["events_written"] += 1
                for market in event.get("markets") or []:
                    found["markets"] += 1
                    markets_seen.add(market_key(market))
                    if new_or_changed(self.closed_markets_written, market_key(market), market):
                        markets_writer.write(market_line(event, market, received_at), received_us)
                        found["markets_written"] += 1
                await asyncio.sleep(0)
            if found["read_to_the_end"]:
                break
        await pages.aclose()
        if not found.pop("read_to_the_end"):
            return  # stopped part-way
        # what is no longer listed has left the window and will not be seen again
        self.closed_events_written = {key: digest for key, digest in self.closed_events_written.items()
                                      if key in events_seen}
        self.closed_markets_written = {key: digest for key, digest in self.closed_markets_written.items()
                                       if key in markets_seen}
        found.update(seconds=round(time.monotonic() - started, 1), at=utc_now().isoformat())
        self.passes["closed_markets"] = found
        log.info("closed_markets pass: %s", json.dumps(found))

    async def repeat(self, name: str, one_pass: Callable, every: float, writes_to: tuple[str, ...]) -> None:
        """Run `one_pass` again and again, `every` seconds after the last one ended. A pass that fails is
        logged and tried again after RETRY_SECONDS; it never ends the loop, so it never stops the others. A
        pass is skipped while a stream it writes to has too many parts waiting to upload."""
        failures = 0
        while not self.stop.is_set():
            if self.is_held(*writes_to):
                await pause(self.stop, min(every, RETRY_SECONDS))
                continue
            try:
                await one_pass()
                failures, wait = 0, every
            except asyncio.CancelledError:
                raise
            except Exception as error:
                failures += 1
                wait = min(every, RETRY_SECONDS)
                self.passes[f"{name}_last_failure"] = {"at": utc_now().isoformat(), "error": str(error)[:300],
                                                       "failures_in_a_row": failures}
                log.warning("%s pass failed (%d in a row), next try in %.0f s: %s", name, failures, wait, error)
            await pause(self.stop, wait)

    # ---------- order books ----------
    async def read_books(self) -> None:
        """One pass: the book of the first outcome token of every market the last open pass listed with one."""
        await self.first_of(self.tokens_listed, self.stop)  # nothing to ask for until an open pass has finished
        writer, started = self.writers[BOOKS_SOURCE], time.monotonic()
        token_ids = list(self.book_tokens.values())
        found = {"asked": len(token_ids), "returned": 0, "missing": 0, "asked_in_failed_requests": 0,
                 "requests": 0}
        for batch in book_batches(token_ids):
            if self.stop.is_set():
                return
            found["requests"] += 1
            try:
                books = await asyncio.to_thread(self.fetch_books, batch)
            except Exception as error:
                found["asked_in_failed_requests"] += len(batch)
                log.warning("books pass: a request for %d books failed, the pass goes on: %s", len(batch), error)
                continue
            received_at, received_us = received_now()
            for book in books:
                writer.write(book_line(book, received_at), received_us)
            found["returned"] += len(books)
            await pause(self.stop, BOOKS_PAUSE_SECONDS)
        found["missing"] = found["asked"] - found["returned"] - found["asked_in_failed_requests"]
        found.update(seconds=round(time.monotonic() - started, 1), at=utc_now().isoformat())
        self.passes["books"] = found
        log.info("books pass: asked %d, returned %d, missing %d (a market with no resting order has no "
                 "book), %d in failed requests", found["asked"], found["returned"], found["missing"],
                 found["asked_in_failed_requests"])

    @staticmethod
    async def first_of(*events: asyncio.Event) -> None:
        """Return when any one of the events is set."""
        waits = [asyncio.ensure_future(event.wait()) for event in events]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()

    # ---------- uploading ----------
    async def in_upload_thread(self, call: Callable, *arguments):
        return await asyncio.get_running_loop().run_in_executor(self.uploads, call, *arguments)

    def is_held(self, *sources: str) -> bool:
        """True while one of these streams has MAX_PARTS_WAITING closed parts waiting to upload. The loop that
        writes to it then reads nothing, so parts cannot pile up without limit while the bucket cannot be
        reached. The stream and its count are logged, once every PARTS_WAITING_SAID_EVERY_SECONDS."""
        held = [source for source in sources if len(self.pending[source]) >= MAX_PARTS_WAITING]
        for source in held:
            if time.monotonic() - self.held_said_at.get(source, float("-inf")) >= PARTS_WAITING_SAID_EVERY_SECONDS:
                self.held_said_at[source] = time.monotonic()
                log.warning("%s: %d parts are waiting to upload; nothing more is read for it until parts land",
                            source, len(self.pending[source]))
        return bool(held)

    async def flush(self, everything: bool = False) -> None:
        """Close parts that are due (or all of them) and upload every closed part: the streams side by side,
        each stream's own parts in the order they were written. Then each tape's position is saved. One flush
        runs at a time, so the final one waits for a flush the flusher is in the middle of."""
        async with self.flushing:
            for writer in self.writers.values():
                if everything or writer.due():
                    part = writer.close_part()
                    if part:
                        self.pending[writer.source].append(part)
            await asyncio.gather(*(self.upload_waiting_parts(writer) for writer in self.writers.values()))
            await self.save_positions()

    async def upload_waiting_parts(self, writer: PartWriter) -> None:
        """Upload one stream's closed parts, oldest first. A part leaves the line only when it has landed; one
        that fails ends the attempt and stays first in line for the next flush, so nothing is dropped and the
        stream's parts land in order."""
        waiting = self.pending[writer.source]
        while waiting:
            part = waiting[0]
            try:
                manifest = await self.in_upload_thread(writer.upload, part)
            except Exception as error:
                log.warning("upload of %s failed, will retry: %s", part["key"], error)
                return
            waiting.remove(part)
            log.info("landed %s: %d events, %.1f MB raw, %.1f MB gz", manifest["key"], manifest["events"],
                     manifest["raw_bytes"] / 1e6, manifest["gz_bytes"] / 1e6)
            self.landed_through[writer.source] = max(self.landed_through.get(writer.source, 0),
                                                     manifest["last_event_us"] or 0)

    async def save_positions(self) -> None:
        """Save each tape's place: the second of the newest row landed. The stored value is read first and is
        left alone when it is the later one (another instance is ahead), so a place is never moved back; a
        stored time that has not come is overwritten."""
        for source, position_key in self.position_keys.items():
            landed = self.landed_through.get(source, 0)
            if landed <= self.saved_through.get(source, 0):
                continue
            try:
                stored = await self.in_upload_thread(self.sink.get_text, position_key)
                if stored_position_stands(stored, landed, time.time()):
                    log.info("%s holds %s, at or after this instance's %d: left as it is", position_key,
                             stored.strip(), landed)
                else:
                    if (saved_microseconds(stored) or 0) > landed:
                        log.warning("%s held %s, a time that has not come: overwritten with %d", position_key,
                                    stored.strip(), landed)
                    await self.in_upload_thread(self.sink.put_text, position_key, str(landed))
            except Exception as error:  # tried again on the next flush; a restart before then repeats the part
                log.warning("saving %s failed, will retry: %s", position_key, error)
            else:
                self.saved_through[source] = landed

    async def flusher(self) -> None:
        while not self.stop.is_set():
            await self.flush()
            await pause(self.stop, FLUSH_EVERY_SECONDS)

    # ---------- reporting ----------
    def status(self) -> dict:
        sources = {}
        for name, writer in self.writers.items():
            totals = writer.totals
            sources[name] = {"events_landed": totals["events"], "events_in_open_part": writer.events,
                             "raw_bytes_landed": totals["raw_bytes"], "gz_bytes_landed": totals["gz_bytes"],
                             "parts_landed": totals["parts"]}
        now = time.time()
        tapes = {name: {"written_through": follower.position,
                        "seconds_behind": None if follower.position is None else round(now - follower.position),
                        "last_read_at": follower.last_read_at,
                        "reads": follower.reads, "failed_reads": follower.failed_reads,
                        "rows_with_no_readable_time": follower.unreadable_times,
                        "rows_under_a_neighbours_second": follower.stamped_out_of_order,
                        "fields_not_written": dict(follower.fields_not_written)}
                 for name, follower in self.followers.items()}
        return {"service": "market-vs-model polymarket", "sink": str(self.sink),
                "uptime_seconds": round(now - self.started),
                "parts_waiting_to_upload": sum(len(parts) for parts in self.pending.values()),
                "sources": sources, "tapes": tapes, "passes": self.passes}

    async def report(self) -> None:
        """One log line a minute per stream: events per second over the last minute."""
        while not self.stop.is_set():
            await pause(self.stop, 60)
            for name, writer in self.writers.items():
                seen = writer.totals["events"] + writer.events
                log.info("%-20s %8.1f events/s last minute, %12d since start", name,
                         (seen - self.last_minute[name]) / 60, seen)
                self.last_minute[name] = seen

    async def health(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Answer any HTTP request with the service's status as JSON (Cloud Run needs a listening port)."""
        try:
            await asyncio.wait_for(reader.readline(), timeout=5)
            body = json.dumps(self.status()).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    # ---------- running ----------
    def jobs(self) -> list:
        """The loops that read, beside which the flusher runs. The live WebSocket channel (every change to a
        book) joins this list."""
        return [self.report(),
                self.repeat("open_markets", self.read_open_markets, self.markets_every,
                            (EVENTS_SOURCE, MARKETS_SOURCE)),
                self.repeat("closed_markets", self.read_closed_markets, self.closed_every,
                            (EVENTS_SOURCE, MARKETS_SOURCE)),
                self.repeat("books", self.read_books, self.books_every, (BOOKS_SOURCE,)),
                *(follower.follow() for follower in self.followers.values())]

    async def run(self, port: int | None = None) -> None:
        flusher = asyncio.ensure_future(self.flusher())
        readers = [asyncio.ensure_future(job) for job in self.jobs()]
        stopped = asyncio.ensure_future(self.stop.wait())
        server = await asyncio.start_server(self.health, "0.0.0.0", port) if port else None
        log.info("capturing %s into %s", ", ".join(self.writers), self.sink)
        try:
            # Until a stop is asked for (SIGTERM), or a task ends on its own, which means it failed.
            await asyncio.wait([stopped, flusher, *readers], return_when=asyncio.FIRST_COMPLETED)
            self.stop.set()
            await self.wind_down(readers)
        finally:
            stopped.cancel()
            if server:
                server.close()
            await self.flush(everything=True)  # after any flush the flusher is in the middle of
            self.uploads.shutdown(wait=False)
            log.info("stopped; final state %s", json.dumps(self.status()["sources"]))
        failures = [task.exception() for task in [flusher, *readers]
                    if task.done() and not task.cancelled() and task.exception()]
        if failures:  # end with the task's error, so Cloud Run restarts the service
            raise failures[0]

    async def wind_down(self, readers: list[asyncio.Future]) -> None:
        """Give the reading loops SHUTDOWN_WAIT_SECONDS to finish after a stop, then cancel the ones still
        running. The flusher is not among them: it ends by itself, and is never cut off in an upload."""
        _, pending = await asyncio.wait(readers, timeout=SHUTDOWN_WAIT_SECONDS)
        if pending:
            log.warning("%d task(s) still running %.0f s after the stop; cancelling them", len(pending),
                        SHUTDOWN_WAIT_SECONDS)
            for task in pending:
                task.cancel()
            await asyncio.wait(pending, timeout=1)


def stop_on_signals(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    """Set `stop` on SIGTERM or SIGINT. Windows' event loop has no signal handlers, so there it is done by hand."""
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


def main() -> None:
    env = os.environ
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sink", default=env.get("STREAM_SINK", "capture"), help="gs://bucket/prefix or a folder")
    parser.add_argument("--part-seconds", type=float, default=float(env.get("PART_SECONDS", 300)))
    parser.add_argument("--port", type=int, default=int(env["PORT"]) if env.get("PORT") else None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    async def serve() -> None:
        service = Polymarket(args.sink, args.part_seconds)
        stop_on_signals(asyncio.get_running_loop(), service.stop)
        await service.run(args.port)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
