"""The Kalshi trade-history job, run against a stand-in for Kalshi's two tiers into a local folder."""
import gzip
import json
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from ingest import kalshi_trades_history as history
from stream.kalshi_trades import created_us, trade_line
from stream.sink import LocalSink, PartWriter

SINCE = datetime(2025, 8, 1, tzinfo=timezone.utc)
HISTORICAL, LIVE = history.TRADES_PATH["historical"], history.TRADES_PATH["live"]
OLD_LIST, NEW_LIST = history.MARKETS_PATH["historical"], history.MARKETS_PATH["live"]
LISTS = {OLD_LIST: "historical", NEW_LIST: "live"}
TRADES = {HISTORICAL: "historical", LIVE: "live"}
NAN, INFINITY = float("nan"), float("inf")
QUARTER_OF_AN_HOUR = [5.0, 10.0, 20.0, 40.0, 80.0] + [120.0] * 6  # the waits between twelve tries


def trade(trade_id, ticker, second, contracts="10.00"):
    when = datetime.fromtimestamp(1_790_000_000 + second, timezone.utc).isoformat().replace("+00:00", "Z")
    return {"trade_id": trade_id, "ticker": ticker, "created_time": when, "yes_price_dollars": "0.4200",
            "no_price_dollars": "0.5800", "count_fp": contracts, "taker_side": "yes", "taker_book_side": "bid",
            "taker_outcome_side": "yes", "is_block_trade": False}


def trades_of(ticker, count, contracts="10.00"):
    """`count` trades, newest first as Kalshi returns them."""
    return [trade(f"{ticker}#{number}", ticker, number, contracts) for number in reversed(range(count))]


def market(ticker, volume, close="2026-09-14T20:00:00Z"):
    return {"ticker": ticker, "open_time": "2026-09-01T00:00:00Z", "close_time": close, "volume_fp": volume}


class Crash(BaseException):
    """Stands in for the job being killed. A kill is not an Exception, so nothing in the job catches it."""


class FakeClock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def long_waits(self):
        """The waits after a failure; the short ones are the pace between calls."""
        return [seconds for seconds in self.slept if seconds >= history.BACKOFF_FIRST_SECONDS]


class FakeKalshi:
    """Both of Kalshi's tiers behind the one `send` the job's client calls: the market lists and the trades."""

    def __init__(self, historical=(), live=(), page_size=2, clock=None):
        self.listed = {"historical": list(historical), "live": list(live)}
        self.trades = {"historical": {}, "live": {}}  # tier -> ticker -> trades, newest first
        self.page_size, self.clock = page_size, clock
        self.headers = {"historical": {"cost": 10.0}, "live": {"cost": 50.0, "remaining": 550.0}}
        # ticker, or the path of a market list -> what to answer its next calls with, in turn: a status, a Reply,
        # an exception, or None for the real answer. A last item of "always" gives the first one every time.
        self.answers = {}
        self.asked, self.asked_at = [], []  # the calls for trades: (path, ticker, cursor), and when
        self.listings, self.listings_at, self.list_limits = [], [], []  # the calls for a list: (path, cursor), ...

    def give(self, tier, ticker, trades):
        self.trades[tier][ticker] = trades

    def planned(self, key):
        plan = self.answers.get(key)
        if not plan:
            return None
        answer = plan[0] if plan[-1] == "always" else plan.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer if answer is None or isinstance(answer, history.Reply) else history.Reply(answer, {})

    def send(self, url, params):
        path = url[len(history.KALSHI):]
        now = self.clock.now if self.clock else None
        if path in LISTS:
            self.listings.append((path, params.get("cursor")))
            self.listings_at.append(now)
            self.list_limits.append(params["limit"])
            return self.planned(path) or self.list_page(LISTS[path], params)
        self.asked.append((path, params["ticker"], params.get("cursor")))
        self.asked_at.append(now)
        return self.planned(params["ticker"]) or self.trade_page(TRADES[path], params)

    def list_page(self, tier, params):
        """Two markets a page. Like the real replies, it names no cost."""
        assert (params.get("status") == "settled") == (tier == "live")
        prefix = params["series_ticker"] + "-"
        markets = [item for item in self.listed[tier]
                   if not isinstance(item, dict) or str(item.get("ticker") or prefix).startswith(prefix)]
        start = int(params.get("cursor") or 0)
        more = start + 2 < len(markets)
        return history.Reply(200, {"markets": markets[start:start + 2], "cursor": str(start + 2) if more else ""})

    def trade_page(self, tier, params):
        trades = self.trades[tier].get(params["ticker"], [])
        start = int(params.get("cursor") or 0)
        more = start + self.page_size < len(trades)
        body = {"trades": trades[start:start + self.page_size], "cursor": str(start + self.page_size) if more else ""}
        return history.Reply(200, body, **self.headers[tier])

    def tickers_asked(self, path=None):
        return [ticker for asked_path, ticker, _ in self.asked if path in (None, asked_path)]


class RecordingSink(LocalSink):
    """A local sink that keeps every progress the job saves for KXNFLGAME, in order."""

    def __init__(self, root):
        super().__init__(root)
        self.saved = []

    def put_text(self, key, text):
        if key == f"{history.STATE}/KXNFLGAME":
            self.saved.append(json.loads(text))
        super().put_text(key, text)


class FlakySink(LocalSink):
    """A local sink whose first few calls of each kind fail."""

    def __init__(self, root, **failures):
        super().__init__(root)
        self.failures = failures

    def fail(self, kind):
        if self.failures.get(kind, 0) > 0:
            self.failures[kind] -= 1
            raise OSError("bucket unreachable")

    def put(self, local_path, key):
        self.fail("put")
        super().put(local_path, key)

    def put_text(self, key, text):
        self.fail("put_text")
        super().put_text(key, text)

    def get_text(self, key):
        self.fail("get_text")
        return super().get_text(key)


@pytest.fixture(autouse=True)
def a_new_second_for_every_part(monkeypatch):
    """Part names carry the second they were opened in. Two runs in one test would otherwise open their first
    part in the same second and the second run's part would replace the first's."""
    ticks = iter(range(10 ** 9))
    start = datetime(2026, 12, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("stream.sink.utc_now", lambda: start + timedelta(seconds=next(ticks)))


def job(tmp_path, kalshi, clock=None, part_bytes=64 * 2 ** 20, sink=None):
    """The sink, the landing and the client of one run of the job."""
    clock = clock or kalshi.clock or FakeClock()
    sink = history.PatientSink(sink or LocalSink(tmp_path / "landing"), clock.sleep)
    client = history.Client(kalshi.send, clock=clock, sleep=clock.sleep)
    writer = PartWriter(history.STREAM, sink, 3600, part_bytes, tmp_dir=str(tmp_path))
    return sink, history.Landing(writer), client


def run(tmp_path, kalshi, series="KXNFLGAME", clock=None, limit=None, part_bytes=64 * 2 ** 20, sink=None):
    """One series, as run_series reads it."""
    sink, landing, client = job(tmp_path, kalshi, clock, part_bytes, sink)
    listing, progress = history.run_series(series, SINCE, sink, landing, client, limit)
    return listing, progress, client


def run_job(tmp_path, kalshi, series_names=("KXNFLGAME",), sink=None):
    """Every series, as main() runs them. Returns the exit code."""
    sink, landing, client = job(tmp_path, kalshi, sink=sink)
    return history.run_all(list(series_names), SINCE, sink, landing, client)


def raw_lines(tmp_path):
    lines = []
    for path in sorted((tmp_path / "landing" / history.STREAM).rglob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            lines += handle.read().splitlines()
    return lines


def landed(tmp_path):
    return [json.loads(line) for line in raw_lines(tmp_path)]


def landed_ids(tmp_path):
    return Counter(line["trade_id"] for line in landed(tmp_path))


def manifests(tmp_path):
    folder = tmp_path / "landing" / "_manifests" / history.STREAM
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.rglob("*.json"))]


def state_file(tmp_path, name):
    return tmp_path / "landing" / history.STATE / name


