"""Every trade of every settled market in a Kalshi series, read once from the public API into the landing zone.

Run (a one-off Cloud Run job built from the repo-root image, one task, up to three retries):
  python -m ingest.kalshi_trades_history --sink gs://BUCKET/landing --since 2025-08-01
  python -m ingest.kalshi_trades_history --sink gs://BUCKET/landing --series KXNFLSPREAD KXNFLTOTAL
  python -m ingest.kalshi_trades_history --sink some/folder --series KXNFLGAME --limit-markets 6   # a trial
--series defaults to the three series the model prices: KXNFLGAME, KXNFLRSHYDS and KXNFLRECYDS.

Size, from the market lists of December 8, 2026 and a trial of 22 markets: those three series have 48,621
traded markets that closed since August 2025, about 50 million trades, 17 GB of lines (1.5 GB stored) and
about 99,000 calls. At this job's pace that is about 18 hours: 5 for the markets settled before Kalshi's
cut-off and 13 for the ones after, whose endpoint costs five times as much of the rate limit. Listing the
markets, twice, is 112 calls and two minutes of that.

The live capture (stream/kalshi_trades.py) has every trade from December 3, 2026 on. This job reads the ones
before that. For each series it lists the settled markets that closed on or after --since, leaves out the
ones that never traded, and pages through each market's trades into the stream `kalshi_trades_history`. A
line is built by the same function as a line of `kalshi_trades`, so it has the same fields and the same load
reads it; `received_at` is when this job read the trade, `created_time` is when it happened.

Where the trades are (measured December 8, 2026, when GET /historical/cutoff gave 2026-10-08):
  * A market settled before the cut-off is listed by /historical/markets, and all its trades come from
    /historical/trades?ticker=. /markets/trades returns nothing for it.
  * A market settled after it is listed by /markets, and all its trades come from /markets/trades?ticker=,
    the ones made before the cut-off included. /historical/trades has those early ones as well, so reading
    both would write them twice. One endpoint a market is enough, chosen by where the market is listed.
  * The contracts of a market's trades add up to its `volume_fp`: exactly, for 23 of the 25 markets tried.
    So every market is checked against its volume. One that falls short is read from the other endpoint
    too, without writing a trade twice (the cut-off moves, and a market can change sides between the
    listing and the read). One that is still more than SHORT_SHARE short is a failed market (see below).
    One that is off by less is named in the summary and counted as read. That is a question to look into,
    not a known hole: the two markets that did not add up (both games of 2025) were 0.03% and 0.04% short,
    and for both Kalshi's own hourly candles added up to the trades, not to the volume. Expect more 2025
    games among them.

The list of markets. Each tier's list is read twice, and the job goes on only when the second read names
every market of the first; the saved list is the second read. A reply cut short, or an empty one, would
otherwise be saved as the whole list and never read again. The second read asks for pages of another size:
Kalshi answers the same call again within 15 s from a cache, with the very reply that is being checked.
A series that neither tier lists any market for is not saved either.

Politeness. The live capture polls the same API, perhaps from the same address, and must never be starved.
Kalshi's limit is a bucket of 600 tokens that refills at 200 a second (five calls in a row: `remaining` fell
by 50 a call while `reset` grew by 0.22 s a call). Only /markets/trades says what the bucket has left, so the
other calls were measured between two of those (December 8, 2026):
  * /markets/trades costs 50 tokens, as its replies say. Four calls a second would take the whole refill.
  * A page of /markets or of /historical/markets names no cost and takes 50 tokens from that same bucket
    (three different calls took 160 and 150), unless it is answered from the cache.
  * /historical/trades says it costs 10 and takes nothing from that bucket: eight different calls took 8
    tokens, within what the timing of the measurement allows (about 10), where 80 would be their cost.
Every call of this job, the market lists included, goes through one client that spends at most BUDGET_SHARE
of the refill and never makes more than MAX_CALLS_PER_SECOND calls: one /markets/trades call or one page of
a market list a second, and four /historical/trades calls a second. A cost a reply names can only slow the
job down, never speed it up, and the job waits longer when `remaining` shows the bucket being drained by
someone else as well.

When Kalshi fails. A 429, a 5xx or a network error is tried again after 5 s, 10, 20, 40, 80 and then every
120 s, about 15 minutes in all (longer when Kalshi's Retry-After asks, up to 5 minutes a wait). Any other
4xx gets REFUSED_ATTEMPTS tries. A market that still cannot be read goes on the `failed` list and the run
goes on. So does a market whose reply cannot be used: a body or a trade that is not a JSON object, a cursor
that does not move, a page that a cursor led to or that carries one and yet holds no new trade while the
market is short of its volume, more pages than its volume could fill, trades that end more than
SHORT_SHARE under its volume (none at all included), or anything else that raises while it is read.

Failed markets are read again, from their start, at the end of the run and by every later run, and the job
exits 0 only when none is left; with Cloud Run's three retries that is four rounds. A market that has failed
MARKET_FAILURES_TO_LEAVE times fails the same way every time: it is left alone from then on, stays on the
list and is named in the summary for a person, who takes its count out of `failed_times` in the saved
progress to have it read again. One kind of failure is not counted, so that an outage cannot use the count
up: Kalshi not answering (a 429, a 5xx or the network) before any trade of the market was written in that
read. FAILURES_IN_A_ROW_TO_STOP failures in a row, in the pass or among the markets read again, mean Kalshi
is down, refusing this job or not answering as this job expects: the run stops there, to be taken up by the
next one.

The sink. Every read and write of the sink is tried again on the same schedule as a call to Kalshi, about
15 minutes. One that still fails is not a market's failure: it ends the run at once, with nothing saved
past what has landed. Saved state that cannot be used (a list or a progress that is not what this job
writes, or that belong to other arguments or to each other's predecessors) stops its series with a message
naming the two objects to delete, and the other series are still read.

A trade whose count, price or time cannot be read still lands, with null where the number should be (never
a bare NaN, which is not JSON and would stop the warehouse reading its whole part), and is counted. A trade
with no `trade_id` lands too and is counted: nothing can tell it from its own repeat, so each later read
of its market puts it in the stream again and a load keyed on trade_id cannot take the repeats out.

Stopping and starting. The list of markets is saved in the sink the first time (<STATE>/<series>.markets),
so a saved position means the same market after a restart, and the progress (<STATE>/<series>, JSON) names
the list it belongs to. Progress is saved only after the part holding the trades has landed. It records the
last market the pass has dealt with and the markets that failed; a market is never passed over without
being in one of the two. The market being read when the job stopped, and every failed market, is read again
from its start, so any of its trades that had already landed are then in the stream twice. The load of this
stream must therefore keep one of each trade_id, as stg.kalshi_trades does for the live stream.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import math
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterator

import requests

from ingest.kalshi_backfill import KALSHI, SERIES, parse_ts
from stream.kalshi_trades import NUMBER_FIELDS, PAGE_SIZE, created_us, trade_line
from stream.sink import GcsSink, LocalSink, PartWriter, open_sink

log = logging.getLogger("kalshi_trades_history")

STREAM = "kalshi_trades_history"
STATE = "_state/kalshi_trades_history"  # <STATE>/<series> is the progress, <STATE>/<series>.markets the list
USER_AGENT = "trade-history-reader/1.0"
TIMEOUT_SECONDS = (10, 30)  # to connect, and for each wait on the reply
TRADES_PATH = {"historical": "/historical/trades", "live": "/markets/trades"}
MARKETS_PATH = {"historical": "/historical/markets", "live": "/markets"}
OTHER_TIER = {"historical": "live", "live": "historical"}
LISTING_TIERS = ["live", "historical"]  # a market that both tiers list is read from the last one named here
LISTING_PAGE_SIZE = 1000
SECOND_LISTING_PAGE_SIZE = 999  # another size, so that the second read of a list is not answered from the cache
LISTING_PAGE_CAP = 500  # pages of one series in one tier: half a million markets, ten times the largest series
# What a saved list of markets and a saved progress must hold to be used again.
LISTING_FIELDS = ["series", "since", "limit_markets", "listed_at", "listed", "no_volume", "undated", "malformed",
                  "markets"]
COUNTS_OF_PROGRESS = ["markets_read", "trades", "unreadable_trades", "trades_without_id", "contracts", "calls",
                      "rate_limited"]
NAMED_FOR_AN_UNRECONCILED_MARKET = {"ticker", "trades", "contracts", "volume"}

BUCKET_TOKENS = 600.0  # the size of Kalshi's bucket (X-Ratelimit-Limit)
REFILL_PER_SECOND = 200.0  # tokens the bucket regains a second (measured, see the module docstring)
BUDGET_SHARE = 0.25  # the part of that refill this job may spend; the live capture needs the rest
MAX_CALLS_PER_SECOND = 4.0  # the most this job asks of Kalshi, whatever a call costs
LOW_WATER = 300.0  # tokens: with less than this left, someone else is drawing on the bucket too
# Tokens a call costs. The two trade endpoints say so in their replies; the two lists say nothing, and 50 is
# what a page of either took from the bucket when measured (see the module docstring).
PATH_COST = {"/markets/trades": 50.0, "/historical/trades": 10.0, "/markets": 50.0, "/historical/markets": 50.0}
DEFAULT_COST = 50.0  # a call to anywhere else is paced as the dearest call
REPLY_SECONDS = 0.1  # about what one page takes to arrive (0.07 s in the trial), for the time estimate only

# For a 429, a 5xx or a network error from Kalshi, and for a read or write of the sink: eleven waits that add
# up to about 15 minutes.
MAX_ATTEMPTS = 12
REFUSED_ATTEMPTS = 3  # for any other 4xx, which waiting rarely changes
BACKOFF_FIRST_SECONDS = 5.0
BACKOFF_MAX_SECONDS = 120.0
RETRY_AFTER_MAX_SECONDS = 300.0  # the longest single wait Kalshi's Retry-After can ask of this job
FAILURES_IN_A_ROW_TO_STOP = 5
MARKET_FAILURES_TO_LEAVE = 3  # counted failures of one market after which it is left for a person

VOLUME_TOLERANCE = Decimal("0.01")  # contracts: trades are in hundredths, so anything more is a missing trade
SHORT_SHARE = Decimal("0.01")  # a market more than this share under its volume has failed; the trials' were 0.0004
CONTRACTS_PER_TRADE_GUESS = 200.0  # measured on the live tape; used for the time estimate until this run has its own
# A market is given up as failed after PAGE_CAP_TIMES the pages its volume would fill at
# PAGE_CAP_CONTRACTS_PER_TRADE a trade, and never before PAGE_CAP_FLOOR pages. So only a market with more than
# 20,000 trades that average under 8 contracts can meet the cap. The 25 markets of the trials averaged 24 to
# 451 contracts a trade, and the three under 40 had 17, 17 and 129 trades.
PAGE_CAP_CONTRACTS_PER_TRADE = 40.0
PAGE_CAP_TIMES = 5
PAGE_CAP_FLOOR = 20
LOG_EVERY_MARKETS = 500
SUMMARY_NAMES = 40  # the most markets that do not add up named in the summary; the saved progress has them all


class GaveUp(Exception):
    """Kalshi did not answer a request in any attempt: rate-limited, failing or out of reach."""


class Refused(Exception):
    """Kalshi answered a request with a 4xx other than 429 on every one of REFUSED_ATTEMPTS tries."""


class Malformed(Exception):
    """A reply that cannot be used: the wrong shape, a cursor that does not move, pages without end, or two
    reads of one list that do not agree."""


class Short(Exception):
    """A market whose trades are more than SHORT_SHARE under the volume Kalshi lists for it."""


class SinkFailed(Exception):
    """A read or write of the sink that failed on every attempt. Never treated as one market's failure: the run
    ends, and the saved progress is still before everything that had not landed."""


class StateUnusable(Exception):
    """The saved list of markets or the saved progress of a series cannot be used. The message names the two
    objects to delete to start the series again."""


class Stopped(Exception):
    """Too many markets failed in a row to go on."""


# ---------- pace and retries ----------

@dataclass
class Reply:
    """What one GET came back with: the status, the parsed JSON of a 200, and Kalshi's rate-limit headers as
    they arrived (they are bounded where they are used, not trusted here)."""
    status: int
    body: object
    cost: float | None = None
    remaining: float | None = None
    retry_after: float | None = None


def header_number(headers, name: str) -> float | None:
    """A response header as a number, or None when it is missing or not a number."""
    try:
        return float(headers[name])
    except (KeyError, TypeError, ValueError):
        return None


def send(session: requests.Session, url: str, params: dict) -> Reply:
    """One GET. Raises requests.RequestException (or ValueError for a body that is not JSON) on failure."""
    response = session.get(url, params=params, timeout=TIMEOUT_SECONDS)
    body = response.json() if response.status_code == 200 else {}
    return Reply(response.status_code, body, header_number(response.headers, "X-Ratelimit-Cost"),
                 header_number(response.headers, "X-Ratelimit-Remaining"),
                 header_number(response.headers, "Retry-After"))


def bounded(value: object, low: float, high: float) -> float | None:
    """`value` as a number held between `low` and `high`, or None when it is missing, NaN or infinite."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return min(max(number, low), high) if math.isfinite(number) else None


