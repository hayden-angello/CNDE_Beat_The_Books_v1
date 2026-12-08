"""The Polymarket collector (stream/polymarket.py), with stand-ins for its three services: no network."""
import asyncio
import gzip
import json
import logging
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest
import requests

from stream import polymarket
from stream.polymarket import (AT_PAGE_CAP, AT_POSITION, AT_TAPE_END, FILLS, TRADES, Polymarket, TapeFollower,
                               read_tape)
from stream.sink import LocalSink, PartWriter

BASE = 1_700_000_000  # a fixed second in 2023: in the past for any clock these tests run under
SETTLE = polymarket.SETTLE_SECONDS  # the tests hold for any value of it from 1 s up
KEPT = list(polymarket.KEPT_TRADE_FIELDS)
PROFILE = {"name", "pseudonym", "bio", "profile_image", "profile_image_optimized"}
STREAMS = {"polymarket_events", "polymarket_markets", "polymarket_books", "polymarket_trades", "polymarket_fills"}


def trade(second, wallet="0xwallet", size=10.0, tx=None):
    """A row of the tape as the Data API returns it, profile fields included, in the API's order."""
    return {"proxy_wallet": wallet, "side": "BUY", "token_id": "7001", "condition_id": "0xcondition", "size": size,
            "price": 0.5, "timestamp": second, "title": "Chiefs vs. Rams", "slug": "nfl-kc-lar-2026-12-06",
            "icon": "https://example.com/market.png", "event_slug": "nfl-kc-lar-2026-12-06", "outcome": "Chiefs",
            "outcome_index": 0, "name": "A Person", "pseudonym": "Quiet-Otter", "bio": "about me",
            "profile_image": "https://example.com/me.png", "profile_image_optimized": "https://example.com/small.png",
            "transaction_hash": tx or f"0xhash{second}"}


def head(settled):
    """The tape's two newest rows at the moment every second up to `settled` has settled, and none after it.
    Two, because the reader does not take the word of one row for where the tape's head is."""
    return [trade(settled + SETTLE), trade(settled + SETTLE)]


def past(position):
    """Two rows from before a position: a walk ends on the page whose last two rows are that old."""
    return [trade(position - 5), trade(position - 5)]


class FakeTape:
    """The trade tape over a list of rows held newest first: `page` rows to a page, a cursor to the page before."""

    def __init__(self, rows, page=2, failures=0):
        self.rows, self.page, self.failures = list(rows), page, failures
        self.asked = []  # every query, in order

    def add_newest(self, *rows):
        self.rows = list(rows) + self.rows

    def __call__(self, params):
        self.asked.append(dict(params))
        if self.failures:
            self.failures -= 1
            raise RuntimeError("GET trades failed 4 times, the last with HTTP 503")
        start = int(params.get("cursor") or 0)
        more = start + self.page < len(self.rows)
        return {"data": self.rows[start:start + self.page],
                "pagination": {"has_more": more, "next_cursor": str(start + self.page) if more else None}}

    def first_pages(self):
        return sum(1 for query in self.asked if "cursor" not in query)


class Pages:
    """A tape given page by page, for tapes that do not behave: the cursor is the number of the next page."""

    def __init__(self, pages):
        self.pages = pages

    def __call__(self, params):
        number = int(params.get("cursor") or 0)
        more = number + 1 < len(self.pages)
        return {"data": self.pages[number],
                "pagination": {"has_more": more, "next_cursor": str(number + 1) if more else None}}


class Mended:
    """A tape that answers the first `bad_walks` walks from one stand-in and every later walk from another."""

    def __init__(self, bad, good, bad_walks=2):
        self.bad, self.good, self.bad_walks, self.walks = bad, good, bad_walks, 0

    def __call__(self, params):
        if "cursor" not in params:
            self.walks += 1
        return (self.bad if self.walks <= self.bad_walks else self.good)(params)


class TwoTapes:
    """The taker-only tape and the full tape behind one fetcher, told apart by takerOnly as the real API does."""

    def __init__(self, trades, fills):
        self.tapes = {"true": FakeTape(trades, page=1000), "false": FakeTape(fills, page=1000)}

    def __call__(self, params):
        return self.tapes[params["takerOnly"]](params)


def market(market_id, closed=False, book=True, prices=("0.4", "0.6")):
    return {"id": str(market_id), "conditionId": f"0xc{market_id}", "question": f"Market {market_id}?",
            "clobTokenIds": json.dumps([f"{market_id}01", f"{market_id}02"]), "enableOrderBook": book,
            "closed": closed, "outcomes": '["Yes", "No"]', "outcomePrices": json.dumps(list(prices)), "bestBid": 0.4}


def event(event_id, markets, closed_time=None):
    return {"id": str(event_id), "slug": f"event-{event_id}", "title": f"Event {event_id}",
            "closed": closed_time is not None, "closedTime": closed_time, "volume": 10.5, "markets": markets}


class FakeGamma:
    """Gamma's event list: open events, and closed ones held most recently closed first. `served` is the most
    events it hands out in one page, however many are asked for."""

    def __init__(self, open_events=(), closed_events=(), served=None):
        self.open, self.closed, self.served = list(open_events), list(closed_events), served
        self.asked = []

    def __call__(self, params):
        self.asked.append(dict(params))
        events = self.closed if params["closed"] == "true" else self.open
        size = min(params["limit"], self.served or params["limit"])
        return events[params["offset"]:params["offset"] + size]

    def offsets(self, closed):
        return [query["offset"] for query in self.asked if query["closed"] == closed]


class FakeBooks:
    """The book service: one book per token asked for, except the tokens with no resting order."""

    def __init__(self, without=()):
        self.without, self.asked = set(without), []

    def __call__(self, token_ids):
        self.asked.append(list(token_ids))
        return [{"asset_id": token_id, "market": "0xcondition", "timestamp": "1796700000123", "hash": "h",
                 "bids": [{"price": "0.4", "size": "100"}], "asks": [{"price": "0.6", "size": "50"}]}
                for token_id in token_ids if token_id not in self.without]


class FakeResponse:
    def __init__(self, status_code, body=None, headers=None):
        self.status_code, self.body, self.headers = status_code, body, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self.body