def saved_progress(tmp_path, series="KXNFLGAME"):
    return json.loads(state_file(tmp_path, series).read_text(encoding="utf-8"))


def gaps(times):
    return [round(later - earlier, 6) for earlier, later in zip(times, times[1:])]


# ---------- what is read, and from where ----------

def test_a_market_is_read_to_its_last_page_and_its_lines_are_the_live_stream_s(tmp_path):
    ticker = "KXNFLGAME-25SEP07AAABBB-AAA"
    kalshi = FakeKalshi(historical=[market(ticker, "50.00")])
    kalshi.give("historical", ticker, trades_of(ticker, 5))
    listing, progress, client = run(tmp_path, kalshi)
    assert kalshi.asked == [(HISTORICAL, ticker, None), (HISTORICAL, ticker, "2"), (HISTORICAL, ticker, "4")]
    lines = landed(tmp_path)
    by_id = {item["trade_id"]: item for item in trades_of(ticker, 5)}
    assert len(lines) == 5 and {line["trade_id"] for line in lines} == set(by_id)
    for line in lines:  # the same fields, built the same way, as a line of the live kalshi_trades stream
        assert line == json.loads(trade_line(by_id[line["trade_id"]], line["received_at"]))
        assert line["contracts"] == 10.0 and line["yes_price"] == 0.42
    assert progress.complete and (progress.markets_read, progress.trades, progress.calls) == (1, 5, 3)
    assert progress.failed == [] and progress.unreconciled == []
    assert (progress.unreadable_trades, progress.trades_without_id) == (0, 0)
    assert client.calls == 3 + len(kalshi.listings)  # the calls for the market lists go through the client too
    (manifest,) = manifests(tmp_path)
    times = [created_us(item) for item in by_id.values()]
    assert manifest["events"] == 5 and manifest["source"] == history.STREAM
    assert (manifest["first_event_us"], manifest["last_event_us"]) == (min(times), max(times))  # the period covered
    assert manifest["key"].startswith(f"{history.STREAM}/dt=") and manifest["key"].endswith(".jsonl.gz")


def test_a_market_s_trades_come_from_the_tier_that_lists_it(tmp_path):
    old, new, moving = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLGAME-26NOV01CCCDDD-CCC", "KXNFLGAME-26OCT05EEEFFF-EEE"
    kalshi = FakeKalshi(historical=[market(old, "20.00"), market(moving, "10.00")],
                        live=[market(new, "20.00"), market(moving, "10.00")])
    kalshi.give("historical", old, trades_of(old, 2))
    kalshi.give("live", new, trades_of(new, 2))
    # Kalshi also serves a live market's trades from before the cut-off on the historical endpoint: not read twice
    kalshi.give("historical", new, trades_of(new, 1))
    kalshi.give("historical", moving, trades_of(moving, 1))  # listed by both tiers: the historical endpoint has it
    listing, progress, _ = run(tmp_path, kalshi)
    assert [item[:2] for item in listing["markets"]] == [[new, "live"], [moving, "historical"], [old, "historical"]]
    assert kalshi.asked == [(LIVE, new, None), (HISTORICAL, moving, None), (HISTORICAL, old, None)]
    assert landed_ids(tmp_path) == Counter([f"{new}#0", f"{new}#1", f"{moving}#0", f"{old}#0", f"{old}#1"])
    assert progress.unreconciled == [] and progress.markets_read == 3


def test_a_market_a_little_short_of_its_volume_is_read_from_the_other_tier_too_and_named(tmp_path):
    moved, never = "KXNFLGAME-26OCT11AAABBB-AAA", "KXNFLGAME-26OCT11CCCDDD-CCC"
    kalshi = FakeKalshi(live=[market(moved, "30.00"), market(never, "20.10")])
    newest_first = trades_of(moved, 3)
    kalshi.give("live", moved, newest_first[:2])        # trades #2 and #1: 20 of the 30 contracts
    kalshi.give("historical", moved, newest_first[1:])  # trades #1 and #0: one already written, one new
    kalshi.give("live", never, trades_of(never, 2))     # 20 contracts of a listed 20.10, on neither endpoint
    listing, progress, _ = run(tmp_path, kalshi)
    assert kalshi.tickers_asked(LIVE) == [moved, never] and kalshi.tickers_asked(HISTORICAL) == [moved, never]
    assert landed_ids(tmp_path) == Counter([f"{moved}#0", f"{moved}#1", f"{moved}#2", f"{never}#0", f"{never}#1"])
    # half a percent short: counted as read, and named for someone to look into
    assert progress.unreconciled == [{"ticker": never, "trades": 2, "contracts": "20.00", "volume": "20.10"}]
    assert progress.markets_read == 2 and progress.trades == 5 and progress.complete and progress.failed == []
    (first, count, problem) = history.summary("KXNFLGAME", listing, progress)
    assert "2 of 2 read in full, 5 trades in those" in first and "1 markets do not add up" in count
    assert never in problem and "does not add up" in problem and "20.10" in problem


def test_a_market_far_short_of_its_volume_is_a_failed_market_and_is_read_again(tmp_path, caplog):
    short, empty, fine = (f"KXNFLGAME-26SEP13AAABBB-{team}" for team in ("AAA", "BBB", "CCC"))
    kalshi = FakeKalshi(historical=[market(short, "99.00"), market(empty, "10.00"), market(fine, "10.00")])
    kalshi.give("historical", short, trades_of(short, 2))  # 20 of 99 contracts; `empty` has no trade on either tier
    kalshi.give("historical", fine, trades_of(fine, 1))
    assert run_job(tmp_path, kalshi) == 1
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [short, empty] and saved["markets_read"] == 1 and saved["unreconciled"] == []
    assert saved["failed_times"] == {short: 2, empty: 2}  # in the pass, and when read again at the end of the run
    assert (f"{short} could not be read in full and will be read again: Short: read short: 2 trades of 20.00 "
            f"contracts came from the two tiers, and Kalshi lists a volume of 99.00") in caplog.text
    assert f"{empty} could not be read in full and will be read again: Short: read short: 0 trades of 0" in caplog.text
    assert kalshi.tickers_asked(HISTORICAL).count(short) == 2 and kalshi.tickers_asked(LIVE).count(short) == 2
    kalshi.give("historical", short, trades_of(short, 2) + [trade(f"{short}#big", short, 50, "79.00")])
    kalshi.give("live", empty, trades_of(empty, 1))
    assert run_job(tmp_path, kalshi) == 0  # Kalshi has the rest now
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [] and saved["failed_times"] == {} and saved["markets_read"] == 3
    assert set(landed_ids(tmp_path)) == {f"{short}#0", f"{short}#1", f"{short}#big", f"{empty}#0", f"{fine}#0"}


def test_an_empty_page_after_a_cursor_ends_a_market_only_when_its_trades_add_up(tmp_path, caplog):
    whole, short = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLGAME-26SEP13AAABBB-BBB"
    kalshi = FakeKalshi(historical=[market(whole, "20.00"), market(short, "40.00")])
    kalshi.give("historical", short, trades_of(short, 4))
    empty = history.Reply(200, {"trades": [], "cursor": ""}, cost=10.0)
    # all 20 contracts have come when the empty page does: nothing is missing, so that is the end
    kalshi.answers[whole] = [history.Reply(200, {"trades": trades_of(whole, 2), "cursor": "2"}, cost=10.0), empty]
    # 20 of 40 contracts have come: the list was cut short, so the market fails and is read again
    kalshi.answers[short] = [history.Reply(200, {"trades": trades_of(short, 4)[:2], "cursor": "2"}, cost=10.0), empty]
    assert run_job(tmp_path, kalshi) == 0  # the read at the end of the run gets the whole of the short one
    assert kalshi.tickers_asked() == [whole] * 2 + [short] * 4
    assert f"{short}: page 2 of /historical/trades held no trade it had not sent before" in caplog.text
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [] and saved["markets_read"] == 2 and saved["unreconciled"] == []
    counts = landed_ids(tmp_path)
    assert set(counts) == {f"{whole}#0", f"{whole}#1"} | {f"{short}#{number}" for number in range(4)}
    assert {trade_id for trade_id, count in counts.items() if count > 1} == {f"{short}#2", f"{short}#3"}  # the repeats