def call_cost(path: str, reported: float | None) -> float:
    """The tokens to pace a call by: what its reply said, but never less than the endpoint is known to cost
    (a missing, zero or NaN header must not switch the pacing off) and never more than the whole bucket."""
    known = PATH_COST.get(path, DEFAULT_COST)
    return bounded(reported, known, BUCKET_TOKENS) or known


def wait_after(cost: float, remaining: float | None) -> float:
    """Seconds to leave after a call that cost `cost` tokens: the time our share of the refill takes to pay
    for it, never less than MAX_CALLS_PER_SECOND allows, and longer when the bucket is running low."""
    cost = bounded(cost, 0.0, BUCKET_TOKENS)
    wait = max((DEFAULT_COST if cost is None else cost) / (BUDGET_SHARE * REFILL_PER_SECOND), 1 / MAX_CALLS_PER_SECOND)
    left = bounded(remaining, 0.0, BUCKET_TOKENS)
    if left is not None and left < LOW_WATER:
        wait += (LOW_WATER - left) / REFILL_PER_SECOND
    return wait


def backoff_seconds(attempt: int, retry_after: float | None) -> float:
    """How long to wait after failed attempt number `attempt` (from 0): 5 s, 10, 20, 40, 80, then 120 each
    time, or what Kalshi's Retry-After asks when that is longer, up to RETRY_AFTER_MAX_SECONDS."""
    asked = bounded(retry_after, 0.0, RETRY_AFTER_MAX_SECONDS) or 0.0
    return max(asked, min(BACKOFF_FIRST_SECONDS * 2 ** attempt, BACKOFF_MAX_SECONDS))