def read_parts(root, source):
    lines = []
    for path in sorted((root / source).rglob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            lines += [json.loads(line) for line in handle]
    return lines


def iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def seconds_of(lines):
    return [line["timestamp"] for line in lines]


def save_positions_at(folder, second):
    for tape in (TRADES, FILLS):
        LocalSink(folder).put_text(tape.position_key, str(second * 1_000_000))


def quiet_service(folder, **settings):
    """The service over stand-ins that have nothing to say, for tests that drive one part of it by hand."""
    fetchers = {"fetch_events": FakeGamma(), "fetch_books": FakeBooks(), "fetch_trades": FakeTape([])}
    return Polymarket(str(folder), part_seconds=3600, tmp_dir=str(folder), handover=0, **{**fetchers, **settings})


def follow_for_a_moment(tmp_path, tape, position_s, seconds=0.3, handover=0, sink=None):
    """Run one tape reader against a stand-in tape from a saved position; return the reader and what it landed."""
    sink = sink or LocalSink(tmp_path)
    sink.put_text(TRADES.position_key, str(position_s * 1_000_000))
    made = {}

    async def run():
        stop = asyncio.Event()
        writer = PartWriter(TRADES.source, sink, 3600, tmp_dir=str(tmp_path))
        made["follower"] = TapeFollower(TRADES, writer, sink, stop, fetch=tape, interval=0.02, page_pause=0,
                                        handover=handover)
        task = asyncio.ensure_future(made["follower"].follow())
        await asyncio.sleep(seconds)
        stop.set()
        await asyncio.wait_for(task, timeout=5)
        part = writer.close_part()
        if part:
            writer.upload(part)

    asyncio.run(run())
    return made["follower"], read_parts(tmp_path, TRADES.source)


def run_service(tmp_path, seconds=0.4, **fetchers):
    """Run the whole service against stand-ins for a moment, stop it as SIGTERM would, and return it."""
    made = {}

    async def run():
        service = made["service"] = Polymarket(str(tmp_path), part_seconds=3600, markets_every=0.05, closed_every=0.05,
                                               books_every=0.05, trades_every=0.02, tmp_dir=str(tmp_path), handover=0,
                                               **fetchers)
        asyncio.get_running_loop().call_later(seconds, service.stop.set)
        await asyncio.wait_for(service.run(), timeout=10)

    asyncio.run(run())
    return made["service"]


# ---------- lines ----------
def test_a_trade_line_holds_the_kept_fields_in_the_apis_order_and_nothing_else():
    row = dict(trade(BASE), fee_rate_bps="30", profile_banner="https://example.com/banner.png")  # two the API might add
    line = json.loads(polymarket.trade_line(row, "2026-12-08T06:00:00+00:00"))
    assert list(line) == ["received_at"] + KEPT
    assert KEPT == [name for name in trade(BASE) if name not in PROFILE]  # every field but the profile, as sent
    assert line["proxy_wallet"] == "0xwallet" and line["transaction_hash"] == f"0xhash{BASE}"
    assert line["size"] == 10.0 and line["price"] == 0.5 and line["timestamp"] == BASE
    assert line["received_at"] == "2026-12-08T06:00:00+00:00"
    assert polymarket.fields_not_written(row) == ["fee_rate_bps", "profile_banner"]  # named so a person can decide
    assert polymarket.fields_not_written(trade(BASE)) == [] and polymarket.PROFILE_FIELDS == PROFILE


def test_an_event_has_a_line_of_its_own_and_a_market_line_names_its_event_without_repeating_it():
    game = event(1, [market(11), market(12)])
    assert json.loads(polymarket.event_line(game, "now")) == {
        "received_at": "now", "event": {"id": "1", "slug": "event-1", "title": "Event 1", "closed": False,
                                        "closedTime": None, "volume": 10.5}}
    assert json.loads(polymarket.market_line(game, market(12), "now")) == {
        "received_at": "now", "event_id": "1", "event_slug": "event-1", "market": market(12)}  # the whole market


def test_gamma_times_and_token_lists_are_read_in_the_forms_gamma_writes():
    utc = timezone.utc
    assert polymarket.moment("2026-12-08T04:27:23Z") == datetime(2026, 12, 8, 4, 27, 23, tzinfo=utc)
    assert polymarket.moment("2026-11-03T20:32:10.492178Z") == datetime(2026, 11, 3, 20, 32, 10, tzinfo=utc)
    assert polymarket.moment("2026-11-03 20:16:26.43264+00") == datetime(2026, 11, 3, 20, 16, 26, tzinfo=utc)
    assert polymarket.moment("2026-12-08") == datetime(2026, 12, 8, tzinfo=utc)
    assert polymarket.moment(None) is None and polymarket.moment("soon") is None
    assert polymarket.first_token(market(7)) == "701"
    assert polymarket.first_token({"clobTokenIds": ["a", "b"]}) == "a"
    assert polymarket.first_token({"clobTokenIds": "not json"}) is None and polymarket.first_token({}) is None


# ---------- asking the services ----------
def test_a_request_waits_and_asks_again_when_told_to_slow_down_or_the_service_fails():
    answers = [FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(503), FakeResponse(200, {"ok": True})]
    waits, sent = [], []

    def send(method, url, **settings):
        sent.append((method, url, settings))
        return answers.pop(0)

    assert polymarket.request_json("GET", "https://example.com/x", params={"a": 1}, send=send,
                                   sleep=waits.append) == {"ok": True}
    assert waits == [7.0, 2.0]  # the wait the service asked for, then the next step of the backoff
    assert sent[0][2]["params"] == {"a": 1} and "User-Agent" in sent[0][2]["headers"]


def test_a_request_that_keeps_failing_ends_with_an_error_and_a_refused_one_is_not_repeated():
    waits = []
    with pytest.raises(RuntimeError, match="failed 4 times, the last with HTTP 502"):
        polymarket.request_json("GET", "https://example.com/x", send=lambda *a, **k: FakeResponse(502),
                                sleep=waits.append)
    assert waits == [1.0, 2.0, 4.0]
    asked = []
    with pytest.raises(requests.HTTPError):
        polymarket.request_json("POST", "https://example.com/x", body=[1],
                                send=lambda *a, **k: (asked.append(k["json"]), FakeResponse(400))[1],
                                sleep=waits.append)
    assert asked == [[1]] and len(waits) == 3  # asked once, no wait


# ---------- reading the tape ----------
def test_a_read_walks_back_to_the_position_and_no_further():
    rows = [trade(BASE + 9)] + [trade(BASE + offset) for offset in range(9, -1, -1)]  # +9 +9, then +8 down to +0
    tape = FakeTape(rows)  # two rows to a page
    read = read_tape(BASE + 3, tape, {"takerOnly": "true"}, pause_seconds=0, settle_seconds=2)
    assert (read.newest_s, read.settled_s, read.reached_s) == (BASE + 9, BASE + 7, BASE + 4)
    assert read.rows == 4 and read.ended_at == AT_POSITION
    assert read.stamped_out_of_order == 0 and read.out_of_order_steps == 0  # a tape in order is left as it is
    assert read.pages_asked == 5  # +9 +9, +8 +7, +6 +5, +4 +3, then +2 +1: both rows at or before the position
    assert [query.get("cursor") for query in tape.asked] == [None, "2", "4", "6", "8"]
    assert all(query["limit"] == polymarket.PAGE_SIZE and query["takerOnly"] == "true" for query in tape.asked)


def test_a_read_says_whether_it_ended_at_the_position_the_page_limit_or_the_end_of_the_tape():
    rows = [trade(BASE + offset) for offset in range(4, -1, -1)]  # five rows, all after the position
    to_the_end = read_tape(BASE - 100, FakeTape(rows), {}, pause_seconds=0, settle_seconds=0)
    assert to_the_end.pages_asked == 3 and to_the_end.rows == 5 and to_the_end.ended_at == AT_TAPE_END
    limited = read_tape(BASE - 100, FakeTape(rows), {}, max_pages=2, pause_seconds=0, settle_seconds=0)
    assert limited.pages_asked == 2 and limited.rows == 4 and limited.ended_at == AT_PAGE_CAP
    emptied = Pages([[trade(BASE + 9), trade(BASE + 8)], []])  # more is promised, and an empty page comes
    assert read_tape(BASE, emptied, {}, pause_seconds=0, settle_seconds=0).ended_at == AT_TAPE_END
    assert read_tape(BASE, FakeTape([]), {}, pause_seconds=0).ended_at == AT_POSITION  # nothing to miss on no tape


def test_rows_inside_the_settle_margin_wait_for_a_later_read():
    tape = FakeTape([trade(BASE + 20), trade(BASE + 20), trade(BASE + 10), trade(BASE)], page=1000)
    first = read_tape(BASE - 1, tape, {}, pause_seconds=0, settle_seconds=15)
    assert first.settled_s == BASE + 5 and first.rows == 1  # only the row at +0 is 15 s behind the newest
    tape.add_newest(trade(BASE + 40), trade(BASE + 40))
    second = read_tape(first.settled_s, tape, {}, pause_seconds=0, settle_seconds=15)
    assert second.settled_s == BASE + 25 and second.rows == 3  # +10 and the two at +20 have settled; +40 waits


def test_a_read_stops_between_pages_when_the_service_is_stopping():
    tape = FakeTape([trade(BASE + offset) for offset in range(9, -1, -1)])
    with pytest.raises(polymarket.TapeStopped):
        read_tape(BASE - 100, tape, {}, stopped=lambda: True, pause_seconds=0)
    assert len(tape.asked) == 1


def test_a_lone_row_stamped_out_of_order_takes_a_neighbours_second_and_a_run_of_them_is_left():
    smooth = polymarket.smoothed_seconds
    assert smooth([9, 9, 8, 7], 9) == [9, 9, 8, 7]  # a page in order is left as it is
    assert smooth([9, 50, 9, 8], 9) == [9, 9, 9, 8]  # stamped ahead: the newer neighbour's second
    assert smooth([9, 9, 1, 8, 8], 9) == [9, 9, 8, 8, 8]  # stamped behind: the older neighbour's
    assert smooth([50, 9, 8], 9) == [9, 9, 8]  # a page's first row has the last second of the page before
    assert smooth([50, 9, 9, 8], None) == [9, 9, 9, 8]  # the tape's first row: its own second and the two after it
    assert smooth([9, 9, 50], 9) == [9, 9, 9] and smooth([9, 8, 1], 9) == [9, 8, 1]  # a last row: never later
    assert smooth([50], 9) == [9] and smooth([50], None) == [50]
    assert smooth([9, 9, 50, 50, 9, 9], 9) == [9, 9, 50, 50, 9, 9]  # two in a row are not a lone row
    run_ahead = FakeTape([trade(BASE + 9), trade(BASE + 9), trade(BASE + 50), trade(BASE + 50), trade(BASE + 9),
                          *past(BASE)], page=1000)
    read = read_tape(BASE, run_ahead, {}, pause_seconds=0, settle_seconds=0)
    assert read.newest_s == BASE + 9  # the head is where the first row is, not the latest second on the page
    assert (read.rows, read.stamped_out_of_order, read.out_of_order_steps) == (3, 0, 1)  # the run waits, and is counted


def test_a_row_stamped_before_the_position_neither_ends_the_walk_nor_is_left_out_inside_a_page():
    tape = Pages([[trade(BASE + 9), trade(BASE + 9), trade(BASE + 1, "0xbehind"), trade(BASE + 8), trade(BASE + 8)],
                  [trade(BASE + 7), trade(BASE + 7), trade(BASE + 2, "0xtail")],  # a lone old stamp ends this page
                  [trade(BASE + 5), trade(BASE + 5)], [trade(BASE + 3), trade(BASE + 2)]])
    read = read_tape(BASE + 3, tape, {}, pause_seconds=0, settle_seconds=0)
    assert read.pages_asked == 4 and read.ended_at == AT_POSITION  # the walk went on past the row at the tail
    assert read.rows == 9 and read.reached_s == BASE + 5  # the five of page one, +7 +7, +5 +5
    assert read.stamped_out_of_order == 1 and read.unreadable_times == 0  # the row stamped +1, written under +8


def test_a_read_is_given_up_when_a_page_begins_later_than_the_page_before_it_ended():
    first_page = [trade(BASE + 9), trade(BASE + 9), trade(BASE + 8), trade(BASE + 8)]
    jumped = Pages([first_page, [trade(BASE + 10), trade(BASE + 10), trade(BASE + 7)]])
    with pytest.raises(polymarket.TapeOutOfOrder, match="later than"):
        read_tape(BASE, jumped, {}, pause_seconds=0, settle_seconds=0)
    level = Pages([first_page, [trade(BASE + 8, "0xother"), *past(BASE)]])
    assert read_tape(BASE, level, {}, pause_seconds=0, settle_seconds=0).rows == 5  # the same second is in order
    one_row_ahead = Pages([first_page, [trade(BASE + 10, "0xahead"), trade(BASE + 7), *past(BASE)]])
    read = read_tape(BASE, one_row_ahead, {}, pause_seconds=0, settle_seconds=0)
    assert read.rows == 6 and read.stamped_out_of_order == 1  # one row's stamp is not the page beginning later


def test_a_read_is_given_up_when_the_api_answers_with_the_cursor_it_was_asked_with():
    def stuck(params):
        rows = [trade(BASE + 8), trade(BASE + 7)] if "cursor" in params else [trade(BASE + 9), trade(BASE + 8)]
        return {"data": rows, "pagination": {"has_more": True, "next_cursor": "the same again"}}

    with pytest.raises(polymarket.TapeOutOfOrder, match="the cursor it was asked with"):
        read_tape(BASE, stuck, {}, pause_seconds=0, settle_seconds=0)


def test_nothing_is_written_from_a_read_that_was_given_up_and_the_next_read_starts_again(tmp_path, caplog):
    first_page = [*head(BASE + 45), trade(BASE + 30), trade(BASE + 30)]
    bad = Pages([first_page, [trade(BASE + 40), trade(BASE + 40), *past(BASE)]])  # it begins later than page one ended
    good = Pages([first_page, [trade(BASE + 20), *past(BASE)]])
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, Mended(bad, good), position_s=BASE)
    assert seconds_of(landed) == [BASE + 20, BASE + 30, BASE + 30]  # once each, from the first read that held together
    assert follower.failed_reads == 2 and caplog.text.count("where the page before it ended") == 2