def test_markets_that_never_traded_or_closed_too_early_are_counted_and_not_read(tmp_path):
    traded = ["KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLGAME-26SEP13AAABBB-BBB"]
    undated = dict(market("KXNFLGAME-26SEP20NODATE-AAA", "10.00"), close_time=None)
    kalshi = FakeKalshi(historical=[market(traded[0], "10.00"), market("KXNFLGAME-26SEP13CCCDDD-CCC", "0.00"),
                                    market("KXNFLGAME-25JUL04EARLY-AAA", "10.00", close="2025-07-04T20:00:00Z"),
                                    undated, market("KXNFLRSHYDS-26SEP13OTHER-X", "10.00")],
                        live=[market(traded[1], "10.00"), market("KXNFLGAME-26NOV01CCCDDD-CCC", "0")])
    for tier, ticker in (("historical", traded[0]), ("live", traded[1])):
        kalshi.give(tier, ticker, trades_of(ticker, 1))
    listing, progress, _ = run(tmp_path, kalshi)
    assert (listing["listed"], listing["no_volume"], listing["undated"], listing["malformed"]) == (4, 2, 1, 0)
    assert [item[0] for item in listing["markets"]] == traded and kalshi.tickers_asked() == traded
    assert listing["markets"][0] == [traded[0], "historical", "10.00"]  # the volume as Kalshi wrote it
    (line,) = history.summary("KXNFLGAME", listing, progress)
    assert ("4 markets listed, 2 skipped for no volume, 1 skipped for no close time, 0 skipped as malformed, "
            "2 of 2 read in full") in line


# ---------- the list of markets (second review, point 1) ----------

def test_a_list_is_kept_only_when_a_second_read_names_every_market_of_the_first(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(3)]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    cut_short = history.Reply(200, {"markets": [market(tickers[0], "10.00")], "cursor": ""})
    kalshi.answers[OLD_LIST] = [None, None, cut_short]  # the first read is whole (two pages); the second is cut short
    assert run_job(tmp_path, kalshi) == 1
    assert ("two reads of /historical/markets for KXNFLGAME do not agree: 2 of the 3 markets of the first are not "
            "among the 1 of the second") in caplog.text
    assert not state_file(tmp_path, "KXNFLGAME.markets").exists() and kalshi.asked == []  # nothing saved, nothing read
    assert run_job(tmp_path, kalshi) == 0  # the next run lists again, and both reads are whole
    assert "/historical/markets named 3 settled markets when first read and 3 when read again" in caplog.text
    assert "/markets named 0 settled markets when first read and 0 when read again" in caplog.text
    assert landed_ids(tmp_path) == Counter(f"{ticker}#0" for ticker in tickers)
    # the second read asks for pages of another size, or Kalshi's cache would answer it with the first one's reply
    assert kalshi.list_limits[:2] == [1000, 999] and set(kalshi.list_limits) == {1000, 999}


def test_a_list_is_built_from_the_second_read_which_may_name_more(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(3)]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    # the first read is cut short and the second is whole: every market of the first is in the second
    kalshi.answers[OLD_LIST] = [history.Reply(200, {"markets": [market(tickers[0], "10.00")], "cursor": ""})]
    listing, progress, _ = run(tmp_path, kalshi)
    assert [item[0] for item in listing["markets"]] == tickers and progress.markets_read == 3


def test_a_series_that_neither_tier_lists_is_not_saved_as_an_empty_list(tmp_path, caplog):
    yards = "KXNFLRSHYDS-26SEP13AAABBB-X"
    kalshi = FakeKalshi(historical=[market(yards, "10.00")])
    kalshi.give("historical", yards, trades_of(yards, 1))
    assert run_job(tmp_path, kalshi, ["KXNFLGAME", "KXNFLRSHYDS"]) == 1  # not exit 0 for having read nothing
    assert "neither tier lists a settled market for KXNFLGAME" in caplog.text
    assert not state_file(tmp_path, "KXNFLGAME.markets").exists()
    assert landed_ids(tmp_path) == Counter([f"{yards}#0"])  # and the next series is read


# ---------- pace (first review, points 4 and 5) ----------

def test_calls_are_spaced_by_what_they_cost(tmp_path):
    old, new = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(historical=[market(old, "50.00")], live=[market(new, "50.00")], page_size=1, clock=clock)
    kalshi.give("historical", old, trades_of(old, 5))
    kalshi.give("live", new, trades_of(new, 5))
    run(tmp_path, kalshi)
    asked_at = {path: [when for (asked, _, _), when in zip(kalshi.asked, kalshi.asked_at) if asked == path]
                for path in (LIVE, HISTORICAL)}
    assert gaps(asked_at[LIVE]) == [1.0] * 4          # 50 tokens a call at a quarter of the 200 a second regained
    assert gaps(asked_at[HISTORICAL]) == [0.25] * 4   # 10 tokens a call would allow 5 a second; never more than 4
    assert all(gap >= 0.25 for gap in gaps(sorted(kalshi.asked_at)))
    assert history.wait_after(50.0, 550.0) == 1.0
    assert history.wait_after(50.0, 100.0) == 2.0  # the bucket is low: someone else is reading too, so wait longer


def test_a_low_bucket_slows_the_job_down(tmp_path):
    new = "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(live=[market(new, "30.00")], page_size=1, clock=clock)
    kalshi.headers["live"]["remaining"] = 100.0
    kalshi.give("live", new, trades_of(new, 3))
    run(tmp_path, kalshi)
    assert gaps(kalshi.asked_at) == [2.0, 2.0]


def test_the_market_lists_are_read_through_the_same_client_at_one_call_a_second(tmp_path):
    clock = FakeClock()
    new = [market(f"KXNFLGAME-26NOV01CCCDDD-T{number}", "10.00") for number in range(5)]  # three pages of two
    old = [market(f"KXNFLGAME-26SEP13AAABBB-T{number}", "10.00") for number in range(3)]  # two pages
    kalshi = FakeKalshi(historical=old, live=new, clock=clock)
    for tier, markets in (("live", new), ("historical", old)):
        for item in markets:
            kalshi.give(tier, item["ticker"], trades_of(item["ticker"], 1))
    kalshi.answers[OLD_LIST] = [history.Reply(429, {}, retry_after=30.0)]
    listing, progress, client = run(tmp_path, kalshi)
    assert [path for path, _ in kalshi.listings] == ["/markets"] * 6 + ["/historical/markets"] * 5  # each list twice
    # a list reply names no cost and is paced by what it was measured to cost, which is what the dearest call costs;
    # the 429 is waited out for as long as Kalshi asked
    assert gaps(kalshi.listings_at) == [1.0] * 6 + [30.0] + [1.0] * 3
    assert kalshi.asked_at[0] - kalshi.listings_at[-1] == 1.0  # and the first call for trades waits its turn too
    assert history.call_cost(NEW_LIST, None) == history.call_cost(OLD_LIST, None) == 50.0
    assert client.rate_limited == 1 and client.calls == 11 + 8 and progress.calls == 8 and progress.markets_read == 8