class Client:
    """Every call this job makes to Kalshi, one at a time, no faster than its share of the rate limit."""

    def __init__(self, send_get: Callable[[str, dict], Reply], clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.send_get, self.clock, self.sleep = send_get, clock, sleep
        self.next_call_at = 0.0
        self.calls = 0
        self.rate_limited = 0
        self.costs_noted: set[str] = set()

    def get(self, path: str, params: dict) -> dict:
        """The JSON object one GET returns. A 429, a 5xx or a network error is tried again after a longer wait
        each time, MAX_ATTEMPTS times in all, and then GaveUp is raised. Any other 4xx raises Refused on its
        REFUSED_ATTEMPTS-th time. A 200 that does not carry a JSON object raises Malformed."""
        problem = ""
        refusals = 0
        for attempt in range(MAX_ATTEMPTS):
            wait = self.next_call_at - self.clock()
            if wait > 0:
                self.sleep(wait)
            self.calls += 1
            retry_after = None
            try:
                reply = self.send_get(KALSHI + path, params)
            except (requests.RequestException, ValueError) as error:
                problem = f"{type(error).__name__}: {error}"
                self.next_call_at = self.clock() + wait_after(call_cost(path, None), None)
            else:
                cost = call_cost(path, reply.cost)
                self.next_call_at = self.clock() + wait_after(cost, reply.remaining)
                if reply.status == 200:
                    self.note_cost(path, reply, cost)
                    if not isinstance(reply.body, dict):
                        raise Malformed(f"{path} answered with a {type(reply.body).__name__}, not a JSON object")
                    return reply.body
                problem, retry_after = f"HTTP {reply.status}", reply.retry_after
                if reply.status == 429:
                    self.rate_limited += 1
                elif reply.status < 500:
                    refusals += 1
                    if refusals >= REFUSED_ATTEMPTS:
                        raise Refused(f"HTTP {reply.status} on {path} {params}, {refusals} times")
            if attempt + 1 < MAX_ATTEMPTS:
                pause = backoff_seconds(attempt, retry_after)
                asked = "" if retry_after is None else f" (Retry-After said {retry_after:g} s)"
                about = params.get("ticker") or params.get("series_ticker")
                log.warning("%s on %s %s, attempt %d of %d; waiting %.0f s%s", problem, path, about, attempt + 1,
                            MAX_ATTEMPTS, pause, asked)
                self.sleep(pause)
        raise GaveUp(f"{problem} on {path} {params} after {MAX_ATTEMPTS} attempts")

    def note_cost(self, path: str, reply: Reply, cost: float) -> None:
        """Log, once for each endpoint, what Kalshi says a call costs and what this job paces it as."""
        if path in self.costs_noted:
            return
        self.costs_noted.add(path)
        said = "no cost" if reply.cost is None else f"a cost of {reply.cost:g} tokens"
        left = "nothing about what is left" if reply.remaining is None else f"{reply.remaining:g} tokens left"
        log.info("%s: the reply names %s and %s; paced as %.0f tokens a call", path, said, left, cost)


def page_items(page: dict, name: str) -> list:
    """The list a page carries under `name` (empty when it has none); Malformed when it is not a list."""
    items = page.get(name) or []
    if not isinstance(items, list):
        raise Malformed(f"`{name}` is a {type(items).__name__}, not a list")
    return items


# ---------- the sink ----------

@contextmanager
def sink_step(what: str) -> Iterator[None]:
    """Make any failure of one step of writing a part a SinkFailed, which ends the run."""
    try:
        yield
    except SinkFailed:
        raise
    except Exception as error:
        raise SinkFailed(f"{what} failed: {type(error).__name__}: {error}") from error


def keep_trying(action: Callable[[], object], what: str, sleep: Callable[[float], None]) -> object:
    """Do one read or write of the sink, trying again after a failure on the schedule a call to Kalshi gets.
    SinkFailed when MAX_ATTEMPTS have failed."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            return action()
        except Exception as error:
            if attempt + 1 == MAX_ATTEMPTS:
                raise SinkFailed(f"{what} failed {MAX_ATTEMPTS} times: {type(error).__name__}: {error}") from error
            pause = backoff_seconds(attempt, None)
            log.warning("%s failed, attempt %d of %d; waiting %.0f s: %s: %s", what, attempt + 1, MAX_ATTEMPTS, pause,
                        type(error).__name__, error)
            sleep(pause)
    raise SinkFailed(f"{what} was not tried")


class PatientSink:
    """A sink whose every read and write is tried again after a failure, for as long as a call to Kalshi is."""

    def __init__(self, sink: LocalSink | GcsSink, sleep: Callable[[float], None] = time.sleep) -> None:
        self.sink, self.sleep = sink, sleep

    def put(self, local_path: Path, key: str) -> None:
        """Upload one file."""
        keep_trying(lambda: self.sink.put(local_path, key), f"the upload of {key}", self.sleep)

    def put_text(self, key: str, text: str) -> None:
        """Write one small text object."""
        keep_trying(lambda: self.sink.put_text(key, text), f"writing {key}", self.sleep)

    def get_text(self, key: str) -> str | None:
        """One small text object, or None when the sink has none of that name."""
        return keep_trying(lambda: self.sink.get_text(key), f"reading {key}", self.sleep)

    def __str__(self) -> str:
        return str(self.sink)


# ---------- the markets to read ----------

def ticker_of(market: object) -> str | None:
    """The market's ticker, or None when the listing's entry is not an object with one."""
    ticker = market.get("ticker") if isinstance(market, dict) else None
    return ticker if isinstance(ticker, str) and ticker else None


def closed_at(market: dict) -> datetime | None:
    """When the market closed, or None when it has no readable close time. Kalshi's times are UTC, so one
    that names no time zone is read as UTC."""
    try:
        closed = parse_ts(market["close_time"])
    except (KeyError, AttributeError, TypeError, ValueError):
        return None
    return closed if closed.tzinfo else closed.replace(tzinfo=timezone.utc)


def listed_volume(market: dict) -> Decimal | None:
    """The contracts Kalshi says the market traded (the field's name differs between tiers), or None when
    that is not a finite number of zero or more."""
    try:
        volume = Decimal(str(market.get("volume_fp") or market.get("volume") or 0))
    except InvalidOperation:
        return None
    return volume if volume.is_finite() and volume >= 0 else None


def listed_markets(series: str, tier: str, client: Client, page_size: int) -> list:
    """Every settled market one tier lists for the series, following the pages to the one with no cursor.
    Malformed when the pages do not end: a cursor that comes back unchanged, a page with more to come that
    lists nothing new, or more than LISTING_PAGE_CAP pages."""
    path = MARKETS_PATH[tier]
    markets: list = []
    tickers: set[str] = set()
    cursor = None
    for _ in range(LISTING_PAGE_CAP):
        params = {"series_ticker": series, "limit": page_size}
        if tier == "live":
            params["status"] = "settled"
        if cursor:
            params["cursor"] = cursor
        page = client.get(path, params)
        new = [market for market in page_items(page, "markets") if ticker_of(market) not in tickers]
        markets += new
        tickers.update(ticker_of(market) for market in new if ticker_of(market))
        next_cursor = page.get("cursor")
        if not next_cursor:
            return markets
        if next_cursor == cursor:
            raise Malformed(f"{path} gave back the cursor it was sent for {series}")
        if not new:
            raise Malformed(f"a page of {path} for {series} with more to come listed no market it had not already")
        cursor = next_cursor
    raise Malformed(f"{path} for {series} went past {LISTING_PAGE_CAP} pages")


def listed_twice(series: str, tier: str, client: Client) -> list:
    """One tier's settled markets for the series as a second read gave them, once that read has been found to
    name every market of the first. Markets that settled between the two are in the second only, which is
    fine. Malformed when the second lacks one: a reply was cut short, and the list is not to be trusted."""
    path = MARKETS_PATH[tier]
    first = {ticker_of(market) for market in listed_markets(series, tier, client, LISTING_PAGE_SIZE)} - {None}
    again = listed_markets(series, tier, client, SECOND_LISTING_PAGE_SIZE)
    second = {ticker_of(market) for market in again} - {None}
    log.info("%s: %s named %d settled markets when first read and %d when read again", series, path, len(first),
             len(second))
    missing = sorted(first - second)
    if missing:
        raise Malformed(f"two reads of {path} for {series} do not agree: {len(missing)} of the {len(first)} markets "
                        f"of the first are not among the {len(second)} of the second, {missing[0]} for one")
    return again


def settled_markets(series: str, since: datetime, client: Client) -> dict:
    """The settled markets of one series that closed on or after `since`, from both of Kalshi's tiers.

    Returns {"listed", "no_volume", "undated", "malformed", "markets"}: how many markets closed in time, how
    many of those never traded (left out), how many had no readable close time (left out), how many entries
    had no ticker or no readable volume (left out, and logged), and the rest sorted by ticker, each as
    [ticker, tier, volume]. `volume` is Kalshi's contract count as text; the trades are checked against it.
    Malformed when neither tier lists any market: a series has settled markets, or it is not the series meant.
    """
    by_ticker: dict[str, tuple[str, dict]] = {}
    counts = {"listed": 0, "no_volume": 0, "undated": 0, "malformed": 0}
    for tier in LISTING_TIERS:
        for market in listed_twice(series, tier, client):
            if ticker_of(market) is None:
                counts["malformed"] += 1
                log.warning("%s: an entry of the %s list has no ticker and is left out: %.200r", series, tier, market)
            else:
                by_ticker[market["ticker"]] = (tier, market)
    if not by_ticker:
        raise Malformed(f"neither tier lists a settled market for {series}")
    markets = []
    for ticker, (tier, market) in sorted(by_ticker.items()):
        closed, volume = closed_at(market), listed_volume(market)
        if closed is None:
            counts["undated"] += 1
        elif closed < since:
            continue
        elif volume is None:
            counts["malformed"] += 1
            log.warning("%s has no readable volume and is left out: %.100r", ticker, market.get("volume_fp"))
        else:
            counts["listed"] += 1
            if volume == 0:
                counts["no_volume"] += 1
            else:
                markets.append([ticker, tier, str(volume)])
    return dict(counts, markets=markets)


def spread(items: list, count: int) -> list:
    """`count` items taken evenly from first to last, so a trial meets both tiers and both seasons."""
    if count >= len(items):
        return list(items)
    if count <= 1:
        return items[:count]
    return [items[round(position * (len(items) - 1) / (count - 1))] for position in range(count)]


# ---------- saved state ----------

def unusable(sink: PatientSink, series: str, why: str) -> StateUnusable:
    """The exception for saved state of a series that cannot be used: why, and exactly what to delete."""
    return StateUnusable(f"the saved state of {series} cannot be used: {why}. To start {series} again, delete both "
                         f"{sink}/{STATE}/{series} and {sink}/{STATE}/{series}.markets. Trades that have landed stay, "
                         f"and the ones read again are repeats that a load keeping one of each trade_id removes.")


def parsed_listing(text: str) -> dict:
    """A saved list of markets, checked to be one. ValueError, saying what is wrong, when it is not."""
    try:
        listing = json.loads(text)
    except ValueError as error:
        raise ValueError(f"its list of markets is not JSON ({error})") from error
    if not isinstance(listing, dict):
        raise ValueError("its list of markets is not a JSON object")
    lacking = [name for name in LISTING_FIELDS if name not in listing]
    if lacking:
        raise ValueError(f"its list of markets lacks {', '.join(lacking)}")
    if not isinstance(listing["markets"], list):
        raise ValueError("the `markets` of its list is not a list")
    for market in listing["markets"]:
        if not (isinstance(market, list) and len(market) == 3 and isinstance(market[0], str)
                and market[1] in TRADES_PATH and listed_volume({"volume_fp": market[2]}) is not None):
            raise ValueError(f"the entry {market!r:.120} of its list of markets is not [ticker, tier, volume]")
    return listing


def pinned_listing(sink: PatientSink, series: str, since: datetime, limit_markets: int | None,
                   client: Client) -> dict:
    """The list of markets this sink is working through for the series: read back when an earlier run saved
    it, otherwise made now and saved. StateUnusable when the saved list is not one, or was made for other
    arguments."""
    key = f"{STATE}/{series}.markets"
    asked = {"series": series, "since": since.isoformat(), "limit_markets": limit_markets}
    saved = sink.get_text(key)
    if saved is None:
        made = dict(asked, listed_at=datetime.now(timezone.utc).isoformat(), **settled_markets(series, since, client))
        if limit_markets is not None:
            made["markets"] = spread(made["markets"], limit_markets)
        sink.put_text(key, json.dumps(made))
        return made
    try:
        listing = parsed_listing(saved)
    except ValueError as error:
        raise unusable(sink, series, str(error)) from error
    made_for = {name: listing[name] for name in asked}
    if made_for != asked:
        raise unusable(sink, series, f"its list of markets was made for {made_for}, not for {asked} (run with those "
                                     f"arguments to go on with it)")
    return listing


@dataclass
class Progress:
    """How far a series has got through one saved list of markets, which the first four fields name.

    The pass has dealt with every market up to and including number `finished`: each of those has landed in
    full or is in `failed`. A `failed` market may have landed in part. `failed_times` has, for each, its
    failures that count towards MARKET_FAILURES_TO_LEAVE. `trades_without_id` counts the lines written for
    such trades by every read that came to an end, repeats included."""
    series: str = ""
    since: str = ""
    listed_at: str = ""
    markets_in_list: int = 0
    finished: int = -1
    ticker: str | None = None
    markets_read: int = 0
    trades: int = 0
    unreadable_trades: int = 0
    trades_without_id: int = 0
    contracts: float = 0.0
    calls: int = 0
    rate_limited: int = 0
    failed: list[str] = field(default_factory=list)
    failed_times: dict[str, int] = field(default_factory=dict)
    unreconciled: list[dict] = field(default_factory=list)
    complete: bool = False


def is_count(value: object) -> bool:
    """True for a number of zero or more that is not a true or false."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def fits(progress: Progress, listing: dict) -> bool:
    """True when a saved progress holds what this job writes and points inside the list of markets."""
    tickers = {market[0] for market in listing["markets"]}
    return (isinstance(progress.finished, int) and -1 <= progress.finished < len(listing["markets"])
            and all(is_count(getattr(progress, name)) for name in COUNTS_OF_PROGRESS)
            and isinstance(progress.failed, list)
            and all(isinstance(ticker, str) and ticker in tickers for ticker in progress.failed)
            and isinstance(progress.failed_times, dict)
            and all(isinstance(times, int) for times in progress.failed_times.values())
            and isinstance(progress.unreconciled, list)
            and all(isinstance(market, dict) and NAMED_FOR_AN_UNRECONCILED_MARKET <= set(market)
                    for market in progress.unreconciled))


def load_progress(sink: PatientSink, series: str, listing: dict) -> Progress:
    """The progress an earlier run saved for the series, or a fresh one. StateUnusable when the saved progress
    cannot be read, belongs to another list of markets than the one saved beside it (its position would
    point at the wrong market), or does not fit that list."""
    belongs_to = {"series": listing["series"], "since": listing["since"], "listed_at": listing["listed_at"],
                  "markets_in_list": len(listing["markets"])}
    saved = sink.get_text(f"{STATE}/{series}")
    if saved is None:
        return Progress(**belongs_to)
    try:
        progress = Progress(**json.loads(saved))
    except (TypeError, ValueError) as error:
        raise unusable(sink, series, f"its progress cannot be read ({type(error).__name__}: {error})") from error
    saved_for = {name: getattr(progress, name) for name in belongs_to}
    if saved_for != belongs_to:
        raise unusable(sink, series, f"its progress is for the list of markets {saved_for}, and the list saved beside "
                                     f"it is {belongs_to}")
    if not fits(progress, listing):
        raise unusable(sink, series, "its progress does not fit its list of markets (a position past the end, a "
                                     "failed market the list does not have, or a count that is not a number)")
    return progress


# ---------- landing ----------

def trade_time_us(trade: dict) -> int | None:
    """When the trade happened, in microseconds since 1970, or None when its time cannot be read. A time that
    names no time zone is among those: created_us raises TypeError for one."""
    try:
        return created_us(trade)
    except TypeError:
        return None


def no_bad_numbers(value: object) -> object:
    """`value` with every NaN and infinity, however deep, replaced by None."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: no_bad_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [no_bad_numbers(item) for item in value]
    return value


class Landing:
    """The open part of the history stream, and the period its trades cover."""

    def __init__(self, writer: PartWriter) -> None:
        self.writer = writer
        self.earliest_us: int | None = None
        self.latest_us: int | None = None

    def write(self, trade: dict, received_at: str) -> None:
        """Add one trade to the open part, as a line of the live stream's shape that is always valid JSON."""
        when = trade_time_us(trade)
        line = trade_line(trade, received_at)
        if "NaN" in line or "Infinity" in line:  # how json.dumps writes the numbers that JSON does not have
            line = json.dumps(no_bad_numbers(json.loads(line)), separators=(",", ":"), allow_nan=False)
        with sink_step("writing a trade to the open part"):
            self.writer.write(line, when)
        if when is not None:
            self.earliest_us = when if self.earliest_us is None else min(self.earliest_us, when)
            self.latest_us = when if self.latest_us is None else max(self.latest_us, when)

    def due(self) -> bool:
        """True when the open part is big enough or old enough to land."""
        return self.writer.due()

    def land(self) -> dict | None:
        """Close the open part and upload it. Returns its manifest, or None when the part was empty. Trades
        arrive newest first, market after market, so the manifest's first_event_us and last_event_us are set
        to the earliest and the latest trade in the part."""
        with sink_step("closing the open part"):
            part = self.writer.close_part()
        if part is None:
            return None
        part["manifest"].update(first_event_us=self.earliest_us, last_event_us=self.latest_us)
        self.earliest_us = self.latest_us = None
        with sink_step(f"landing {part['key']}"):
            manifest = self.writer.upload(part)
        log.info("landed %s: %d trades, %.1f MB raw, %.1f MB gz", manifest["key"], manifest["events"],
                 manifest["raw_bytes"] / 1e6, manifest["gz_bytes"] / 1e6)
        return manifest


# ---------- reading ----------

@dataclass
class Tally:
    """What has been written for one market in one read of it."""
    trades: int = 0
    contracts: Decimal = Decimal(0)
    unreadable: int = 0  # trades whose count, price or time could not be read
    without_id: int = 0  # trades with no trade_id


def unreadable(trade: dict) -> bool:
    """True when the trade's time, its count or one of its prices cannot be read: missing, not a number, NaN
    or infinite. Its line carries null where such a number should be."""
    if trade_time_us(trade) is None:
        return True
    return any(bounded(trade.get(name), -math.inf, math.inf) is None for name in NUMBER_FIELDS.values())


def contracts_of(trade: dict) -> Decimal:
    """The trade's size in contracts, exactly as Kalshi wrote it; zero when it is not a finite number."""
    try:
        contracts = Decimal(str(trade.get("count_fp")))
    except InvalidOperation:
        return Decimal(0)
    return contracts if contracts.is_finite() else Decimal(0)


def page_cap(market: list) -> int:
    """The most pages one tier may return for the market before it is given up as failed."""
    pages_of_small_trades = float(market[2]) / (PAGE_CAP_CONTRACTS_PER_TRADE * PAGE_SIZE)
    return max(PAGE_CAP_FLOOR, math.ceil(PAGE_CAP_TIMES * pages_of_small_trades))


def trade_pages(market: list, tier: str, client: Client) -> Iterator[tuple[list, bool]]:
    """Each page of one market's trades from one tier, as Kalshi orders them (newest first), with whether
    Kalshi says more is to come (the page carries a cursor). The pages end at the first one without a
    cursor. Malformed when a cursor comes back unchanged or the pages pass the market's cap."""
    ticker, path, cap = market[0], TRADES_PATH[tier], page_cap(market)
    cursor = None
    for _ in range(cap):
        params = {"ticker": ticker, "limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        page = client.get(path, params)
        next_cursor = page.get("cursor")
        if next_cursor and next_cursor == cursor:
            raise Malformed(f"{path} gave back the cursor it was sent for {ticker}")
        yield page_items(page, "trades"), bool(next_cursor)
        if not next_cursor:
            return
        cursor = next_cursor
    raise Malformed(f"{path} went past {cap} pages for {ticker}, whose volume is {market[2]} contracts")


def new_trades(trades: list, ticker: str, returned: set[str]) -> list[dict]:
    """The trades of one page that their tier had not sent before, their ids added to `returned`. Malformed
    when one is not a JSON object."""
    new = []
    for trade in trades:
        if not isinstance(trade, dict):
            raise Malformed(f"{ticker}: a trade that is a {type(trade).__name__}, not a JSON object")
        trade_id = trade.get("trade_id")
        if trade_id and trade_id in returned:
            continue
        if trade_id:  # a trade without an id cannot be matched again, so it is never left out
            returned.add(trade_id)
        new.append(trade)
    return new


def adds_up(market: list, tally: Tally) -> bool:
    """True when the contracts written for the market equal the volume Kalshi lists for it."""
    return abs(tally.contracts - Decimal(market[2])) <= VOLUME_TOLERANCE


def read_tier(market: list, tier: str, client: Client, landing: Landing, written: set[str], tally: Tally,
              checkpoint: Callable[[], None]) -> None:
    """Write every trade of the market that one tier has and `written` does not, adding to the tally.

    Kalshi hands out a cursor only when more trades follow: a last page that is exactly full carries none
    (tried on both tiers, December 8, 2026). So a page that a cursor led to, or that carries one, and yet
    holds no trade the tier had not already sent means the pages are going round in a circle or the list
    was cut short. That is Malformed, unless the market's trades already add up to its volume: then nothing
    is missing and the page is taken as the end."""
    ticker = market[0]
    returned: set[str] = set()
    for number, (trades, more) in enumerate(trade_pages(market, tier, client), start=1):
        received_at = datetime.now(timezone.utc).isoformat()
        new = new_trades(trades, ticker, returned)
        if not new and (more or number > 1):
            if adds_up(market, tally):
                return
            raise Malformed(f"{ticker}: page {number} of {TRADES_PATH[tier]} held no trade it had not sent before, "
                            f"though a cursor said there was more")
        for trade in new:
            trade_id = trade.get("trade_id")
            if trade_id and trade_id in written:
                continue  # the other tier has it as well, and it is already in the stream
            if trade_id:
                written.add(trade_id)
            landing.write(trade, received_at)
            tally.trades += 1
            tally.unreadable += unreadable(trade)
            tally.without_id += not trade_id
            tally.contracts += contracts_of(trade)
        if landing.due():
            checkpoint()


def read_market(market: list, tally: Tally, client: Client, landing: Landing, checkpoint: Callable[[], None]) -> None:
    """Write all the trades of one market, adding to the tally: from the tier that lists it, and from the
    other tier too when those fall short of the market's volume. `checkpoint` is called whenever a part is
    ready to land. Short when the trades of both tiers end more than SHORT_SHARE under the volume."""
    ticker, tier, volume = market
    written: set[str] = set()
    read_tier(market, tier, client, landing, written, tally, checkpoint)
    if not adds_up(market, tally) and tally.contracts < Decimal(volume):
        log.info("%s: %s contracts read from the %s tier of %s traded; reading the %s tier too", ticker,
                 tally.contracts, tier, volume, OTHER_TIER[tier])
        read_tier(market, OTHER_TIER[tier], client, landing, written, tally, checkpoint)
    if tally.contracts < Decimal(volume) * (1 - SHORT_SHARE):
        raise Short(f"read short: {tally.trades} trades of {tally.contracts} contracts came from the two tiers, and "
                    f"Kalshi lists a volume of {volume}")


def hours_left(markets: list, contracts_per_trade: float) -> float:
    """About how long the given markets will take: one call each and one more for every page of trades their
    volume suggests, at the pace of each market's tier."""
    seconds = 0.0
    for _, tier, volume in markets:
        calls = 1 + float(volume) / (contracts_per_trade * PAGE_SIZE)
        seconds += calls * (wait_after(PATH_COST[TRADES_PATH[tier]], None) + REPLY_SECONDS)
    return seconds / 3600


class SeriesRun:
    """One series being read: its saved list of markets, how far it has got, and where its trades land."""

    def __init__(self, series: str, listing: dict, progress: Progress, sink: PatientSink, landing: Landing,
                 client: Client) -> None:
        self.series, self.markets, self.progress = series, listing["markets"], progress
        self.sink, self.landing, self.client = sink, landing, client

    def checkpoint(self) -> None:
        """Land the open part, then save how far the series has got: never the other way round."""
        self.landing.land()
        self.sink.put_text(f"{STATE}/{self.series}", json.dumps(asdict(self.progress)))

    def read(self, market: list) -> bool:
        """Read one market and add what was written to the progress. True when it was read in full. Whatever
        goes wrong with one market (Kalshi failing, a reply that cannot be used, a record nobody expected) is
        logged with its kind and makes that market a failed one. Only a failure of the sink ends the run."""
        ticker, progress = market[0], self.progress
        calls_before, limited_before = self.client.calls, self.client.rate_limited
        tally, problem = Tally(), None
        try:
            read_market(market, tally, self.client, self.landing, self.checkpoint)
        except SinkFailed:
            raise
        except Exception as error:
            problem = error
        progress.calls += self.client.calls - calls_before
        progress.rate_limited += self.client.rate_limited - limited_before
        progress.trades_without_id += tally.without_id
        if tally.without_id:
            log.warning("%s: %d of the trades written have no trade_id; every later read of the market writes them "
                        "again, and a load keyed on trade_id cannot take those repeats out", ticker, tally.without_id)
        if problem is not None:
            # Not counted: Kalshi not answering before anything was written. That is an outage, which says nothing
            # of the market and repeats no trade; every other failure is likely to end the same way next time.
            if tally.trades or not isinstance(problem, GaveUp):
                progress.failed_times[ticker] = progress.failed_times.get(ticker, 0) + 1
            times = progress.failed_times.get(ticker, 0)
            fate = "is left for a person from now on" if times >= MARKET_FAILURES_TO_LEAVE else "will be read again"
            log.error("%s could not be read in full and %s: %s: %s (%d of its trades were written by this read; %d of "
                      "the %d failures after which it is left are counted)", ticker, fate, type(problem).__name__,
                      problem, tally.trades, times, MARKET_FAILURES_TO_LEAVE)
            return False
        progress.failed_times.pop(ticker, None)
        progress.markets_read += 1
        progress.trades += tally.trades
        progress.unreadable_trades += tally.unreadable
        progress.contracts += float(tally.contracts)
        if tally.unreadable:
            log.warning("%s: %d of its %d trades have a count, a price or a time that could not be read; null was "
                        "written for those numbers", ticker, tally.unreadable, tally.trades)
        if not adds_up(market, tally):
            log.warning("%s: %d trades of %s contracts were read, but its volume is %s", ticker, tally.trades,
                        tally.contracts, market[2])
            progress.unreconciled.append({"ticker": ticker, "trades": tally.trades,
                                          "contracts": str(tally.contracts), "volume": market[2]})
        return True

    def stopped(self, failures_in_a_row: int, ticker: str, where: str) -> Stopped:
        """The exception for too many failures in a row, saying where the run stops."""
        return Stopped(f"{failures_in_a_row} {self.series} markets in a row could not be read {where}, the last one "
                       f"{ticker}; {len(self.progress.failed)} markets are on the failed list, and the next run goes "
                       f"on from here")

    def pass_over_the_list(self) -> None:
        """Read every market after the last one the pass dealt with. Raises Stopped, with the progress saved,
        when FAILURES_IN_A_ROW_TO_STOP markets in a row could not be read."""
        progress, failures_in_a_row = self.progress, 0
        for index in range(progress.finished + 1, len(self.markets)):
            ticker = self.markets[index][0]
            read_in_full = self.read(self.markets[index])
            if not read_in_full:
                progress.failed.append(ticker)
            progress.finished, progress.ticker = index, ticker  # saved only together with the line above it
            failures_in_a_row = 0 if read_in_full else failures_in_a_row + 1
            if not read_in_full or self.landing.due():
                self.checkpoint()
            if failures_in_a_row >= FAILURES_IN_A_ROW_TO_STOP:
                where = f"in the pass (at number {index + 1} of {len(self.markets)})"
                raise self.stopped(failures_in_a_row, ticker, where)
            if (index + 1) % LOG_EVERY_MARKETS == 0:
                per_trade = progress.contracts / progress.trades if progress.trades else CONTRACTS_PER_TRADE_GUESS
                log.info("%s: %d of %d markets, %d trades, %d calls, %d rate-limit replies (429), %d failed so far, "
                         "about %.1f hours left", self.series, index + 1, len(self.markets), progress.trades,
                         progress.calls, progress.rate_limited, len(progress.failed),
                         hours_left(self.markets[index + 1:], per_trade))
        progress.complete = True

    def read_failed_again(self) -> None:
        """Read once more every market on the failed list, whichever run put it there, except the ones that
        have MARKET_FAILURES_TO_LEAVE failures counted against them. One that is now read in full comes
        off the list; the trades it had landed before are then in the stream twice. Raises Stopped, with the
        progress saved, when FAILURES_IN_A_ROW_TO_STOP of them in a row fail again."""
        progress, failures_in_a_row = self.progress, 0
        by_ticker = {market[0]: market for market in self.markets}
        for ticker in list(progress.failed):
            if progress.failed_times.get(ticker, 0) >= MARKET_FAILURES_TO_LEAVE:
                continue
            read_in_full = self.read(by_ticker[ticker])
            if read_in_full:
                progress.failed.remove(ticker)
                log.info("%s was read in full this time", ticker)
            failures_in_a_row = 0 if read_in_full else failures_in_a_row + 1
            self.checkpoint()
            if failures_in_a_row >= FAILURES_IN_A_ROW_TO_STOP:
                raise self.stopped(failures_in_a_row, ticker, "when read again")


def run_series(series: str, since: datetime, sink: PatientSink, landing: Landing, client: Client,
               limit_markets: int | None = None) -> tuple[dict, Progress]:
    """Read the series from where the last run stopped: the rest of the pass over its markets, then the
    failed markets once more. Returns the list of markets and the progress. Raises Stopped when
    FAILURES_IN_A_ROW_TO_STOP markets in a row could not be read."""
    listing = pinned_listing(sink, series, since, limit_markets, client)
    progress = load_progress(sink, series, listing)
    markets = listing["markets"]
    log.info("%s: %d markets closed on or after %s; %d never traded and are skipped, %d had no close time, %d "
             "were malformed; %d to read, %d of them already dealt with, %d of those on the failed list; about %.1f "
             "hours", series, listing["listed"], since.date(), listing["no_volume"], listing["undated"],
             listing["malformed"], len(markets), progress.finished + 1, len(progress.failed),
             hours_left(markets[progress.finished + 1:], CONTRACTS_PER_TRADE_GUESS))
    if progress.complete and not progress.failed:
        return listing, progress
    run = SeriesRun(series, listing, progress, sink, landing, client)
    run.pass_over_the_list()
    run.read_failed_again()
    run.checkpoint()
    return listing, progress


def summary(series: str, listing: dict, progress: Progress) -> list[str]:
    """The lines that say what happened to every market of the series."""
    lines = [f"{series}: {listing['listed']} markets listed, {listing['no_volume']} skipped for no volume, "
             f"{listing['undated']} skipped for no close time, {listing['malformed']} skipped as malformed, "
             f"{progress.markets_read} of {len(listing['markets'])} read in full, {progress.trades} trades in those "
             f"({progress.unreadable_trades} with a count, price or time that could not be read), "
             f"{progress.calls} trade calls, {progress.rate_limited} rate-limit replies (429)"]
    left = {ticker: progress.failed_times[ticker] for ticker in progress.failed
            if progress.failed_times.get(ticker, 0) >= MARKET_FAILURES_TO_LEAVE}
    still_to_do = [ticker for ticker in progress.failed if ticker not in left]
    if still_to_do:
        lines.append(f"{series}: {len(still_to_do)} markets could not be read in full and are still to do. Part of "
                     f"their trades may already be in the stream. The next run reads each again from its start, and "
                     f"a load that keeps one of each trade_id removes the repeats: {' '.join(still_to_do)}")
    if left:
        lines.append(f"{series}: {len(left)} markets failed {MARKET_FAILURES_TO_LEAVE} times or more and are left "
                     f"for a person: no run reads them again while `failed_times` in {STATE}/{series} counts them. "
                     f"Part of their trades may be in the stream: "
                     + " ".join(f"{ticker} ({times} times)" for ticker, times in left.items()))
    if progress.trades_without_id:
        lines.append(f"{series}: {progress.trades_without_id} lines were written for trades with no trade_id. Each "
                     f"read of their market writes them again, and a load keyed on trade_id cannot remove the repeats")
    if progress.unreconciled:
        lines.append(f"{series}: {len(progress.unreconciled)} markets do not add up to their volume (all are in "
                     f"{STATE}/{series}; their trades are in the stream)")
    for market in progress.unreconciled[:SUMMARY_NAMES]:
        lines.append(f"{series}: {market['ticker']} does not add up: {market['trades']} trades of "
                     f"{market['contracts']} contracts against a volume of {market['volume']}")
    return lines


def run_all(series_names: list[str], since: datetime, sink: PatientSink, landing: Landing, client: Client,
            limit_markets: int | None = None) -> int:
    """Read each series in turn and log its summary. Returns the exit code: 0 only when every series has been
    passed over in full and no market is left on a failed list. A series with failed markets, one whose list
    of markets Kalshi will not give in a usable form, or one whose saved state cannot be used does not keep
    the next series from being read. Kalshi being down does: the next series would meet the same."""
    exit_code = 0
    for series in series_names:
        try:
            listing, progress = run_series(series, since, sink, landing, client, limit_markets)
        except (Stopped, GaveUp) as error:
            log.error("%s: stopped, to be taken up by the next run: %s", series, error)
            return 1
        except (Malformed, Refused) as error:
            log.error("%s: its list of markets could not be had, so none of it was read (%s): %s", series,
                      type(error).__name__, error)
            exit_code = 1
            continue
        except StateUnusable as error:
            log.error("%s: not read: %s", series, error)
            exit_code = 1
            continue
        for line in summary(series, listing, progress):
            log.info(line)
        if progress.failed:
            exit_code = 1
    return exit_code


def open_session() -> requests.Session:
    """The HTTP session every call of this job goes through."""
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


def main() -> None:
    """Read each series named on the command line; exit 1 while any market is still to read."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--sink", required=True, help="gs://bucket/prefix or a local folder")
    parser.add_argument("--series", nargs="+", default=SERIES)
    parser.add_argument("--since", default="2025-08-01", help="markets that closed on or after this UTC date")
    parser.add_argument("--limit-markets", type=int, default=None,
                        help="for a trial: read only this many markets of each series, spread evenly through the list")
    args = parser.parse_args()
    since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    sink = PatientSink(open_sink(args.sink))
    session = open_session()
    client = Client(lambda url, params: send(session, url, params))
    landing = Landing(PartWriter(STREAM, sink))
    raise SystemExit(run_all(args.series, since, sink, landing, client, args.limit_markets))


if __name__ == "__main__":
    main()