def test_a_row_stamped_out_of_order_lands_once_among_its_neighbours_with_its_own_timestamp(tmp_path, caplog):
    ahead = trade(int(time.time()) + polymarket.CLOCK_SLACK_SECONDS // 2, "0xahead")  # inside the slack: believed
    behind = trade(BASE - 50, "0xbehind")  # stamped before the position
    tape = FakeTape([*head(BASE + 45), trade(BASE + 30), trade(BASE + 30), ahead, trade(BASE + 30), trade(BASE + 10),
                     trade(BASE + 10), behind, trade(BASE + 10), trade(BASE + 10), *past(BASE)], page=1000)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert tape.first_pages() >= 3  # read again and again
    assert [line["proxy_wallet"] for line in landed] == [  # each once, where it stands on the tape
        "0xwallet", "0xwallet", "0xbehind", "0xwallet", "0xwallet", "0xwallet", "0xahead", "0xwallet", "0xwallet"]
    assert landed[2]["timestamp"] == BASE - 50 and landed[6]["timestamp"] == ahead["timestamp"]  # as they came
    assert follower.stamped_out_of_order == 2 and follower.position == BASE + 45
    assert caplog.text.count("2 rows were stamped out of the tape's order and are written under a neighbour's") == 1
    assert "still listed after an older row" not in caplog.text


def test_a_run_of_rows_stamped_out_of_order_is_said_to_be_one_the_reader_can_miss(tmp_path, caplog):
    tape = FakeTape([*head(BASE + 45), trade(BASE + 30), trade(BASE + 30), trade(BASE + 12), trade(BASE + 12),
                     trade(BASE + 30), trade(BASE + 30), trade(BASE + 10), *past(BASE)], page=1000)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert sorted(seconds_of(landed)) == [BASE + 10, BASE + 12, BASE + 12] + [BASE + 30] * 4 and follower.reads >= 3
    assert follower.stamped_out_of_order == 0  # each keeps its own second: nothing here is a lone row
    assert caplog.text.count("1 rows are still listed after an older row") == 1  # said by the read that wrote
    assert "which this reader can miss" in caplog.text


def test_a_trade_with_no_readable_time_is_kept_under_its_neighbours_second_and_counted(tmp_path, caplog):
    unreadable = dict(trade(BASE + 30, wallet="0xnotime"), timestamp="soon")
    tape = FakeTape([*head(BASE + 45), trade(BASE + 30), unreadable, trade(BASE + 10), *past(BASE)], page=1000)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert tape.first_pages() >= 3  # read again and again
    assert [(line["timestamp"], line["proxy_wallet"]) for line in landed] == [
        (BASE + 10, "0xwallet"), ("soon", "0xnotime"), (BASE + 30, "0xwallet")]  # written once, in its place
    assert follower.unreadable_times == 1 and caplog.text.count("1 rows had no readable time") == 1
    assert follower.stamped_out_of_order == 0 and "not as far as the position" not in caplog.text
    latest = BASE + 10
    assert polymarket.trade_second({"timestamp": 1_700_000_000_500}, latest) == BASE  # milliseconds are read as such
    assert polymarket.trade_second({"timestamp": True}, latest) is None and polymarket.trade_second({}, latest) is None
    assert polymarket.seconds_in_tape_order([None, BASE, None], None) == [BASE] * 3
    assert polymarket.seconds_in_tape_order([None, BASE], BASE + 9) == [BASE + 9, BASE]
    with pytest.raises(ValueError):
        polymarket.seconds_in_tape_order([None], None)  # nothing on the page says when


def test_a_row_dated_after_the_clock_is_written_under_its_neighbours_second_and_counted():
    now, slack = BASE + 500, polymarket.CLOCK_SLACK_SECONDS
    assert polymarket.trade_second({"timestamp": now + slack}, now + slack) == now + slack  # as late as is believed
    assert polymarket.trade_second({"timestamp": now + slack + 1}, now + slack) is None
    tape = FakeTape([trade(BASE + 1_000_000, "0xahead"), trade(BASE + 400), trade(BASE + 300), *past(BASE)], 1000)
    read = read_tape(BASE, tape, {}, pause_seconds=0, settle_seconds=0, clock=lambda: now)
    assert read.newest_s == read.settled_s == BASE + 400  # not the day the first row claims
    assert read.rows == 3 and read.unreadable_times == 1  # that row is kept, under +400, and counted
    assert read.stamped_out_of_order == 0 and read.ended_at == AT_POSITION  # counted once, as unreadable


def test_a_tape_whose_head_is_ahead_of_the_clock_does_not_carry_the_settle_line_past_the_clock():
    now, settle = BASE + 1000, 60
    ahead = [trade(now + 90), trade(now + 90)]  # the tape's head, inside the slack: believed, under its own second
    older = [trade(now - 10), trade(now - 60), trade(now - 80), *past(BASE)]
    first = read_tape(BASE, FakeTape(ahead + older, page=1000), {}, pause_seconds=0, settle_seconds=settle,
                      clock=lambda: now)
    assert first.newest_s == now + 90 and first.settled_s == now - settle  # not now + 30, a second still to come
    assert first.rows == 2 and first.stamped_out_of_order == 0  # -60 and -80; -10 and the head wait
    next_minute = [trade(now + 95), trade(now + 95)] + ahead + [trade(now + 30), trade(now + 5)]  # +5, +30: new trades
    later = read_tape(first.settled_s, FakeTape(next_minute + older, page=1000), {}, pause_seconds=0,
                      settle_seconds=settle, clock=lambda: now + 100)
    assert later.settled_s == now + 35 and later.rows == 3  # -10, +5 and +30: none was behind the line already


def test_one_row_stamped_ahead_on_a_stale_page_does_not_say_where_the_tapes_head_is():
    now, settle = BASE + 1000, 60
    cached = now - 100  # the page was cached 100 s ago and holds nothing newer,
    early = trade(cached + 90, "0xearly")  # but for one row stamped 90 s ahead
    stale = [trade(cached), trade(cached), trade(cached - 70), *past(BASE)]
    first = read_tape(BASE, FakeTape([early] + stale, page=1000), {}, pause_seconds=0, settle_seconds=settle,
                      clock=lambda: now)
    assert first.newest_s == cached and first.settled_s == cached - settle  # the head is where its neighbours are
    assert first.rows == 1  # the row at cached - 70
    since = [trade(now + 60), trade(now + 60), trade(now + 30), trade(cached + 60), trade(cached + 20),
             trade(cached + 20)]  # traded after the page was cached; +20 is behind the line the early row would draw
    later = read_tape(first.settled_s, FakeTape(since + [early] + stale, page=1000), {}, pause_seconds=0,
                      settle_seconds=settle, clock=lambda: now + 100)
    assert later.settled_s == now and later.rows == 6  # +60, the two at +20, the early row and the two at `cached`
    assert later.stamped_out_of_order == 1  # the early row, written under the second of the row before it


def test_a_row_dated_after_the_clock_cannot_move_a_position_into_the_future(tmp_path):
    ahead = trade(int(time.time()) + 10_000, "0xahead")
    tape = FakeTape([ahead, *head(BASE + 45), trade(BASE + 10), *past(BASE)], page=1000)
    follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert follower.position == BASE + 45 and seconds_of(landed) == [BASE + 10]


def test_each_trade_lands_once_and_oldest_first_however_often_the_tape_is_read(tmp_path):
    twin = trade(BASE + 20, tx="0xsametrade")  # two fills of one trade, equal in every field: both are real
    tape = FakeTape([*head(BASE + 85), trade(BASE + 86), trade(BASE + 50), trade(BASE + 40), twin, dict(twin),
                     trade(BASE + 10), *past(BASE)])
    follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert tape.first_pages() >= 3  # the same tape was read again and again
    assert seconds_of(landed) == [BASE + 10, BASE + 20, BASE + 20, BASE + 40, BASE + 50]
    assert sum(1 for line in landed if line["transaction_hash"] == "0xsametrade") == 2
    assert follower.position == BASE + 85  # +86 and the newest rows wait; -5 was before the position
    assert follower.last_read_at is not None and not PROFILE & set(landed[0])


def test_a_field_the_api_adds_is_not_written_and_is_named_once_in_a_warning(tmp_path, caplog):
    added = dict(trade(BASE + 10), fee_rate_bps="30")
    tape = FakeTape([*head(BASE + 45), added, dict(added), *past(BASE)], page=1000)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert tape.first_pages() >= 3
    assert len(landed) == 2 and all(list(line) == ["received_at"] + KEPT for line in landed)
    assert follower.fields_not_written == {"fee_rate_bps": 2}  # counted: the rows that carried it
    assert caplog.text.count("fields that are not written: fee_rate_bps") == 1  # named once, not at every read


def test_a_failed_read_is_repeated_from_the_same_second(tmp_path, caplog):
    tape = FakeTape([*head(BASE + 45), trade(BASE + 10), *past(BASE)], page=1000, failures=2)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert seconds_of(landed) == [BASE + 10]
    assert follower.failed_reads == 2 and f"after second {BASE} failed, will retry" in caplog.text


def test_a_tape_that_ends_before_the_position_is_believed_only_on_the_third_read_in_a_row(tmp_path, caplog):
    tape = FakeTape([*head(BASE + 45), trade(BASE + 10), trade(BASE + 10)], page=1000)  # it ends far short of the place
    refused = polymarket.ENDS_REFUSED_IN_A_ROW
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE - 5000)
    assert seconds_of(landed) == [BASE + 10, BASE + 10]  # written once, by the read after those refused
    assert follower.failed_reads == refused and caplog.text.count("nothing is written from this read") == refused
    assert caplog.text.count("not as far as the position") == 1 and "ended at the end of the tape" in caplog.text
    assert "not captured by this reader" in caplog.text  # the gap is said out loud, not hidden