def test_rate_limit_headers_are_held_within_bounds():
    assert history.call_cost(LIVE, NAN) == 50.0 and history.call_cost(LIVE, None) == 50.0
    assert history.call_cost(LIVE, 0.0) == 50.0 and history.call_cost(LIVE, -50.0) == 50.0  # never under the known cost
    assert history.call_cost(HISTORICAL, 5.0) == 10.0 and history.call_cost(HISTORICAL, 30.0) == 30.0
    assert history.call_cost(LIVE, INFINITY) == 50.0 and history.call_cost(LIVE, 1e9) == history.BUCKET_TOKENS
    assert history.call_cost("/somewhere/else", None) == history.DEFAULT_COST == 50.0
    assert history.wait_after(NAN, NAN) == 1.0 and history.wait_after(INFINITY, INFINITY) == 1.0
    assert history.wait_after(50.0, -1e9) == 2.5 and history.wait_after(50.0, 1e9) == 1.0
    assert history.wait_after(1e9, None) == 12.0  # at most the whole bucket at our share of the refill
    assert history.backoff_seconds(0, 1e9) == history.RETRY_AFTER_MAX_SECONDS == 300.0
    assert history.backoff_seconds(0, NAN) == 5.0 and history.backoff_seconds(0, -7.0) == 5.0
    assert history.backoff_seconds(0, INFINITY) == 5.0 and history.backoff_seconds(30, None) == 120.0
    assert history.header_number({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, "Retry-After") is None
    assert history.bounded(10 ** 400, 0.0, 1.0) is None  # too large for a float: not a number this job can use


@pytest.mark.parametrize("headers", [{"cost": NAN, "remaining": NAN}, {"cost": 0.0},
                                     {"cost": -50.0, "remaining": INFINITY}, {"cost": INFINITY, "remaining": 1e9}, {}])
def test_no_header_can_switch_the_pacing_off(tmp_path, headers):
    ticker = "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(live=[market(ticker, "40.00")], page_size=1, clock=clock)
    kalshi.headers["live"] = headers
    kalshi.give("live", ticker, trades_of(ticker, 4))
    run(tmp_path, kalshi)
    assert gaps(kalshi.asked_at) == [1.0, 1.0, 1.0]


def test_a_retry_after_is_capped_and_the_wait_taken_is_logged(tmp_path, caplog):
    ticker = "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(live=[market(ticker, "20.00")], page_size=1, clock=clock)
    kalshi.give("live", ticker, trades_of(ticker, 2))
    kalshi.answers[ticker] = [history.Reply(429, {}, retry_after=99999.0)]
    listing, progress, _ = run(tmp_path, kalshi)
    assert gaps(kalshi.asked_at) == [300.0, 1.0] and progress.failed == []
    assert "waiting 300 s (Retry-After said 99999 s)" in caplog.text


def test_a_call_has_a_time_limit_for_connecting_and_one_for_the_reply():
    class FakeResponse:
        status_code = 200
        headers = {"X-Ratelimit-Cost": "50", "X-Ratelimit-Remaining": "550"}

        def json(self):
            return {"trades": []}

    class FakeSession:
        def get(self, url, params=None, timeout=None):
            self.seen = (url, params, timeout)
            return FakeResponse()

    session = FakeSession()
    reply = history.send(session, "https://kalshi/trades", {"ticker": "T"})
    assert session.seen == ("https://kalshi/trades", {"ticker": "T"}, (10, 30))  # never one that waits for ever
    assert reply == history.Reply(200, {"trades": []}, 50.0, 550.0, None)


# ---------- when Kalshi fails (first review, point 1; second review, points 3 and 4) ----------

def test_a_rate_limit_reply_is_waited_out_with_longer_waits_and_counted(tmp_path):
    ticker = "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(live=[market(ticker, "20.00")], clock=clock)
    kalshi.give("live", ticker, trades_of(ticker, 2))
    kalshi.answers[ticker] = [429, history.Reply(429, {}, retry_after=45.0), 503,
                              history.requests.ConnectionError("reset")]
    listing, progress, client = run(tmp_path, kalshi)
    assert clock.long_waits() == [5.0, 45.0, 20.0, 40.0]  # 5 s, then what Kalshi asked for, then 20 s and 40 s
    assert (client.rate_limited, progress.rate_limited, progress.calls) == (2, 2, 5)
    assert len(landed(tmp_path)) == 2 and progress.failed == [] and progress.complete


def test_an_outage_of_a_quarter_of_an_hour_is_waited_out(tmp_path):
    ticker = "KXNFLGAME-26NOV01CCCDDD-CCC"
    clock = FakeClock()
    kalshi = FakeKalshi(live=[market(ticker, "20.00")], clock=clock)
    kalshi.give("live", ticker, trades_of(ticker, 2))
    kalshi.answers[ticker] = [503] * (history.MAX_ATTEMPTS - 1)  # down for every try but the last
    listing, progress, _ = run(tmp_path, kalshi)
    assert clock.long_waits() == QUARTER_OF_AN_HOUR
    assert 14 * 60 <= sum(QUARTER_OF_AN_HOUR) <= 16 * 60  # where six tries used to give up after 155 s
    assert progress.failed == [] and progress.complete and len(landed(tmp_path)) == 2


def test_a_failed_market_is_read_again_at_the_end_of_the_run_and_by_the_next_run(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    tickers = [f"KXNFLGAME-26SEP13AAABBB-{team}" for team in ("AAA", "BBB", "CCC", "DDD")]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    kalshi.answers[tickers[1]] = [500] * history.MAX_ATTEMPTS  # down for the whole of its first read, back after it
    kalshi.answers[tickers[2]] = [404, "always"]               # refused: a few tries, in the pass and at the end
    sink = RecordingSink(tmp_path / "landing")
    assert run_job(tmp_path, kalshi, sink=sink) == 1  # exit 1: a market is still to do
    assert Counter(kalshi.tickers_asked()) == {tickers[0]: 1, tickers[1]: history.MAX_ATTEMPTS + 1,
                                               tickers[2]: 2 * history.REFUSED_ATTEMPTS, tickers[3]: 1}
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [tickers[2]] and saved["markets_read"] == 3 and saved["complete"]
    assert landed_ids(tmp_path) == Counter(f"{ticker}#0" for ticker in (tickers[0], tickers[1], tickers[3]))
    # the summary says what is true of a failed market: perhaps partly landed, read again, repeats removed
    (told,) = [record.getMessage() for record in caplog.records if "still to do" in record.getMessage()]
    assert "1 markets could not be read in full" in told and told.endswith(tickers[2])
    assert "may already be in the stream" in told and "one of each trade_id" in told and "NOT in" not in told
    # in every state the run saved, a market the pass has dealt with was read in full or is on the failed list
    assert len(sink.saved) >= 4
    assert all(state["finished"] + 1 == state["markets_read"] + len(state["failed"]) for state in sink.saved)
    assert sink.saved[0]["failed"] == [tickers[1]] and sink.saved[0]["finished"] == 1

    asked = len(kalshi.asked)
    kalshi.answers.clear()
    assert run_job(tmp_path, kalshi, sink=sink) == 0  # Kalshi answers now: the failed market is read, and only it
    assert kalshi.tickers_asked()[asked:] == [tickers[2]]
    assert saved_progress(tmp_path)["failed"] == [] and saved_progress(tmp_path)["markets_read"] == 4
    assert landed_ids(tmp_path) == Counter(f"{ticker}#0" for ticker in tickers)
    assert run_job(tmp_path, kalshi, sink=sink) == 0 and len(kalshi.asked) == asked + 1  # nothing is left to read


def test_a_kill_after_a_failed_market_finds_it_on_the_saved_failed_list(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(3)]
    kalshi = FakeKalshi(historical=[market(ticker, "20.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 2))
    first_page = history.Reply(200, {"trades": trades_of(tickers[0], 2)[:1], "cursor": "1"}, cost=10.0)
    kalshi.answers[tickers[0]] = [first_page, 404, 404, 404]  # one page lands, then the market fails
    kalshi.answers[tickers[1]] = [Crash("killed")]            # and the job dies in the next market
    with pytest.raises(Crash):
        run(tmp_path, kalshi)
    saved = saved_progress(tmp_path)
    assert (saved["finished"], saved["failed"], saved["markets_read"]) == (0, [tickers[0]], 0)
    assert landed_ids(tmp_path) == Counter([f"{tickers[0]}#1"])  # part of the failed market is in the stream
    listing, progress, _ = run(tmp_path, kalshi)
    assert progress.complete and progress.failed == [] and progress.markets_read == 3
    counts = landed_ids(tmp_path)
    assert set(counts) == {f"{ticker}#{number}" for ticker in tickers for number in range(2)}
    assert {trade_id for trade_id, count in counts.items() if count > 1} == {f"{tickers[0]}#1"}  # the repeat


def test_failures_in_a_row_stop_the_run_and_the_next_run_goes_on_and_reads_them(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number:02d}" for number in range(8)]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    for ticker in tickers[1:]:
        kalshi.answers[ticker] = [403, "always"]  # Kalshi refusing everything
    with pytest.raises(history.Stopped, match="5 KXNFLGAME markets in a row could not be read in the pass"):
        run(tmp_path, kalshi)
    stopped_at = 1 + history.FAILURES_IN_A_ROW_TO_STOP  # it did not run on to the end of the list
    assert kalshi.tickers_asked() == tickers[:1] + [ticker for ticker in tickers[1:stopped_at]
                                                    for _ in range(history.REFUSED_ATTEMPTS)]
    saved = saved_progress(tmp_path)
    assert (saved["finished"], saved["ticker"], saved["complete"]) == (5, tickers[5], False)
    assert saved["failed"] == tickers[1:stopped_at]  # passed over, and every one of them on the list to read again
    asked = len(kalshi.asked)
    kalshi.answers.clear()
    listing, progress, _ = run(tmp_path, kalshi)  # Kalshi is back: the rest of the pass, then the failed ones
    assert kalshi.tickers_asked()[asked:] == tickers[stopped_at:] + tickers[1:stopped_at]
    assert progress.complete and progress.failed == [] and progress.markets_read == 8
    assert landed_ids(tmp_path) == Counter(f"{ticker}#0" for ticker in tickers)


def test_failures_in_a_row_among_the_markets_read_again_stop_the_run_too(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number:02d}" for number in range(12)]
    down = tickers[1::2]  # six markets Kalshi does not answer for, never two in a row in the pass
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    for ticker in down:
        kalshi.answers[ticker] = [503, "always"]
    with pytest.raises(history.Stopped, match="5 KXNFLGAME markets in a row could not be read when read again"):
        run(tmp_path, kalshi)
    asked = Counter(kalshi.tickers_asked())
    assert all(asked[ticker] == 2 * history.MAX_ATTEMPTS for ticker in down[:5])
    assert asked[down[5]] == history.MAX_ATTEMPTS  # the sixth was not tried again: not 15 more minutes for each one
    saved = saved_progress(tmp_path)
    assert saved["failed"] == down and saved["complete"] and saved["markets_read"] == 6
    assert saved["failed_times"] == {}  # Kalshi not answering is no reason to give a market up
    kalshi.answers.clear()
    listing, progress, _ = run(tmp_path, kalshi)
    assert progress.failed == [] and progress.markets_read == 12


def test_a_market_that_fails_the_same_way_three_times_is_left_for_a_person(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    broken, down, fine = (f"KXNFLGAME-26SEP13AAABBB-{team}" for team in ("AAA", "BBB", "CCC"))
    kalshi = FakeKalshi(historical=[market(ticker, "20.00") for ticker in (broken, down, fine)])
    for ticker in (broken, down, fine):
        kalshi.give("historical", ticker, trades_of(ticker, 2))
    first_page = history.Reply(200, {"trades": trades_of(broken, 2)[:1], "cursor": "1"}, cost=10.0)
    kalshi.answers[broken] = [first_page, history.Reply(200, ["not", "an", "object"])] * 3  # the same way every time
    kalshi.answers[down] = [503, "always"]
    assert run_job(tmp_path, kalshi) == 1  # read in the pass and again at the end of the run
    assert saved_progress(tmp_path)["failed_times"] == {broken: 2}
    assert run_job(tmp_path, kalshi) == 1  # the next round reads it a third time
    assert saved_progress(tmp_path)["failed_times"] == {broken: 3}
    assert f"{broken} could not be read in full and is left for a person from now on: Malformed" in caplog.text
    assert run_job(tmp_path, kalshi) == 1 and run_job(tmp_path, kalshi) == 1  # and the rounds after that leave it alone
    asked = Counter(kalshi.tickers_asked())
    assert asked[broken] == 3 * 2 and landed_ids(tmp_path)[f"{broken}#1"] == 3  # its first page landed 3 times, not 5
    assert asked[down] == 5 * history.MAX_ATTEMPTS  # a market Kalshi does not answer for is tried in every round
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [broken, down] and saved["failed_times"] == {broken: 3}
    messages = [record.getMessage() for record in caplog.records]
    left = [message for message in messages if "left for a person: no run reads them again" in message][-1]
    assert "1 markets failed 3 times or more and are left for a person" in left
    assert left.endswith(f"{broken} (3 times)")
    assert [message for message in messages if "still to do" in message][-1].endswith(f" {down}")
    # a person has looked: Kalshi answers properly now, and the count is taken out of the saved progress
    kalshi.answers.clear()
    state_file(tmp_path, "KXNFLGAME").write_text(json.dumps(dict(saved, failed_times={})), encoding="utf-8")
    assert run_job(tmp_path, kalshi) == 0 and saved_progress(tmp_path)["failed"] == []


def test_an_outage_is_counted_against_a_market_only_when_part_of_it_was_written(tmp_path):
    partly, not_at_all = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLGAME-26SEP13AAABBB-BBB"
    kalshi = FakeKalshi(historical=[market(partly, "20.00"), market(not_at_all, "20.00")], page_size=1)
    for ticker in (partly, not_at_all):
        kalshi.give("historical", ticker, trades_of(ticker, 2))
    first_page = history.Reply(200, {"trades": trades_of(partly, 2)[:1], "cursor": "1"}, cost=10.0)
    kalshi.answers[partly] = [first_page] + [503] * history.MAX_ATTEMPTS  # Kalshi goes down after one page of it
    kalshi.answers[not_at_all] = [503] * history.MAX_ATTEMPTS             # and is still down for the next market
    sink = RecordingSink(tmp_path / "landing")
    assert run_job(tmp_path, kalshi, sink=sink) == 0  # Kalshi is back for the read at the end of the run
    # the one that put a trade in the stream is counted, since another read repeats that trade; the other is not
    assert (sink.saved[0]["failed"], sink.saved[0]["failed_times"]) == ([partly], {partly: 1})
    assert (sink.saved[1]["failed"], sink.saved[1]["failed_times"]) == ([partly, not_at_all], {partly: 1})
    assert saved_progress(tmp_path)["failed"] == [] and saved_progress(tmp_path)["failed_times"] == {}
    assert landed_ids(tmp_path) == Counter({f"{partly}#1": 2, f"{partly}#0": 1, f"{not_at_all}#1": 1,
                                            f"{not_at_all}#0": 1})


def test_a_failed_market_in_one_series_does_not_keep_the_next_series_from_being_read(tmp_path):
    game, yards = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLRSHYDS-26SEP13AAABBB-X"
    kalshi = FakeKalshi(historical=[market(game, "10.00"), market(yards, "10.00")])
    for ticker in (game, yards):
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    kalshi.answers[game] = [404, "always"]
    assert run_job(tmp_path, kalshi, ["KXNFLGAME", "KXNFLRSHYDS"]) == 1
    assert landed_ids(tmp_path) == Counter([f"{yards}#0"])
    assert saved_progress(tmp_path)["failed"] == [game]
    yards_progress = saved_progress(tmp_path, "KXNFLRSHYDS")
    assert yards_progress["complete"] and yards_progress["failed"] == []


# ---------- replies nobody expected (first review, points 2 and 3) ----------

@pytest.mark.parametrize("body, kind", [
    (["not", "an", "object"], "Malformed"),                                 # the page is not a JSON object
    ({"trades": ["not an object"], "cursor": ""}, "Malformed"),              # a trade is not one
    ({"trades": {"trade_id": "a"}, "cursor": ""}, "Malformed"),             # the trades are not a list
    ({"trades": [{"trade_id": ["a", "list"]}], "cursor": ""}, "TypeError"),  # something this job did not foresee
    ({"trades": [{"trade_id": "a", "count_fp": 10 ** 400}], "cursor": ""}, "OverflowError"),  # trade_line raises
])
def test_a_reply_nobody_expected_fails_its_market_alone_and_names_its_kind(tmp_path, caplog, body, kind):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-{team}" for team in ("AAA", "BBB", "CCC")]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    kalshi.answers[tickers[1]] = [history.Reply(200, body), "always"]
    assert run_job(tmp_path, kalshi) == 1  # no crash: the other markets are read and the run ends in order
    saved = saved_progress(tmp_path)
    assert saved["failed"] == [tickers[1]] and saved["markets_read"] == 2 and saved["complete"]
    assert f"{tickers[1]} could not be read in full and will be read again: {kind}: " in caplog.text
    kalshi.answers.clear()
    assert run_job(tmp_path, kalshi) == 0 and saved_progress(tmp_path)["failed"] == []
    assert landed_ids(tmp_path) == Counter(f"{ticker}#0" for ticker in tickers)


def test_a_market_list_with_entries_that_cannot_be_read_is_counted_through(tmp_path):
    no_zone = "KXNFLGAME-26SEP13AAABBB-AAA"
    kalshi = FakeKalshi(historical=[
        market(no_zone, "10.00", close="2026-09-14T20:00:00"),  # no time zone: comparing it with --since used to raise
        market("KXNFLGAME-25JUL04EARLY-AAA", "10.00", close="2025-07-04T20:00:00"),  # no zone, and before --since
        market("KXNFLGAME-26SEP13NOTANUMBER-AAA", "NaN"), market("KXNFLGAME-26SEP13NEGATIVE-AAA", "-5.00"),
        "not a market", {"close_time": "2026-09-14T20:00:00Z", "volume_fp": "10.00"},
        dict(market("KXNFLGAME-26SEP13NUMBER-AAA", "10.00"), close_time=1_789_000_000)])
    kalshi.give("historical", no_zone, trades_of(no_zone, 1))
    listing, progress, _ = run(tmp_path, kalshi)
    assert history.closed_at({"close_time": "2026-09-14T20:00:00"}) == datetime(2026, 9, 14, 20, tzinfo=timezone.utc)
    assert [item[0] for item in listing["markets"]] == [no_zone]
    assert (listing["listed"], listing["no_volume"], listing["undated"], listing["malformed"]) == (1, 0, 1, 4)
    assert progress.complete and progress.markets_read == 1 and landed_ids(tmp_path) == Counter([f"{no_zone}#0"])
    assert "1 skipped for no close time, 4 skipped as malformed" in history.summary("KXNFLGAME", listing, progress)[0]


def test_pages_that_go_round_in_a_circle_fail_the_market_instead_of_looping(tmp_path, caplog):
    same_cursor, same_trades, fine = (f"KXNFLGAME-26SEP13AAABBB-{team}" for team in ("AAA", "BBB", "CCC"))
    kalshi = FakeKalshi(historical=[market(ticker, "60.00") for ticker in (same_cursor, same_trades, fine)])
    for ticker in (same_cursor, same_trades, fine):
        kalshi.give("historical", ticker, trades_of(ticker, 6))  # three pages of two

    def page(ticker, first, cursor):
        return history.Reply(200, {"trades": trades_of(ticker, 6)[first:first + 2], "cursor": cursor}, cost=10.0)

    # asked for what follows cursor "2", Kalshi sends cursor "2" back: twice over, for the pass and the read at the end
    kalshi.answers[same_cursor] = [page(same_cursor, 0, "2"), page(same_cursor, 2, "2")] * 2
    # a new cursor every time, but the page it leads to holds only trades already sent
    kalshi.answers[same_trades] = [page(same_trades, 0, "2"), page(same_trades, 0, "4")] * 2
    assert run_job(tmp_path, kalshi) == 1
    assert Counter(kalshi.tickers_asked()) == {same_cursor: 4, same_trades: 4, fine: 3}  # two calls a read, no more
    assert saved_progress(tmp_path)["failed"] == [same_cursor, same_trades]
    assert f"{history.TRADES_PATH['historical']} gave back the cursor it was sent for {same_cursor}" in caplog.text
    assert f"{same_trades}: page 2 of /historical/trades held no trade it had not sent before" in caplog.text
    assert run_job(tmp_path, kalshi) == 0  # Kalshi pages properly now
    assert set(landed_ids(tmp_path)) == {f"{ticker}#{number}" for ticker in (same_cursor, same_trades, fine)
                                         for number in range(6)}


def test_a_market_with_more_pages_than_its_volume_could_fill_is_failed_at_the_cap(tmp_path, monkeypatch, caplog):
    assert history.page_cap(["T", "live", "79500000.00"]) == 9938  # 5 times the 1,987.5 pages of 40-contract trades
    assert history.page_cap(["T", "live", "3000.00"]) == history.PAGE_CAP_FLOOR == 20
    monkeypatch.setattr(history, "PAGE_CAP_FLOOR", 3)
    ticker = "KXNFLGAME-26SEP13AAABBB-AAA"
    kalshi = FakeKalshi(historical=[market(ticker, "50.00")], page_size=1)
    kalshi.give("historical", ticker, trades_of(ticker, 5))  # five pages, each with a new cursor and a new trade
    assert run_job(tmp_path, kalshi) == 1
    assert len(kalshi.asked) == 2 * 3  # three pages in the pass, three in the read at the end, never a fourth
    assert saved_progress(tmp_path)["failed"] == [ticker]
    assert f"went past 3 pages for {ticker}, whose volume is 50.00 contracts" in caplog.text


@pytest.mark.parametrize("second_page, problem", [
    ({"markets": [market("KXNFLGAME-26NOV01CCCDDD-NEW", "10.00")], "cursor": "2"}, "gave back the cursor it was sent"),
    ({"markets": [market("KXNFLGAME-26NOV01CCCDDD-AAA", "10.00")], "cursor": "4"}, "listed no market it had not"),
])
def test_a_market_list_that_goes_round_in_a_circle_is_not_used_and_the_next_series_is_read(
        tmp_path, caplog, second_page, problem):
    first = market("KXNFLGAME-26NOV01CCCDDD-AAA", "10.00")
    yards = "KXNFLRSHYDS-26SEP13AAABBB-X"
    kalshi = FakeKalshi(historical=[market(yards, "10.00")])
    kalshi.give("historical", yards, trades_of(yards, 1))
    first_page = history.Reply(200, {"markets": [first], "cursor": "2"})
    kalshi.answers[NEW_LIST] = [first_page, history.Reply(200, second_page)]
    assert run_job(tmp_path, kalshi, ["KXNFLGAME", "KXNFLRSHYDS"]) == 1
    assert problem in caplog.text and "its list of markets could not be had" in caplog.text
    assert kalshi.listings[:2] == [("/markets", None), ("/markets", "2")]  # two calls, not for ever
    assert not state_file(tmp_path, "KXNFLGAME.markets").exists()  # half a list is never saved
    assert landed_ids(tmp_path) == Counter([f"{yards}#0"]) and saved_progress(tmp_path, "KXNFLRSHYDS")["complete"]


def test_a_market_list_longer_than_its_cap_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "LISTING_PAGE_CAP", 2)
    listed = [market(f"KXNFLGAME-26NOV01CCCDDD-T{number}", "10.00") for number in range(5)]  # three pages of two
    kalshi = FakeKalshi(live=listed)
    with pytest.raises(history.Malformed, match="went past 2 pages"):
        run(tmp_path, kalshi)
    assert len(kalshi.listings) == 2 and kalshi.asked == []


# ---------- trades that cannot be read (first review, points 2 and 7; second review, points 6 and 8) ----------

def test_a_count_price_or_time_that_cannot_be_read_lands_as_null_and_is_counted(tmp_path, caplog):
    ticker = "KXNFLGAME-26SEP13AAABBB-AAA"
    by_id = {item["trade_id"]: item for item in trades_of(ticker, 8, contracts="1000.00")}
    by_id[f"{ticker}#0"]["count_fp"] = "NaN"            # comparing a Decimal NaN with the volume used to raise
    by_id[f"{ticker}#1"]["count_fp"] = "Infinity"
    by_id[f"{ticker}#2"]["yes_price_dollars"] = NAN     # what a bare NaN in Kalshi's reply is parsed to
    by_id[f"{ticker}#3"]["no_price_dollars"] = None
    by_id[f"{ticker}#4"]["created_time"] = "yesterday"
    by_id[f"{ticker}#5"]["created_time"] = "2026-09-14T20:00:00"  # no time zone: the live stream's reader raises
    by_id[f"{ticker}#6"]["taker_side"] = INFINITY       # not a number the tally counts, and still never written
    kalshi = FakeKalshi(historical=[market(ticker, "6020.00")], page_size=10)  # the two lost counts were 10 each
    kalshi.give("historical", ticker, list(by_id.values()))
    listing, progress, _ = run(tmp_path, kalshi)

    def refuse(token):
        raise AssertionError(f"{token} is not JSON")

    raw = raw_lines(tmp_path)
    lines = {line["trade_id"]: line for line in (json.loads(text, parse_constant=refuse) for text in raw)}
    assert len(raw) == 8 and not any("NaN" in text or "Infinity" in text for text in raw)
    assert lines[f"{ticker}#0"]["contracts"] is None and lines[f"{ticker}#1"]["contracts"] is None
    assert lines[f"{ticker}#2"]["yes_price"] is None and lines[f"{ticker}#2"]["contracts"] == 1000.0
    assert lines[f"{ticker}#3"]["no_price"] is None and lines[f"{ticker}#4"]["created_time"] == "yesterday"
    assert lines[f"{ticker}#5"]["created_time"] == "2026-09-14T20:00:00"  # written as Kalshi wrote it
    assert lines[f"{ticker}#6"]["taker_side"] is None and lines[f"{ticker}#7"]["contracts"] == 1000.0
    assert history.trade_time_us({"created_time": "2026-09-14T20:00:00"}) is None
    assert (progress.trades, progress.unreadable_trades) == (8, 6) and progress.failed == [] and progress.complete
    assert f"{ticker}: 6 of its 8 trades have a count, a price or a time that could not be read" in caplog.text
    # the two trades without a count leave the market 0.3% short: it is named, and nothing is dropped
    assert progress.unreconciled == [{"ticker": ticker, "trades": 8, "contracts": "6000.00", "volume": "6020.00"}]
    first = history.summary("KXNFLGAME", listing, progress)[0]
    assert "8 trades in those (6 with a count, price or time that could not be read)" in first
    assert saved_progress(tmp_path)["unreadable_trades"] == 6


def test_trades_without_an_id_are_written_counted_and_said_to_repeat(tmp_path, caplog):
    ticker = "KXNFLGAME-26SEP13AAABBB-AAA"
    trades = trades_of(ticker, 4)
    trades[0]["trade_id"] = None
    del trades[1]["trade_id"]
    kalshi = FakeKalshi(historical=[market(ticker, "40.00")], page_size=10)
    kalshi.give("historical", ticker, trades)
    kalshi.answers[ticker] = [history.Reply(200, {"trades": trades, "cursor": "4"}, cost=10.0), 404, 404, 404]
    listing, progress, _ = run(tmp_path, kalshi)  # the first read fails after its page; the read at the end is whole
    assert progress.failed == [] and progress.trades == 4 and progress.unreconciled == []
    assert landed_ids(tmp_path) == Counter({None: 4, f"{ticker}#0": 2, f"{ticker}#1": 2})  # nothing was invented
    assert progress.trades_without_id == 4  # lines written: the two trades, by each of the two reads
    warnings = [record.getMessage() for record in caplog.records if "have no trade_id" in record.getMessage()]
    assert warnings == [f"{ticker}: 2 of the trades written have no trade_id; every later read of the market writes "
                        f"them again, and a load keyed on trade_id cannot take those repeats out"] * 2  # once a read
    (_, told) = history.summary("KXNFLGAME", listing, progress)
    assert "4 lines were written for trades with no trade_id" in told and "cannot remove the repeats" in told


# ---------- stopping and starting (first review, point 6; second review, point 7) ----------

def test_a_restart_goes_on_from_the_market_after_the_last_one_that_landed(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(4)]
    kalshi = FakeKalshi(historical=[market(ticker, "20.00") for ticker in tickers[:2]] + [market(tickers[2], "40.00")],
                        live=[market(tickers[3], "20.00")])
    for ticker in tickers[:2]:
        kalshi.give("historical", ticker, trades_of(ticker, 2))
    kalshi.give("historical", tickers[2], trades_of(tickers[2], 4))  # two pages
    kalshi.give("live", tickers[3], trades_of(tickers[3], 2))
    page_one = history.Reply(200, {"trades": trades_of(tickers[2], 4)[:2], "cursor": "2"}, cost=10.0)
    kalshi.answers[tickers[2]] = [page_one, Crash("killed")]  # the job dies while reading the third market
    with pytest.raises(Crash):
        run(tmp_path, kalshi, part_bytes=1)  # a part lands after every page
    saved = saved_progress(tmp_path)
    assert (saved["finished"], saved["ticker"], saved["trades"], saved["complete"]) == (1, tickers[1], 4, False)
    listings, asked = len(kalshi.listings), len(kalshi.asked)
    listing, progress, _ = run(tmp_path, kalshi, part_bytes=1)
    assert len(kalshi.listings) == listings  # the list of markets saved by the first run is used again, not asked for
    assert kalshi.tickers_asked()[asked:] == [tickers[2], tickers[2], tickers[3]]  # from the third market's start
    assert progress.complete and (progress.markets_read, progress.trades) == (4, 10)
    counts = landed_ids(tmp_path)
    assert set(counts) == {f"{ticker}#{number}" for ticker in tickers for number in range(2)} | {
        f"{tickers[2]}#2", f"{tickers[2]}#3"}
    # the page of the third market that landed before the stop is in the stream twice; everything else once
    assert {trade_id for trade_id, count in counts.items() if count > 1} == {f"{tickers[2]}#2", f"{tickers[2]}#3"}
    again = run(tmp_path, kalshi, part_bytes=1)[1]  # a finished series is not read again
    assert again.complete and len(kalshi.asked) == asked + 3


def test_a_saved_list_made_for_other_arguments_is_refused(tmp_path):
    ticker = "KXNFLGAME-26SEP13AAABBB-AAA"
    kalshi = FakeKalshi(historical=[market(ticker, "10.00")])
    kalshi.give("historical", ticker, trades_of(ticker, 1))
    sink, _, client = job(tmp_path, kalshi)
    run(tmp_path, kalshi)
    with pytest.raises(history.StateUnusable, match="its list of markets was made for") as refused:
        history.pinned_listing(sink, "KXNFLGAME", SINCE + timedelta(days=30), None, client)
    assert "delete both" in str(refused.value) and f"/{history.STATE}/KXNFLGAME.markets" in str(refused.value)
    with pytest.raises(history.StateUnusable, match="its list of markets was made for"):
        history.pinned_listing(sink, "KXNFLGAME", SINCE, 3, client)


def test_progress_saved_for_another_list_of_markets_is_refused(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(2)]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    run(tmp_path, kalshi)
    asked = len(kalshi.asked)
    list_file, progress_file = state_file(tmp_path, "KXNFLGAME.markets"), state_file(tmp_path, "KXNFLGAME")
    listing = json.loads(list_file.read_text(encoding="utf-8"))
    progress_text = progress_file.read_text(encoding="utf-8")
    saved = json.loads(progress_text)
    assert {name: saved[name] for name in ("series", "since", "listed_at", "markets_in_list")} == {
        "series": "KXNFLGAME", "since": SINCE.isoformat(), "listed_at": listing["listed_at"], "markets_in_list": 2}
    for other_list in (dict(listing, listed_at="2026-12-01T00:00:00+00:00"),  # the list was made again
                       dict(listing, markets=listing["markets"][:1])):         # or is not as long
        list_file.write_text(json.dumps(other_list), encoding="utf-8")
        with pytest.raises(history.StateUnusable, match="its progress is for the list of markets") as refused:
            run(tmp_path, kalshi)
        message = str(refused.value)  # it says exactly what to delete
        assert f"delete both {tmp_path / 'landing'}/{history.STATE}/KXNFLGAME and " in message
        assert message.count(f"/{history.STATE}/KXNFLGAME.markets") == 1
    list_file.write_text(json.dumps(listing), encoding="utf-8")
    for other_progress in (json.dumps({"finished": 1, "complete": True}),  # from before progress named its list
                           json.dumps(dict(saved, surprise=1)), "[1, 2]", "not json", "",
                           json.dumps(dict(saved, finished=7)), json.dumps(dict(saved, failed=["KXNFLGAME-NOT-HERE"])),
                           json.dumps(dict(saved, trades="many")), json.dumps(dict(saved, failed_times={"T": "often"})),
                           json.dumps(dict(saved, unreconciled=[{"ticker": tickers[0]}]))):
        progress_file.write_text(other_progress, encoding="utf-8")
        with pytest.raises(history.StateUnusable, match="delete both"):
            run(tmp_path, kalshi)
    progress_file.write_text(progress_text, encoding="utf-8")
    assert run(tmp_path, kalshi)[1].complete and len(kalshi.asked) == asked  # the pair that belongs together goes on


GOOD_LIST = {"series": "KXNFLGAME", "since": SINCE.isoformat(), "limit_markets": None,
             "listed_at": "2026-12-08T00:00:00+00:00", "listed": 1, "no_volume": 0, "undated": 0, "malformed": 0,
             "markets": [["KXNFLGAME-26SEP13AAABBB-AAA", "historical", "10.00"]]}


@pytest.mark.parametrize("saved_list, why", [
    ("not json", "JSON"), ("", "JSON"), ("[1, 2]", "its list of markets is not a JSON object"),
    (json.dumps({name: value for name, value in GOOD_LIST.items() if name != "markets"}), "lacks markets"),
    (json.dumps({name: value for name, value in GOOD_LIST.items() if name != "listed_at"}), "lacks listed_at"),
    (json.dumps(dict(GOOD_LIST, markets="none")), "is not a list"),
    (json.dumps(dict(GOOD_LIST, markets=[["KXNFLGAME-26SEP13AAABBB-AAA", "elsewhere", "10.00"]])), "is not [ticker, "),
])
def test_a_saved_list_that_cannot_be_used_stops_its_series_and_no_other(tmp_path, caplog, saved_list, why):
    game, yards = "KXNFLGAME-26SEP13AAABBB-AAA", "KXNFLRSHYDS-26SEP13AAABBB-X"
    kalshi = FakeKalshi(historical=[market(game, "10.00"), market(yards, "10.00")])
    for ticker in (game, yards):
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    state_file(tmp_path, "KXNFLGAME.markets").parent.mkdir(parents=True)
    state_file(tmp_path, "KXNFLGAME.markets").write_text(saved_list, encoding="utf-8")
    assert run_job(tmp_path, kalshi, ["KXNFLGAME", "KXNFLRSHYDS"]) == 1  # no traceback, and exit 1
    (told,) = [record.getMessage() for record in caplog.records if "cannot be used" in record.getMessage()]
    assert told.startswith("KXNFLGAME: not read: the saved state of KXNFLGAME cannot be used: ") and why in told
    assert f"/{history.STATE}/KXNFLGAME and " in told and f"/{history.STATE}/KXNFLGAME.markets." in told
    assert kalshi.tickers_asked() == [yards] and landed_ids(tmp_path) == Counter([f"{yards}#0"])
    state_file(tmp_path, "KXNFLGAME.markets").write_text(json.dumps(GOOD_LIST), encoding="utf-8")
    assert run_job(tmp_path, kalshi, ["KXNFLGAME", "KXNFLRSHYDS"]) == 0  # a list that is one is used as it is
    assert kalshi.tickers_asked() == [yards, game]


def test_a_trial_reads_markets_spread_through_the_list(tmp_path):
    assert history.spread(list(range(10)), 4) == [0, 3, 6, 9]
    assert history.spread([1, 2], 5) == [1, 2] and history.spread([1, 2, 3], 1) == [1]
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(5)]
    kalshi = FakeKalshi(historical=[market(ticker, "10.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 1))
    listing, progress, _ = run(tmp_path, kalshi, limit=2)
    assert kalshi.tickers_asked() == [tickers[0], tickers[4]]
    assert listing["listed"] == 5 and progress.markets_read == 2  # the counts are still of the whole list


# ---------- the sink (second review, point 5) ----------

def test_the_sink_is_tried_for_as_long_as_kalshi_is(tmp_path):
    ticker = "KXNFLGAME-26SEP13AAABBB-AAA"
    clock = FakeClock()
    kalshi = FakeKalshi(historical=[market(ticker, "10.00")], clock=clock)
    kalshi.give("historical", ticker, trades_of(ticker, 1))
    # the read of the saved list fails twice, saving the list fails twice, and the part will not upload for 15 minutes
    sink = FlakySink(tmp_path / "landing", get_text=2, put_text=2, put=history.MAX_ATTEMPTS - 1)
    listing, progress, _ = run(tmp_path, kalshi, sink=sink)
    assert clock.long_waits() == [5.0, 10.0] * 2 + QUARTER_OF_AN_HOUR
    assert progress.complete and landed_ids(tmp_path) == Counter([f"{ticker}#0"])
    assert saved_progress(tmp_path)["complete"] and state_file(tmp_path, "KXNFLGAME.markets").exists()


def test_a_part_that_cannot_land_ends_the_run_and_is_not_one_market_s_failure(tmp_path):
    tickers = [f"KXNFLGAME-26SEP13AAABBB-T{number}" for number in range(2)]
    kalshi = FakeKalshi(historical=[market(ticker, "20.00") for ticker in tickers])
    for ticker in tickers:
        kalshi.give("historical", ticker, trades_of(ticker, 2))
    dead = FlakySink(tmp_path / "landing", put=10 ** 9)
    with pytest.raises(history.SinkFailed, match="the upload of .* failed 12 times: OSError"):
        run(tmp_path, kalshi, part_bytes=1, sink=dead)  # a part is due after the first page
    assert kalshi.tickers_asked() == tickers[:1]  # the run ended there; it did not call the market failed and go on
    assert not state_file(tmp_path, "KXNFLGAME").exists()  # and saved nothing past the lost part
    listing, progress, _ = run(tmp_path, kalshi)  # the sink is back: read from the start
    assert progress.complete and progress.failed == []
    assert landed_ids(tmp_path) == Counter(f"{ticker}#{number}" for ticker in tickers for number in range(2))


def test_a_part_lands_with_the_period_its_trades_cover(tmp_path):
    clock = FakeClock()
    sink = history.PatientSink(FlakySink(tmp_path / "landing", put=2), clock.sleep)
    landing = history.Landing(PartWriter(history.STREAM, sink, 3600, tmp_dir=str(tmp_path)))
    landing.write(trade("a", "KXNFLGAME-X", 5), "now")
    landing.write(trade("b", "KXNFLGAME-X", 3), "now")
    manifest = landing.land()
    assert clock.slept == [5.0, 10.0] and manifest["events"] == 2  # the upload failed twice and was tried again
    assert manifest["first_event_us"] == created_us(trade("b", "KXNFLGAME-X", 3))
    assert manifest["last_event_us"] == created_us(trade("a", "KXNFLGAME-X", 5))
    assert [line["trade_id"] for line in landed(tmp_path)] == ["a", "b"]
    assert landing.land() is None  # nothing open: nothing to land


def test_the_time_estimate_counts_a_call_a_market_and_one_a_page(tmp_path):
    one_live_market = [["T", "live", "400000.00"]]  # 2,000 trades at 200 contracts each: two pages and the first call
    assert history.hours_left(one_live_market, 200.0) == pytest.approx(3 * (1.0 + history.REPLY_SECONDS) / 3600)
    one_call = [["T", "historical", "0.00"]]
    assert history.hours_left(one_call, 200.0) == pytest.approx((0.25 + history.REPLY_SECONDS) / 3600)