def test_a_tape_cut_short_for_a_read_or_two_leaves_no_gap(tmp_path, caplog):
    whole = [*head(BASE + 45), trade(BASE + 30), trade(BASE + 10), *past(BASE)]
    cut_short = FakeTape(whole[:3], page=1000)  # the API answers with less than the tape holds, and says that is all
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        mended = Mended(cut_short, FakeTape(whole, page=1000), bad_walks=polymarket.ENDS_REFUSED_IN_A_ROW)
        follower, landed = follow_for_a_moment(tmp_path, mended, BASE)
    assert seconds_of(landed) == [BASE + 10, BASE + 30]  # nothing was written until the tape reached the position
    assert follower.failed_reads == polymarket.ENDS_REFUSED_IN_A_ROW and "not as far as the position" not in caplog.text


def test_a_read_ended_by_the_page_limit_is_written_at_once_and_the_gap_is_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(polymarket, "MAX_CATCH_UP_PAGES", 2)
    tape = FakeTape([*head(BASE + 45), trade(BASE + 40), trade(BASE + 30), trade(BASE + 20), trade(BASE + 10),
                     *past(BASE)])  # two rows to a page: the limit ends the first walk after +30
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE)
    assert seconds_of(landed) == [BASE + 30, BASE + 40] and follower.failed_reads == 0
    assert caplog.text.count("not as far as the position") == 1 and "ended at the page limit" in caplog.text


def test_a_new_instance_waits_and_takes_the_position_the_old_one_saves_as_it_stops(tmp_path):
    tape = FakeTape([*head(BASE + 85), trade(BASE + 50), trade(BASE + 30), trade(BASE + 10), *past(BASE)],
                    page=1000)
    old_instance_stops = threading.Timer(0.1, LocalSink(tmp_path).put_text,
                                         [TRADES.position_key, str((BASE + 30) * 1_000_000)])
    old_instance_stops.start()  # while the new one waits, the old one lands +10 and +30 and saves its place
    follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE, seconds=0.6, handover=0.3)
    assert seconds_of(landed) == [BASE + 50]  # +10 and +30 are the old instance's: not repeated


def test_a_saved_position_that_cannot_be_read_at_the_start_is_asked_for_again(tmp_path, caplog):
    class BucketThatFailsAtFirst(LocalSink):
        failures = 2

        def get_text(self, key):
            if self.failures:
                self.failures -= 1
                raise OSError("the bucket did not answer")
            return super().get_text(key)

    tape = FakeTape([*head(BASE + 45), trade(BASE + 30), trade(BASE + 10), *past(BASE + 10)], page=1000)
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        follower, landed = follow_for_a_moment(tmp_path, tape, position_s=BASE + 20,
                                               sink=BucketThatFailsAtFirst(tmp_path))
    assert seconds_of(landed) == [BASE + 30]  # read on from the saved place: +10 is not written again
    assert follower.failed_reads == 2 and caplog.text.count("reading the saved position failed, will retry") == 2


def test_reading_starts_at_the_saved_position_unless_there_is_none_or_it_cannot_be_believed(caplog):
    now, slack = BASE + 0.7, polymarket.CLOCK_SLACK_SECONDS
    fresh = BASE - polymarket.FIRST_READ_SECONDS
    assert polymarket.starting_second(None, now) == fresh and polymarket.starting_second("  ", now) == fresh
    assert polymarket.starting_second(str((BASE - 42) * 1_000_000), now) == BASE - 42
    assert polymarket.starting_second(str((BASE + slack - 5) * 1_000_000), now) == BASE + slack - 5  # within the slack
    assert caplog.text.count("reading starts") == 0
    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        assert polymarket.starting_second("not a number", now, "polymarket_trades") == fresh
        assert polymarket.starting_second(str((BASE + slack + 5) * 1_000_000), now, "polymarket_fills") == fresh
    assert "polymarket_trades: the saved position 'not a number' cannot be read" in caplog.text
    assert "polymarket_fills: the saved position" in caplog.text and "has not come" in caplog.text


# ---------- the service ----------
def test_the_service_lands_every_stream_and_a_stop_uploads_the_open_parts(tmp_path):
    gamma = FakeGamma([event(1, [market(11), market(12)]), event(3, [])],
                      [event(2, [market(21, closed=True)], iso(datetime.now(timezone.utc)))])
    tapes = TwoTapes([*head(BASE + 45), trade(BASE + 10), *past(BASE)],
                     [*head(BASE + 45), trade(BASE + 10), trade(BASE + 10, "0xmaker"), *past(BASE)])
    save_positions_at(tmp_path, BASE)
    service = run_service(tmp_path, fetch_events=gamma, fetch_books=FakeBooks(), fetch_trades=tapes)
    # part_seconds is an hour, so nothing was due: every line below was uploaded by the stop
    events, markets = read_parts(tmp_path, "polymarket_events"), read_parts(tmp_path, "polymarket_markets")
    passes = Counter(line["event"]["id"] for line in events)
    assert set(passes) == {"1", "2", "3"} and all("markets" not in line["event"] for line in events)
    assert passes["1"] >= 2 and passes["1"] == passes["3"]  # an open event: a line every pass, markets or none
    assert passes["2"] == 1  # the closed event: once, however many sweeps
    assert {line["market"]["id"] for line in markets} == {"11", "12", "21"}  # event 3 has no market: no market line
    assert all(set(line) == {"received_at", "event_id", "event_slug", "market"} for line in markets)
    assert Counter(line["market"]["id"] for line in markets)["21"] == 1
    read_together = {(line["event"]["id"], line["received_at"]) for line in events}
    assert all((line["event_id"], line["received_at"]) in read_together for line in markets)  # the documented join
    assert {line["book"]["asset_id"] for line in read_parts(tmp_path, "polymarket_books")} == {"1101", "1201"}
    assert [line["proxy_wallet"] for line in read_parts(tmp_path, "polymarket_trades")] == ["0xwallet"]
    assert sorted(line["proxy_wallet"] for line in read_parts(tmp_path, "polymarket_fills")) == ["0xmaker", "0xwallet"]
    assert (tmp_path / TRADES.position_key).read_text() == str((BASE + 10) * 1_000_000)  # the newest second landed
    assert (tmp_path / FILLS.position_key).read_text() == str((BASE + 10) * 1_000_000)
    status = service.status()
    assert status["parts_waiting_to_upload"] == 0 and status["sources"]["polymarket_fills"]["events_landed"] == 2
    assert status["tapes"]["polymarket_trades"]["written_through"] == BASE + 45
    assert status["tapes"]["polymarket_trades"]["last_read_at"] is not None  # a stalled tape would show an old time
    behind = status["tapes"]["polymarket_trades"]["seconds_behind"]  # and a growing number: now less written_through
    assert abs(time.time() - (BASE + 45) - behind) < 60 and status["tapes"]["polymarket_fills"]["seconds_behind"] > 0
    assert status["tapes"]["polymarket_fills"]["rows_under_a_neighbours_second"] == 0
    manifests = [json.loads(path.read_text()) for path in (tmp_path / "_manifests").rglob("*.json")]
    assert {manifest["source"] for manifest in manifests} == STREAMS == set(service.writers) and len(manifests) == 5
    assert all(manifest["events"] > 0 for manifest in manifests)
    polled = [manifest for manifest in manifests if manifest["source"] not in (TRADES.source, FILLS.source)]
    now_us = time.time() * 1_000_000  # a polled part is placed by when it was read, a tape's by when it traded
    assert all(now_us - 60e6 < m["first_event_us"] <= m["last_event_us"] <= now_us for m in polled)


def test_a_restart_reads_on_from_the_second_after_the_saved_position_with_no_repeat_and_no_gap(tmp_path):
    save_positions_at(tmp_path, BASE)
    old_head = BASE + 45 + SETTLE  # the second of the two newest rows before the restart
    first = [*head(BASE + 45), trade(BASE + 30, "0xb"), trade(BASE + 30, "0xa"), trade(BASE + 10), *past(BASE)]
    run_service(tmp_path, fetch_events=FakeGamma(), fetch_books=FakeBooks(), fetch_trades=TwoTapes(first, first))
    assert (tmp_path / TRADES.position_key).read_text() == str((BASE + 30) * 1_000_000)
    time.sleep(1.1)  # a part is named by the second it was opened in, and no restart is that quick
    later = old_head + 30
    second = [*head(later + 30), trade(later)] + first  # the same tape, later
    run_service(tmp_path, fetch_events=FakeGamma(), fetch_books=FakeBooks(), fetch_trades=TwoTapes(second, second))
    for source in ("polymarket_trades", "polymarket_fills"):
        landed = sorted((line["timestamp"], line["proxy_wallet"]) for line in read_parts(tmp_path, source))
        assert landed == [(BASE + 10, "0xwallet"), (BASE + 30, "0xa"), (BASE + 30, "0xb"), (old_head, "0xwallet"),
                          (old_head, "0xwallet"), (later, "0xwallet")]  # +30 is not written again
    assert (tmp_path / TRADES.position_key).read_text() == str(later * 1_000_000)


def test_a_streams_parts_land_in_the_order_written_and_one_that_fails_holds_back_the_rest(tmp_path):
    async def run():
        service = quiet_service(tmp_path)
        writer = service.writers[TRADES.source]
        upload, tried = writer.upload, []

        def refuse_the_first_part_twice(part):
            number = part["key"][-13:-9]  # ...-0000.jsonl.gz
            if number == "0000" and tried.count("0000 refused") < 2:
                tried.append("0000 refused")
                raise OSError("the bucket did not answer")
            tried.append(number)
            return upload(part)

        writer.upload = refuse_the_first_part_twice
        saved, waiting = [], []
        for second in (BASE + 10, BASE + 20):  # two parts; the first is refused both times
            writer.write(polymarket.trade_line(trade(second), "now"), second * 1_000_000)
            await service.flush(everything=True)
            saved.append((tmp_path / TRADES.position_key).exists())
            waiting.append(service.status()["parts_waiting_to_upload"])
        await service.flush()  # now the first part lands, and the second behind it
        return saved, waiting, tried, service.status()["parts_waiting_to_upload"]

    saved, waiting, tried, left = asyncio.run(run())
    assert saved == [False, False] and waiting == [1, 2]  # no place saved while a part before it had not landed
    assert tried == ["0000 refused", "0000 refused", "0000", "0001"] and left == 0
    assert (tmp_path / TRADES.position_key).read_text() == str((BASE + 20) * 1_000_000)
    assert seconds_of(read_parts(tmp_path, "polymarket_trades")) == [BASE + 10, BASE + 20]


def test_a_saved_position_is_never_moved_back_unless_it_is_a_time_that_has_not_come(tmp_path, caplog):
    now = time.time()
    assert not polymarket.stored_position_stands(None, 5, now) and not polymarket.stored_position_stands("x", 5, now)
    assert polymarket.stored_position_stands("7", 5, now) and polymarket.stored_position_stands("5", 5, now)
    assert not polymarket.stored_position_stands("4", 5, now)
    assert not polymarket.stored_position_stands(str(int(now + 10_000) * 1_000_000), 5, now)
    place = tmp_path / TRADES.position_key
    stored_before_each_part = [(BASE + 500) * 1_000_000,  # another instance is ahead: its place is left as it is
                               int(now + 10_000) * 1_000_000,  # a time that has not come: overwritten
                               None]  # this instance's own last place: moved forward

    async def run():
        service = quiet_service(tmp_path)
        writer, places = service.writers[TRADES.source], []
        for number, stored in enumerate(stored_before_each_part):
            if stored is not None:
                LocalSink(tmp_path).put_text(TRADES.position_key, str(stored))
            second = BASE + 20 + 10 * number
            writer.write(polymarket.trade_line(trade(second), "now"), second * 1_000_000)
            await service.flush(everything=True)
            places.append(int(place.read_text()))
        return places

    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        places = asyncio.run(run())
    assert places == [(BASE + 500) * 1_000_000, (BASE + 30) * 1_000_000, (BASE + 40) * 1_000_000]
    assert caplog.text.count("a time that has not come: overwritten") == 1


def test_a_stream_with_too_many_parts_waiting_is_not_read_until_parts_land(tmp_path, caplog):
    gamma, books = FakeGamma([event(1, [market(11)])]), FakeBooks()
    tape = FakeTape([*head(BASE + 45), trade(BASE + 10), *past(BASE)], page=1000)
    save_positions_at(tmp_path, BASE)
    limit = polymarket.MAX_PARTS_WAITING

    async def run():
        service = Polymarket(str(tmp_path), part_seconds=3600, markets_every=0.02, closed_every=0.02, books_every=0.02,
                             trades_every=0.02, tmp_dir=str(tmp_path), handover=0, fetch_events=gamma,
                             fetch_books=books, fetch_trades=tape)
        service.book_tokens = {"0xc11": "1101"}  # a book to ask for, as if an open pass had listed it
        service.tokens_listed.set()
        for waiting in service.pending.values():  # the bucket has not taken a part of any stream for a long time
            waiting.extend({"key": f"a part that has not landed, {number}"} for number in range(limit))
        readers = [asyncio.ensure_future(job) for job in service.jobs()]
        await asyncio.sleep(0.2)
        while_held = len(gamma.asked), len(books.asked), len(tape.asked), service.followers[TRADES.source].position
        lines_while_held = sum(writer.events for writer in service.writers.values())
        del service.pending[polymarket.BOOKS_SOURCE][0]  # one part of one stream lands: that stream is read again
        await asyncio.sleep(0.2)
        books_only = len(gamma.asked), len(books.asked) > 0, len(tape.asked)
        for waiting in service.pending.values():
            waiting.clear()  # the bucket is back, and every part has landed
        await asyncio.sleep(0.3)
        service.stop.set()
        await asyncio.wait(readers, timeout=5)
        lines = {name: writer.events for name, writer in service.writers.items()}
        for writer in service.writers.values():
            writer.close_part()
        return while_held, lines_while_held, books_only, lines, service.followers[TRADES.source].position

    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        while_held, lines_while_held, books_only, lines, position = asyncio.run(run())
    assert while_held == (0, 0, 0, BASE) and lines_while_held == 0  # nothing asked for or written, the place kept
    assert books_only == (0, True, 0)
    assert gamma.asked and position == BASE + 45  # reading went on when the parts had landed
    assert lines[TRADES.source] == 1 and lines[polymarket.MARKETS_SOURCE] >= 1
    for source in STREAMS:  # said once a minute for each stream, not at every look
        assert caplog.text.count(f"{source}: {limit} parts are waiting to upload; nothing more is read") == 1


def test_parts_of_different_streams_upload_at_the_same_time(tmp_path):
    async def run():
        service = quiet_service(tmp_path)
        together = threading.Barrier(len(service.writers), timeout=5)  # lets no upload through until all are at it
        for writer in service.writers.values():
            writer.write('{"a":1}')
            writer.upload = lambda part, upload=writer.upload: (together.wait(), upload(part))[1]
        await service.flush(everything=True)
        return service.status()

    status = asyncio.run(run())
    assert status["parts_waiting_to_upload"] == 0 and len(status["sources"]) == 5
    assert all(source["parts_landed"] == 1 for source in status["sources"].values())


def test_a_stop_during_an_upload_neither_cuts_it_off_nor_uploads_a_part_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(polymarket, "SHUTDOWN_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(polymarket, "FLUSH_EVERY_SECONDS", 0.05)
    uploads = []

    async def run():
        service = Polymarket(str(tmp_path), part_seconds=0.01, tmp_dir=str(tmp_path), handover=0,
                             fetch_events=FakeGamma([event(1, [market(11), market(12)])]), fetch_books=FakeBooks(),
                             fetch_trades=FakeTape([]))
        for writer in service.writers.values():
            def slow_upload(part, upload=writer.upload):
                uploads.append(part["key"])
                time.sleep(0.4)  # the stop arrives while this upload is in the air
                return upload(part)

            writer.upload = slow_upload
        asyncio.get_running_loop().call_later(0.2, service.stop.set)
        await asyncio.wait_for(service.run(), timeout=10)
        return service.status()

    status = asyncio.run(run())
    assert len(uploads) >= 3 and len(uploads) == len(set(uploads))  # the flusher's uploads were not started again
    assert status["parts_waiting_to_upload"] == 0  # and were not cut off: each part left the line by landing
    assert status["sources"]["polymarket_markets"]["events_landed"] == 2
    assert len(read_parts(tmp_path, "polymarket_markets")) == 2
    assert {line["book"]["asset_id"] for line in read_parts(tmp_path, "polymarket_books")} == {"1101", "1201"}


def test_an_open_pass_ends_only_on_an_empty_page_and_moves_on_by_the_events_it_received(tmp_path):
    per_page = polymarket.EVENTS_PER_PAGE
    some = max(1, per_page // 2)  # fewer than a page
    total = 2 * per_page + some
    listed = [event(number, [market(number * 10), market(number * 10 + 1, book=False)])
              for number in range(1, total + 1)]

    async def one_pass(gamma, folder):
        folder.mkdir()
        service = quiet_service(folder, fetch_events=gamma)
        await service.read_open_markets()
        await service.flush(everything=True)
        return service

    full = FakeGamma(listed)
    service = asyncio.run(one_pass(full, tmp_path / "full"))
    # two full pages and a short one, then the empty page that ends the pass
    assert full.offsets("false") == [0, per_page, 2 * per_page, total]
    assert all(query["tag_slug"] == "nfl" and query["limit"] == per_page for query in full.asked)
    assert len(read_parts(tmp_path / "full", "polymarket_events")) == total
    assert len(read_parts(tmp_path / "full", "polymarket_markets")) == 2 * total
    found = service.passes["open_markets"]
    assert (found["events"], found["markets"], found["pages"]) == (total, 2 * total, 4)
    assert len(service.book_tokens) == total  # only the markets with an order book

    short = FakeGamma(listed, served=some)  # fewer events a page than are asked for, every time
    service = asyncio.run(one_pass(short, tmp_path / "short"))
    assert short.offsets("false") == list(range(0, total, some)) + [total]  # no short page ended it, none was skipped
    assert service.passes["open_markets"]["events"] == total and len(service.book_tokens) == total


def test_a_list_that_grows_between_two_pages_does_not_fail_the_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(polymarket, "EVENTS_PER_PAGE", 2)
    listed = [event(number, [market(number)]) for number in range(1, 5)]

    def grows_before_the_third_page(params):
        if params["offset"] == 4:
            listed.insert(0, event(9, [market(9)]))  # a new event at the top moves every other one down by one
        return listed[params["offset"]:params["offset"] + params["limit"]]

    async def run():
        service = quiet_service(tmp_path, fetch_events=grows_before_the_third_page)
        await service.read_open_markets()
        await service.flush(everything=True)
        return service.passes["open_markets"]

    found = asyncio.run(run())  # pages: 1 2, then 3 4, then 4 alone (short, and seen before), then the empty page
    assert (found["events"], found["events_listed_twice"], found["pages"]) == (4, 1, 4)
    assert [line["event"]["id"] for line in read_parts(tmp_path, "polymarket_events")] == ["1", "2", "3", "4"]


def test_a_pass_fails_when_the_list_ignores_the_offset_or_does_not_end(tmp_path, monkeypatch):
    the_same_page = [event(number, [market(number)]) for number in range(1, polymarket.EVENTS_PER_PAGE + 1)]

    async def one_pass(fetch, folder):
        folder.mkdir()
        await quiet_service(folder, fetch_events=fetch).read_open_markets()

    with pytest.raises(RuntimeError, match="the offset is being ignored"):
        asyncio.run(one_pass(lambda params: the_same_page, tmp_path / "ignored"))
    monkeypatch.setattr(polymarket, "MAX_PAGES_PER_PASS", 3)
    with pytest.raises(RuntimeError, match="3 pages of events were read and the list has not ended"):
        asyncio.run(one_pass(lambda params: [event(params["offset"] + number, []) for number in range(params["limit"])],
                             tmp_path / "endless"))


def test_an_open_pass_listing_under_half_the_events_is_refused_twice_in_a_row_and_accepted_the_third_time(
        tmp_path, caplog):
    whole = [event(number, [market(number)]) for number in range(1, 11)]
    gamma = FakeGamma(whole)
    refused = polymarket.SHORT_PASSES_REFUSED_IN_A_ROW

    async def run():
        service = quiet_service(tmp_path, fetch_events=gamma)
        tokens, kept = [], []
        for listed in [10] + [4] * refused + [10] + [4] * (refused + 1) + [1]:  # cut short, whole, cut short for good
            gamma.open = whole[:listed]
            await service.read_open_markets()
            tokens.append(len(service.book_tokens))
            kept.append(service.passes["open_markets"]["books_keep_the_tokens_of_the_pass_before"])
        await service.flush(everything=True)
        return tokens, kept

    with caplog.at_level(logging.WARNING, logger="stream.polymarket"):
        tokens, kept = asyncio.run(run())
    # each short pass is measured against the last ACCEPTED one (10), never against a refused one (4)
    assert tokens == [10] + [10] * refused + [10] + [10] * refused + [4] + [4]
    assert kept == [False] + [True] * refused + [False] + [True] * refused + [False] + [True]
    assert caplog.text.count("under half of the 10 of the last accepted pass") == 2 * refused
    assert caplog.text.count("under half of the 4 of the last accepted pass") == 1  # 4 became the measure
    lines_written = 10 + 4 * refused + 10 + 4 * (refused + 1) + 1  # a refused pass's lines stay
    assert len(read_parts(tmp_path, "polymarket_events")) == lines_written


def test_the_closed_sweep_stops_at_the_cut_off_and_writes_an_event_or_a_market_again_only_when_it_changes(
        tmp_path, monkeypatch):
    monkeypatch.setattr(polymarket, "EVENTS_PER_PAGE", 2)
    now = datetime.now(timezone.utc)
    undated = dict(event(6, [market(61, closed=True)]), closed=True, endDate=iso(now - timedelta(days=30)))
    closed = [undated,  # no close time: it cannot end the sweep, whatever its other dates say
              event(1, [market(11, closed=True)], iso(now - timedelta(hours=1))),
              event(2, [market(21, closed=True), market(22, closed=True)], iso(now - timedelta(days=2))),
              event(3, [market(31, closed=True)], iso(now - timedelta(days=4))),  # before the 3-day window
              event(4, [market(41, closed=True)], iso(now - timedelta(days=9))),
              event(5, [market(51, closed=True)], iso(now - timedelta(days=10)))]
    gamma = FakeGamma(closed_events=closed)

    async def run():
        service = quiet_service(tmp_path, fetch_events=gamma)
        sweeps = []
        for change in (None, None, "a result is posted", "an event is edited"):
            if change == "a result is posted":  # the market changes, its event does not
                closed[2]["markets"][0] = market(21, closed=True, prices=("1", "0"))
            if change == "an event is edited":  # the event changes, its market does not
                closed[1]["volume"] = 99.0
            await service.read_closed_markets()
            sweeps.append(dict(service.passes["closed_markets"]))
        await service.flush(everything=True)
        return sweeps

    first, second, third, fourth = asyncio.run(run())
    assert gamma.offsets("true") == [0, 2] * 4  # the page holding the first event past the cut-off is the last asked
    assert all(query["order"] == "closedTime" and query["ascending"] == "false" for query in gamma.asked)
    assert (first["events"], first["events_written"], first["markets"], first["markets_written"]) == (3, 3, 4, 4)
    assert first["events_with_no_close_time"] == 1
    assert (second["events_written"], second["markets_written"]) == (0, 0)
    assert (third["events_written"], third["markets_written"]) == (0, 1)
    assert (fourth["events_written"], fourth["markets_written"]) == (1, 0)
    open_prices = '["0.4", "0.6"]'
    assert [(line["market"]["id"], line["market"]["outcomePrices"])
            for line in read_parts(tmp_path, "polymarket_markets")] == [
        ("61", open_prices), ("11", open_prices), ("21", open_prices), ("22", open_prices), ("21", '["1", "0"]')]
    assert [(line["event"]["id"], line["event"]["volume"]) for line in read_parts(tmp_path, "polymarket_events")] == [
        ("6", 10.5), ("1", 10.5), ("2", 10.5), ("1", 99.0)]


def test_books_are_asked_500_at_a_time_for_one_token_a_market_and_the_count_is_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(polymarket, "BOOKS_PAUSE_SECONDS", 0)
    markets = [market(number) for number in range(1000, 2203)]  # 1,203 open markets with a book
    markets += [market(5000, closed=True), market(5001, book=False)]  # neither is asked for
    empty = {"100001", "150001", "220201"}  # three markets with no resting order: the service returns no book
    books = FakeBooks(without=empty)

    async def run():
        service = quiet_service(tmp_path, fetch_events=FakeGamma([event(1, markets)]), fetch_books=books)
        await service.read_open_markets()
        await service.read_books()
        await service.flush(everything=True)
        return service

    with caplog.at_level(logging.INFO, logger="stream.polymarket"):
        service = asyncio.run(run())
    assert [len(batch) for batch in books.asked] == [500, 500, 203]
    asked = [token_id for batch in books.asked for token_id in batch]
    assert len(set(asked)) == 1203 and all(token_id.endswith("01") for token_id in asked)  # first tokens only
    assert "500001" not in asked and "500101" not in asked
    found = service.passes["books"]
    counts = (found["asked"], found["returned"], found["missing"], found["asked_in_failed_requests"])
    assert counts == (1203, 1200, 3, 0)
    assert "asked 1203, returned 1200, missing 3" in caplog.text
    landed = read_parts(tmp_path, "polymarket_books")
    assert len(landed) == 1200 and set(landed[0]) == {"received_at", "book"} and landed[0]["book"]["bids"]


def test_a_failed_book_request_is_counted_and_the_pass_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(polymarket, "BOOKS_PAUSE_SECONDS", 0)
    calls = []

    def books(token_ids):
        calls.append(len(token_ids))
        if len(calls) == 1:
            raise RuntimeError("POST books failed 4 times, the last with HTTP 503")
        return FakeBooks()(token_ids)

    async def run():
        listed = FakeGamma([event(1, [market(number) for number in range(1000, 1600)])])
        service = quiet_service(tmp_path, fetch_events=listed, fetch_books=books)
        await service.read_open_markets()
        await service.read_books()
        return service.passes["books"]

    found = asyncio.run(run())
    assert calls == [500, 100]
    counts = (found["asked"], found["returned"], found["missing"], found["asked_in_failed_requests"])
    assert counts == (600, 100, 0, 500)


def test_one_loop_failing_does_not_stop_the_others(tmp_path):
    def broken(*_):
        raise RuntimeError("this service is down")

    save_positions_at(tmp_path, BASE)
    rows = [*head(BASE + 45), trade(BASE + 10), *past(BASE)]
    service = run_service(tmp_path, fetch_events=broken, fetch_books=FakeBooks(), fetch_trades=TwoTapes(rows, rows))
    assert seconds_of(read_parts(tmp_path, "polymarket_trades")) == [BASE + 10]  # the tape went on
    assert service.passes["open_markets_last_failure"]["failures_in_a_row"] >= 2  # and the pass kept being retried
    assert "this service is down" in service.passes["closed_markets_last_failure"]["error"]

    other = tmp_path / "other"
    other.mkdir()
    service = run_service(other, fetch_events=FakeGamma([event(1, [market(11)])]), fetch_books=broken,
                          fetch_trades=broken)
    assert {line["market"]["id"] for line in read_parts(other, "polymarket_markets")} == {"11"}  # markets went on
    assert {line["event"]["id"] for line in read_parts(other, "polymarket_events")} == {"1"}
    assert service.followers["polymarket_trades"].failed_reads >= 2
    assert service.status()["tapes"]["polymarket_trades"]["last_read_at"] is None  # the stalled tape shows
    assert service.passes["books"]["asked_in_failed_requests"] == 1 and not read_parts(other, "polymarket_books")


def test_a_stop_uploads_the_open_parts_even_while_a_request_hangs(tmp_path, monkeypatch):
    monkeypatch.setattr(polymarket, "SHUTDOWN_WAIT_SECONDS", 0.2)
    release = threading.Event()

    def hanging(params):  # Gamma never answers: the thread is still inside the request when the stop comes
        release.wait(3)
        return []

    save_positions_at(tmp_path, BASE)
    rows = [*head(BASE + 45), trade(BASE + 10), *past(BASE)]
    made = {}

    async def run():
        service = made["service"] = Polymarket(str(tmp_path), part_seconds=3600, trades_every=0.02,
                                               fetch_events=hanging, fetch_books=FakeBooks(),
                                               fetch_trades=TwoTapes(rows, rows), tmp_dir=str(tmp_path), handover=0)
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, service.stop.set)
        started = loop.time()
        try:
            await asyncio.wait_for(service.run(), timeout=5)
            made["seconds"] = loop.time() - started
        finally:
            release.set()  # let the stand-in request end, so the test's own threads can

    asyncio.run(run())
    assert made["seconds"] < 2  # the stop did not wait for the request
    assert seconds_of(read_parts(tmp_path, "polymarket_trades")) == [BASE + 10]
    assert (tmp_path / FILLS.position_key).read_text() == str((BASE + 10) * 1_000_000)
