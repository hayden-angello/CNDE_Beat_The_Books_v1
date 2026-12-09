"""The live capture service, run against stand-in Bluesky and Kalshi streams into a local folder."""
import asyncio
import threading

import pandas as pd
import pytest
import gzip
import json
import time
from collections import Counter
from datetime import datetime, timezone

from ingest import kalshi_backfill
from stream import bluesky, kalshi, kalshi_trades
from stream.service import DEFAULT_SERIES, Capture, collections_from
from stream.sink import LocalSink, PartWriter


def post(time_us, rkey, text, op="create"):
    commit = {"rev": "x", "operation": op, "collection": "app.bsky.feed.post", "rkey": rkey}
    if op == "create":
        commit["record"] = {"$type": "app.bsky.feed.post", "text": text, "createdAt": "2026-11-17T01:00:00Z",
                            "langs": ["en"]}
    return json.dumps({"did": "did:plc:abc", "time_us": time_us, "kind": "commit", "commit": commit})


def like(time_us):
    return json.dumps({"did": "did:plc:xyz", "time_us": time_us, "kind": "commit",
                       "commit": {"operation": "create", "collection": "app.bsky.feed.like", "rkey": "l1",
                                  "record": {"subject": {"uri": "at://ravens"}}}})


EVENTS = [post(1_000_000, "a", "Ravens fans are not happy tonight"), like(1_000_100),
          post(1_000_200, "b", "making dinner"), post(1_000_300, "c", "billsmafia forever"),
          post(1_000_400, "a", "", op="delete"), post(1_000_500, "d", "Chargers and RAVENS, what a game")]


class FakeSocket:
    def __init__(self, messages, stop):
        self.messages, self.stop = messages, stop

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for message in self.messages:
            yield message
            await asyncio.sleep(0)
        await asyncio.sleep(0.3)
        self.stop.set()


def fake_kalshi(path, params=None):
    if path == "/markets/trades":
        return {"trades": [], "cursor": ""}                  # a quiet tape; Tape below serves trades
    if params.get("status") == "settled":
        return {"markets": [], "cursor": ""}                 # nothing has settled; the settlement tests serve their own
    market = {"ticker": f"{params['series_ticker']}-1", "status": "active", "yes_bid_dollars": "0.4100",
              "yes_ask_dollars": "0.4400", "no_bid_dollars": "0.5600", "no_ask_dollars": "0.5900",
              "volume_fp": "120.00", "open_interest_fp": "80.00", "title": "long text"}
    return {"markets": [market], "cursor": ""}


def trade(trade_id, created_s, ticker="KXNFLGAME-26DEC07BUFKC-BUF"):
    created = datetime.fromtimestamp(created_s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"trade_id": trade_id, "ticker": ticker, "created_time": created, "yes_price_dollars": "0.4100",
            "no_price_dollars": "0.5900", "count_fp": "10.00", "taker_side": "yes", "taker_book_side": "bid",
            "taker_outcome_side": "yes", "is_block_trade": False}


class Tape:
    """Kalshi's trade tape over a fixed list of trades: by window, newest first, two trades to a page."""

    def __init__(self, trades, failures=0):
        self.trades, self.failures = trades, failures
        self.asked, self.pages, self.served = [], 0, Counter()  # windows asked for, pages, times each trade was served

    def __call__(self, path, params=None):
        if path != "/markets/trades":
            return fake_kalshi(path, params)
        if not params.get("cursor"):
            self.asked.append((params["min_ts"], params["max_ts"]))
        if self.failures:
            self.failures -= 1
            raise RuntimeError("rate limited on /markets/trades")
        self.pages += 1
        inside = sorted((t for t in self.trades
                         if params["min_ts"] <= kalshi_trades.created_us(t) / 1e6 <= params["max_ts"]),
                        key=kalshi_trades.created_us, reverse=True)
        start = int(params.get("cursor") or 0)
        page = inside[start:start + 2]
        self.served.update(t["trade_id"] for t in page)
        return {"trades": page, "cursor": str(start + 2) if start + 2 < len(inside) else ""}


def read_parts(root, source):
    lines = []
    for path in sorted((root / source).rglob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            lines += [json.loads(line) for line in handle]
    return lines


def test_nfl_filter_keeps_team_posts_and_every_deletion():
    kept = [bluesky.nfl_record(event) for event in EVENTS]
    assert [k is not None for k in kept] == [True, False, False, False, True, True]
    first, deletion, last = (json.loads(k) for k in kept if k)
    assert first["teams"] == ["BAL"] and first["rkey"] == "a" and first["text"].startswith("Ravens")
    assert deletion == {"time_us": 1_000_400, "did": "did:plc:abc", "rkey": "a", "operation": "delete"}
    assert sorted(last["teams"]) == ["BAL", "LAC"]             # any case, whole words; "billsmafia" is not a team


def test_subscribe_url_and_collections_setting():
    assert bluesky.url("h", [], None) == "wss://h/subscribe"
    assert bluesky.url("h", ["app.bsky.feed.post"], 42) == "wss://h/subscribe?wantedCollections=app.bsky.feed.post&cursor=42"
    assert collections_from("all") == [] and collections_from("a, b") == ["a", "b"]


def test_parts_are_gzip_with_a_manifest_per_part(tmp_path):
    writer = PartWriter("demo", LocalSink(tmp_path), part_seconds=3600, tmp_dir=str(tmp_path))
    assert writer.close_part() is None                         # an empty part is never written
    writer.write('{"a":1}', 5)
    writer.write('{"a":2}', 9)
    manifest = writer.upload(writer.close_part())
    assert manifest["events"] == 2 and manifest["raw_bytes"] == 16 and manifest["first_event_us"] == 5
    assert manifest["last_event_us"] == 9 and sum(m["events"] for m in manifest["minutes"]) == 2
    assert read_parts(tmp_path, "demo") == [{"a": 1}, {"a": 2}]
    manifests = list((tmp_path / "_manifests" / "demo").rglob("*.json"))
    assert len(manifests) == 1 and json.loads(manifests[0].read_text())["key"] == manifest["key"]


def test_service_lands_both_streams_and_saves_its_position(tmp_path):
    async def run():
        capture = Capture(str(tmp_path), ["KXNFLGAME"], [], part_seconds=3600, interval=0.05,
                          connect=lambda url, **kw: FakeSocket(EVENTS, capture.stop), fetch=fake_kalshi, hosts=["h"])
        await capture.run()
        return capture

    capture = asyncio.run(run())
    assert len(read_parts(tmp_path, "bluesky")) == len(EVENTS)  # the whole stream, untouched
    assert [r["rkey"] for r in read_parts(tmp_path, "bluesky_nfl")] == ["a", "a", "d"]
    quotes = read_parts(tmp_path, "kalshi_quotes")
    assert len(quotes) >= 2 and quotes[0]["yes_bid"] == 0.41 and quotes[0]["volume"] == 120.0
    assert "title" not in quotes[0]                             # quotes stay slim
    assert len(read_parts(tmp_path, "kalshi_market_details")) == 1   # details once per market per hour
    assert (tmp_path / bluesky.CURSOR_KEY).read_text() == "1000500"
    assert capture.status()["parts_waiting_to_upload"] == 0


def test_a_restart_resumes_a_little_before_the_saved_position(tmp_path):
    LocalSink(tmp_path).put_text(bluesky.CURSOR_KEY, "9000000")
    seen = []

    async def run():
        capture = Capture(str(tmp_path), [], [], 3600, 1, fetch=fake_kalshi, hosts=["h"],
                          connect=lambda url, **kw: (seen.append(url), FakeSocket([], capture.stop))[1])
        await capture.run()

    asyncio.run(run())
    assert seen == [f"wss://h/subscribe?cursor={9_000_000 - bluesky.REWIND_US}"]


def test_a_failed_upload_is_kept_and_retried(tmp_path):
    class FlakySink(LocalSink):
        failures = 1

        def put(self, local_path, key):
            if self.failures:
                self.failures -= 1
                raise OSError("network down")
            super().put(local_path, key)

    async def run():
        capture = Capture(str(tmp_path), [], [], 3600, 1, bluesky_on=False)
        capture.sink = FlakySink(tmp_path)
        writer = PartWriter("bluesky", capture.sink, 3600, tmp_dir=str(tmp_path))
        capture.writers = {"bluesky": writer}
        writer.write('{"x":1}', 1)
        await capture.flush(everything=True)
        assert len(capture.pending) == 1                         # kept, not dropped
        await capture.flush()
        assert capture.pending == []

    asyncio.run(run())
    assert read_parts(tmp_path, "bluesky") == [{"x": 1}]


class FailingSink(LocalSink):
    """A local folder that fails on demand: a part whose key is in `failing_keys` fails every time it is put, and
    the next `position_failures` saves under _state/ fail. Records the key of every part that was put."""

    def __init__(self, root):
        super().__init__(root)
        self.failing_keys, self.position_failures, self.put_keys = set(), 0, []

    def put(self, local_path, key):
        if key in self.failing_keys:
            raise OSError(f"network down putting {key}")
        self.put_keys.append(key)
        super().put(local_path, key)

    def put_text(self, key, text):
        if key.startswith("_state/") and self.position_failures:
            self.position_failures -= 1
            raise OSError(f"network down saving {key}")
        super().put_text(key, text)


def capture_into(sink, tmp_path, sources):
    """A capture with no readers, whose streams write into this sink."""
    capture = Capture(str(tmp_path), [], [], 3600, 1, bluesky_on=False, trades_on=False)
    capture.sink = sink
    capture.writers = {name: PartWriter(name, sink, 3600, tmp_dir=str(tmp_path)) for name in sources}
    return capture


def test_a_failed_position_save_never_stops_a_flush_and_is_retried(tmp_path):
    sink = FailingSink(tmp_path)
    sink.position_failures = 1

    async def run():
        capture = capture_into(sink, tmp_path, ["bluesky"])
        capture.writers["bluesky"].write('{"x":1}', 7)
        await capture.flush(everything=True)                    # the part lands; saving the position fails
        assert capture.pending == [] and sink.get_text(bluesky.CURSOR_KEY) is None
        await capture.flush()

    asyncio.run(run())
    assert len(sink.put_keys) == 1                              # landed once, never uploaded again
    assert sink.get_text(bluesky.CURSOR_KEY) == "7"             # saved on the next flush


def test_a_stream_lands_in_order_and_its_position_waits_for_a_failed_part(tmp_path):
    sink = FailingSink(tmp_path)

    async def run():
        capture = capture_into(sink, tmp_path, ["bluesky", "kalshi_quotes"])
        bluesky_writer, quotes_writer = capture.writers["bluesky"], capture.writers["kalshi_quotes"]
        bluesky_writer.write('{"x":1}', 1)
        first = bluesky_writer.close_part()
        bluesky_writer.write('{"x":2}', 2)
        second = bluesky_writer.close_part()
        capture.pending += [(bluesky_writer, first), (bluesky_writer, second)]
        quotes_writer.write('{"q":1}', 3)
        sink.failing_keys.add(first["key"])
        await capture.flush(everything=True)
        assert [part for _, part in capture.pending] == [first, second]  # the second was not tried
        assert second["key"] not in sink.put_keys and sink.get_text(bluesky.CURSOR_KEY) is None
        assert read_parts(tmp_path, "kalshi_quotes") == [{"q": 1}]     # the other stream still landed
        sink.failing_keys.clear()
        await capture.flush()
        assert capture.pending == []
        return first, second

    first, second = asyncio.run(run())
    assert sink.put_keys.index(first["key"]) < sink.put_keys.index(second["key"])
    assert sink.get_text(bluesky.CURSOR_KEY) == "2"
    assert read_parts(tmp_path, "bluesky") == [{"x": 1}, {"x": 2}]


def test_the_last_flush_lands_the_parts_behind_a_failed_one_and_holds_the_position(tmp_path):
    sink = FailingSink(tmp_path)

    async def run():
        capture = capture_into(sink, tmp_path, ["bluesky", "kalshi_quotes"])
        quotes_writer, bluesky_writer = capture.writers["kalshi_quotes"], capture.writers["bluesky"]
        quotes_writer.write('{"q":1}', 1)
        stuck_quotes = quotes_writer.close_part()
        bluesky_writer.write('{"x":1}', 5)
        stuck_posts = bluesky_writer.close_part()
        capture.pending += [(quotes_writer, stuck_quotes), (bluesky_writer, stuck_posts)]
        sink.failing_keys.update({stuck_quotes["key"], stuck_posts["key"]})
        quotes_writer.write('{"q":2}', 2)                       # the open parts at shutdown
        bluesky_writer.write('{"x":2}', 6)
        await capture.last_flush()
        return capture, stuck_quotes, stuck_posts

    capture, stuck_quotes, stuck_posts = asyncio.run(run())
    assert [part for _, part in capture.pending] == [stuck_quotes, stuck_posts]
    assert read_parts(tmp_path, "kalshi_quotes") == [{"q": 2}]  # quotes cannot be read again, so they land
    assert read_parts(tmp_path, "bluesky") == [{"x": 2}]
    assert sink.get_text(bluesky.CURSOR_KEY) is None            # a restart reads from before the failed part


def test_the_final_flush_lands_every_stream_when_saving_a_position_fails(tmp_path):
    sink = FailingSink(tmp_path)
    sink.position_failures = 100
    sources = ["bluesky", "kalshi_quotes", "kalshi_market_details", "kalshi_trades"]

    async def run():
        capture = capture_into(sink, tmp_path, sources)
        for number, writer in enumerate(capture.writers.values()):
            writer.write('{"n":%d}' % number, number + 1)
        await capture.flush(everything=True)
        return capture

    capture = asyncio.run(run())
    assert capture.pending == []
    assert [read_parts(tmp_path, name) for name in sources] == [[{"n": number}] for number in range(len(sources))]
    assert sink.get_text(bluesky.CURSOR_KEY) is None and sink.get_text(kalshi_trades.POSITION_KEY) is None


def test_live_series_cover_every_backfilled_series_once():
    """fact_live_quote joins live quotes to the backfilled markets, so the capture must keep polling every series
    the backfill lists (the ones the model prices), and poll each series only once."""
    assert set(kalshi_backfill.SERIES) <= set(DEFAULT_SERIES)
    assert len(DEFAULT_SERIES) == len(set(DEFAULT_SERIES))


def test_kalshi_quote_keeps_prices_as_numbers():
    line = json.loads(kalshi.quote_line(fake_kalshi("/markets", {"series_ticker": "S"})["markets"][0], "S", "t"))
    assert line["yes_ask"] == 0.44 and line["open_interest"] == 80.0 and line["last_price"] is None


def test_profile_reads_rates_from_manifests_alone(tmp_path):
    from stream.profile import manifests, profile

    writer = PartWriter("bluesky", LocalSink(tmp_path), part_seconds=3600, tmp_dir=str(tmp_path))
    for i in range(120):
        writer.write('{"x":%d}' % i, i)
    writer.upload(writer.close_part())
    result = profile(manifests(str(tmp_path)))["bluesky"]
    assert result["events"] == 120 and result["parts"] == 1 and result["minutes_covered"] >= 1
    assert result["peak_events_per_second"] == pytest.approx(120 / 60 / result["minutes_covered"], rel=1) 


def test_landed_parts_load_once_and_build_the_stream_facts(tmp_path):
    from warehouse import stream_load
    from warehouse.engine import Warehouse

    now, landing = int(time.time()), tmp_path / "landing"
    LocalSink(landing).put_text(kalshi_trades.POSITION_KEY, str((now - 5) * 1_000_000))
    tape = Tape([trade("a", now - 4.5), trade("b", now - 3.5, ticker="KXBTC15M-26DEC031745-45")])

    async def run():
        capture = Capture(str(landing), ["KXNFLGAME"], [], part_seconds=3600, interval=0.05, trades_interval=0.05,
                          connect=lambda url, **kw: FakeSocket(EVENTS, capture.stop), fetch=tape, hosts=["h"])
        await capture.run()

    asyncio.run(run())
    again = landing / "kalshi_trades" / "dt=2026-12-04" / "hr=00" / "kalshi_trades-again.jsonl.gz"
    again.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(again, "wt", encoding="utf-8") as handle:     # trade "a" lands again, as around a restart
        handle.write(kalshi_trades.trade_line(trade("a", now - 4.5), "2026-12-04T00:00:01+00:00") + "\n")
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    first = stream_load.load(wh, str(landing))
    assert first["stream_bluesky_nfl"] == 3 and first["stream_kalshi_quotes"] >= 2
    assert first["stream_kalshi_trades"] == 3 and first["stream_kalshi_market_details"] >= 1
    assert stream_load.load(wh, str(landing)) == {"stream_bluesky_nfl": 0, "stream_kalshi_quotes": 0,
                                                  "stream_kalshi_trades": 0, "stream_kalshi_market_details": 0}
    for statement in ("CREATE SCHEMA IF NOT EXISTS stg", "CREATE SCHEMA IF NOT EXISTS mart",
                      "CREATE TABLE mart.dim_team AS SELECT * FROM (VALUES (1, 'BAL', 'BAL'), (2, 'LAC', 'LAC')) "
                      "t(team_key, team_abbr, franchise_abbr)",
                      "CREATE TABLE mart.dim_market (market_key INT, ticker VARCHAR, game_key INT, family VARCHAR, "
                      "side_team VARCHAR)",
                      "CREATE TABLE mart.dim_game (game_key INT, game_id VARCHAR, kickoff_utc TIMESTAMP)"):
        wh.conn.execute(statement)
    from warehouse import SQL_DIR
    for name in ("staging/02_stream.sql", "staging/03_stream_trades.sql", "mart/16_fact_team_buzz.sql",
                 "mart/17_fact_live_quote.sql"):
        wh.run((SQL_DIR / name).read_text(encoding="utf-8"))
    posts = wh.query("SELECT rkey, teams FROM stg.bluesky_nfl_posts")
    assert posts["rkey"].tolist() == ["d"]                     # post "a" was deleted after it was made
    buzz = wh.query("SELECT team_abbr, posts FROM mart.fact_team_buzz ORDER BY team_abbr")
    assert buzz.to_dict("list") == {"team_abbr": ["BAL", "LAC"], "posts": [1, 1]}
    quotes = wh.query("SELECT market_key, mid, spread FROM mart.fact_live_quote")
    assert (quotes["market_key"] == -1).all() and quotes["mid"].iloc[0] == pytest.approx(0.425)
    from warehouse import queries
    rate = queries.run(wh, "stream_throughput")
    assert set(rate["stream"]) == {"bluesky_nfl", "kalshi_quotes"} and (rate["peak_per_second"] > 0).all()
    assert queries.run(wh, "buzz_vs_price").empty                     # no game-winner market in this stand-in
    trades = wh.query("SELECT trade_id, series, is_nfl FROM stg.kalshi_trades ORDER BY trade_id")
    assert trades.to_dict("list") == {"trade_id": ["a", "b"], "series": ["KXNFLGAME", "KXBTC15M"],
                                      "is_nfl": [True, False]}       # "a" landed twice and is kept once
    flow = queries.run(wh, "kalshi_trade_flow")
    assert flow["trades"].sum() == 2 and flow["nfl_trades"].sum() == 1 and (flow["peak_trades_per_second"] > 0).all()
    wh.close()


def write_part(landing, stream, lines):
    path = landing / stream / "dt=2026-12-06" / "hr=15" / f"{stream}-1.jsonl.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(line) for line in lines) + "\n")


def test_markets_only_the_capture_saw_join_dim_market_and_their_quotes(tmp_path):
    """dim_market lists the backfilled series; markets only the live capture has seen are added after them,
    matched to their game by the event code, so every live quote has a market_key (issue #29)."""
    from warehouse import SQL_DIR, stream_load
    from warehouse.engine import Warehouse

    def details(ticker, series, received="2026-12-06T15:00:00+00:00", status="active", **fields):
        market = {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "title": "t", "status": status,
                  "result": "", "strike_type": "greater", "open_time": "2026-11-30T15:00:00Z",
                  "close_time": "2026-12-20T15:00:00Z", "volume_fp": "250.00", "rules_primary": "long text",
                  **fields}
        return {"received_at": received, "series": series, "market": market}

    landing = tmp_path / "landing"
    backfilled, spread = "KXNFLGAME-26DEC06NYJMIA-NYJ", "KXNFLSPREAD-26DEC06NYJMIA-MIA3"
    jax_la, touchdown, unknown = "KXNFLGAME-26DEC06JACLAR-LAR", "KXNFLTD-26DEC06NYJMIA-NYJGWILSON17-1", "KXNFLX-ODD-1"
    write_part(landing, "kalshi_market_details", [
        details(backfilled, "KXNFLGAME"), details(spread, "KXNFLSPREAD", floor_strike=3.5),
        details(spread, "KXNFLSPREAD", received="2026-12-06T16:00:00+00:00", status="closed", floor_strike=3.5),
        details(jax_la, "KXNFLGAME"), details(touchdown, "KXNFLTD"), details(unknown, "KXNFLX")])
    write_part(landing, "kalshi_quotes", [
        {"received_at": "2026-12-06T15:00:00+00:00", "series": "S", "ticker": t, "status": "active",
         "yes_bid": 0.40, "yes_ask": 0.44, "volume": 10.0} for t in (backfilled, spread, jax_la, touchdown)])
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    assert stream_load.load(wh, str(landing))["stream_kalshi_market_details"] == 6
    for statement in (
            "CREATE SCHEMA IF NOT EXISTS stg", "CREATE SCHEMA IF NOT EXISTS mart",
            "CREATE TABLE mart.dim_team AS SELECT * FROM (VALUES (1, 'NYJ'), (2, 'MIA'), (3, 'JAX'), (4, 'LA')) "
            "t(team_key, team_abbr)",
            "CREATE TABLE mart.dim_game AS SELECT * FROM (VALUES "
            "(7, '2026_14_NYJ_MIA', TIMESTAMP '2026-12-06 18:00:00', 20261206, 'MIA', 'NYJ'), "
            "(8, '2026_14_JAX_LA', TIMESTAMP '2026-12-06 21:05:00', 20261206, 'LA', 'JAX')) "
            "t(game_key, game_id, kickoff_utc, date_key, home_team, away_team)",
            "CREATE TABLE mart.dim_market AS SELECT 1 AS market_key, 'KXNFLGAME-26DEC06NYJMIA-NYJ' AS ticker, "
            "'KXNFLGAME-26DEC06NYJMIA' AS event_ticker, 'KXNFLGAME' AS series, 'game_winner' AS family, "
            "'live' AS tier, CAST(NULL AS DOUBLE) AS threshold, 'structured' AS strike_type, 7 AS game_key, "
            "'2026_14_NYJ_MIA' AS game_id, CAST(NULL AS VARCHAR) AS gsis_id, CAST(NULL AS VARCHAR) AS player_name, "
            "'NYJ' AS side_team, CAST(NULL AS VARCHAR) AS match_method, TIMESTAMP '2026-11-30 15:00:00' AS open_utc, "
            "TIMESTAMP '2026-12-20 15:00:00' AS close_utc, TRUE AS opened_before_kickoff, "
            "CAST(NULL AS VARCHAR) AS result, CAST(NULL AS DOUBLE) AS outcome, 100.0 AS lifetime_volume, "
            "'backfill' AS source"):
        wh.conn.execute(statement)
    for name in ("staging/02_stream.sql", "staging/04_kalshi_live_markets.sql", "mart/05b_dim_market_live.sql",
                 "mart/17_fact_live_quote.sql"):
        wh.run((SQL_DIR / name).read_text(encoding="utf-8"))
    markets = wh.query("SELECT * FROM mart.dim_market ORDER BY market_key").set_index("ticker")
    assert markets.index.tolist() == [backfilled, jax_la, spread, touchdown, unknown]   # new keys follow, by ticker
    assert markets["market_key"].tolist() == [1, 2, 3, 4, 5] and markets.loc[backfilled, "source"] == "backfill"
    assert markets.loc[spread, ["family", "game_key", "threshold", "source"]].tolist() == ["spread", 7, 3.5,
                                                                                         "live_capture"]
    assert markets.loc[jax_la, ["game_key", "side_team"]].tolist() == [8, "LA"]          # Kalshi spells JAC and LAR
    assert markets.loc[touchdown, "family"] == "td" and markets.loc[touchdown, "game_key"] == 7
    assert pd.isna(markets.loc[unknown, "game_key"])                                    # kept, with no game
    assert wh.scalar("SELECT status FROM stg.kalshi_live_markets WHERE ticker = 'KXNFLSPREAD-26DEC06NYJMIA-MIA3'") \
        == "closed"                                                                      # the latest details win
    quotes = wh.query("SELECT ticker, market_key, minutes_to_kickoff FROM mart.fact_live_quote").set_index("ticker")
    assert (quotes["market_key"] != -1).all() and quotes.loc[spread, "minutes_to_kickoff"] == 180
    wh.close()


def test_kept_posts_carry_a_sentiment_score():
    from stream.bluesky import nfl_record

    line = json.dumps({"did": "d", "time_us": 1, "kind": "commit", "commit": {
        "operation": "create", "collection": "app.bsky.feed.post", "rkey": "r",
        "record": {"text": "The Bears are great, what a win", "createdAt": "2026-11-17T00:00:00Z"}}})
    record = json.loads(nfl_record(line))
    assert record["teams"] == ["CHI"] and record["sentiment"] > 0.5


class SocketThatWillNotClose(FakeSocket):
    """A server that never answers the WebSocket close handshake."""

    async def __aexit__(self, *exc):
        await asyncio.sleep(30)
        return False


def test_a_post_with_no_language_set_is_kept_by_the_load(tmp_path):
    """A client may leave langs out. The capture then writes "langs": null, and the load must keep the row:
    Snowflake's COPY skipped every such post until December 4 (sql/snowflake/stream_ingest.sql)."""
    from warehouse import stream_load
    from warehouse.engine import Warehouse

    message = json.loads(post(1_000_000, "n", "Ravens by a touchdown"))
    del message["commit"]["record"]["langs"]
    no_language = bluesky.nfl_record(json.dumps(message))
    assert json.loads(no_language)["langs"] is None
    part = tmp_path / "landing" / "bluesky_nfl" / "dt=2026-12-04" / "hr=00" / "bluesky_nfl-20261204T000000-0000.jsonl.gz"
    part.parent.mkdir(parents=True)
    with gzip.open(part, "wt", encoding="utf-8") as handle:
        handle.write(no_language + "\n" + bluesky.nfl_record(post(1_000_100, "m", "Chargers and RAVENS, what a game")) + "\n")
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    assert stream_load.load(wh, str(tmp_path / "landing"))["stream_bluesky_nfl"] == 2
    assert wh.query("SELECT rkey FROM raw.stream_bluesky_nfl WHERE langs IS NULL")["rkey"].tolist() == ["n"]


def test_a_stop_uploads_the_open_parts_even_when_the_socket_will_not_close(tmp_path, monkeypatch):
    monkeypatch.setattr("stream.service.SHUTDOWN_WAIT_SECONDS", 0.2)
    connect_settings = {}

    async def run():
        capture = Capture(str(tmp_path), ["KXNFLGAME"], [], part_seconds=3600, interval=0.05, fetch=fake_kalshi,
                          hosts=["h"], connect=lambda url, **kw: (connect_settings.update(kw),
                                                                   SocketThatWillNotClose(EVENTS, capture.stop))[1])
        await asyncio.wait_for(capture.run(), timeout=5)  # before the fix it waited out the socket's 30 s

    asyncio.run(run())
    assert len(read_parts(tmp_path, "bluesky")) == len(EVENTS)  # the open parts were still uploaded
    assert read_parts(tmp_path, "kalshi_quotes")
    assert connect_settings["close_timeout"] <= 2  # and a real socket gets little time to close


def test_kalshi_poll_stops_between_series():
    asked = []

    async def run():
        stop, loop = asyncio.Event(), asyncio.get_running_loop()

        def fetch(path, params=None):  # runs in a worker thread, as in the service
            asked.append(params["series_ticker"])
            # the stop arrives while the first series is being read; wait until the loop has really set it,
            # or the check can run before the callback does and the test fails about one run in three
            stopped = threading.Event()
            loop.call_soon_threadsafe(lambda: (stop.set(), stopped.set()))
            stopped.wait(2)
            return {"markets": [], "cursor": ""}

        await kalshi.poll(None, None, ["A", "B", "C"], 15, stop, fetch=fetch)

    asyncio.run(run())
    assert asked == ["A"]


def settlements_for_a_moment(tmp_path, fetch, seconds=0.3):
    """Run the settled-market loop against a stand-in API, asking every 50 ms; return the lines it landed."""
    sink = LocalSink(tmp_path)

    async def run():
        stop = asyncio.Event()
        writer = PartWriter("kalshi_market_details", sink, 3600, tmp_dir=str(tmp_path))
        task = asyncio.ensure_future(
            kalshi.follow_settlements(writer, ["KXNFLGAME"], stop, fetch=fetch, every=0.05, pause=0))
        await asyncio.sleep(seconds)
        stop.set()
        await asyncio.wait_for(task, timeout=5)
        part = writer.close_part()
        if part:
            writer.upload(part)

    asyncio.run(run())
    return read_parts(tmp_path, "kalshi_market_details")


def test_settled_markets_reads_every_page_and_asks_only_for_settled_ones():
    pages = {None: {"markets": [{"ticker": "A"}], "cursor": "next"}, "next": {"markets": [{"ticker": "B"}], "cursor": ""}}
    asked = []

    def fetch(path, params=None):
        asked.append((path, params["series_ticker"], params["status"], params["min_settled_ts"], params.get("cursor")))
        return pages[params.get("cursor")]

    assert [market["ticker"] for market in kalshi.settled_markets("KXNFLTD", 100, fetch)] == ["A", "B"]
    assert asked == [("/markets", "KXNFLTD", "settled", 100, None), ("/markets", "KXNFLTD", "settled", 100, "next")]


def test_a_settled_market_is_written_once_with_its_result(tmp_path):
    asks = []

    def fetch(path, params=None):
        asks.append(dict(params))
        settled = [{"ticker": "KXNFLGAME-1-BUF", "status": "finalized", "result": "yes", "title": "Buffalo wins"}]
        if len(asks) > 1:                                    # by the second ask the other market has settled too
            settled.append({"ticker": "KXNFLGAME-1-KC", "status": "finalized", "result": "no", "title": "Kansas City wins"})
        return {"markets": settled, "cursor": ""}

    lines = settlements_for_a_moment(tmp_path, fetch)
    assert len(asks) >= 3                                    # asked again and again, and still one line per market
    assert [(line["market"]["ticker"], line["market"]["result"]) for line in lines] == [
        ("KXNFLGAME-1-BUF", "yes"), ("KXNFLGAME-1-KC", "no")]
    assert all(line["series"] == "KXNFLGAME" and line["received_at"] for line in lines)
    assert lines[0]["market"]["title"] == "Buffalo wins"     # the whole market object, as in the poll's details line
    # The first ask after a start reaches back over the whole lookback; later ones only a little before the last.
    now = time.time()
    assert asks[0]["min_settled_ts"] == pytest.approx(now - kalshi.SETTLED_LOOKBACK_SECONDS, abs=60)
    assert asks[1]["min_settled_ts"] == pytest.approx(now - kalshi.SETTLED_OVERLAP_SECONDS, abs=60)


def test_a_failed_ask_for_settled_markets_is_repeated_from_the_same_point(tmp_path):
    asks = []

    def fetch(path, params=None):
        asks.append(params["min_settled_ts"])
        if len(asks) == 1:
            raise RuntimeError("rate limited on /markets")
        return {"markets": [{"ticker": "KXNFLGAME-1-BUF", "status": "finalized", "result": "yes"}], "cursor": ""}

    lines = settlements_for_a_moment(tmp_path, fetch)
    assert [line["market"]["result"] for line in lines] == ["yes"]       # the result was still read
    assert asks[1] == pytest.approx(asks[0], abs=5)                      # the full lookback again, not the short overlap


def test_a_settled_line_gives_the_market_its_result_in_the_live_market_view(tmp_path):
    """The settled line is a market's newest details line, so the view's one row per market carries the result."""
    from warehouse import SQL_DIR, stream_load
    from warehouse.engine import Warehouse

    def details(received, status, result):
        market = {"ticker": "KXNFLSPREAD-26DEC06NYJMIA-MIA3", "event_ticker": "KXNFLSPREAD-26DEC06NYJMIA",
                  "title": "Miami wins by over 3.5 points?", "status": status, "result": result,
                  "strike_type": "greater", "floor_strike": 3.5, "open_time": "2026-11-30T15:00:00Z",
                  "close_time": "2026-12-06T21:10:00Z", "volume_fp": "250.00", "settlement_ts": "2026-12-06T21:12:00Z"}
        return {"received_at": received, "series": "KXNFLSPREAD", "market": market}

    landing = tmp_path / "landing"
    write_part(landing, "kalshi_market_details", [details("2026-12-06T15:00:00+00:00", "active", ""),
                                                  details("2026-12-06T22:00:00+00:00", "finalized", "yes")])
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    assert stream_load.load(wh, str(landing))["stream_kalshi_market_details"] == 2
    wh.run("CREATE SCHEMA IF NOT EXISTS stg")
    wh.run((SQL_DIR / "staging" / "04_kalshi_live_markets.sql").read_text(encoding="utf-8"))
    market = wh.query("SELECT status, result, title FROM stg.kalshi_live_markets").iloc[0]
    assert (market["status"], market["result"], market["title"]) == ("finalized", "yes", "Miami wins by over 3.5 points?")
    wh.close()


def follow_for_a_moment(tmp_path, tape, position_s, seconds=0.4):
    """Run the trade reader against a stand-in tape, starting from a saved position; return what it landed."""
    sink = LocalSink(tmp_path)
    sink.put_text(kalshi_trades.POSITION_KEY, str(int(position_s * 1_000_000)))

    async def run():
        stop = asyncio.Event()
        writer = PartWriter("kalshi_trades", sink, 3600, tmp_dir=str(tmp_path))
        task = asyncio.ensure_future(kalshi_trades.follow(writer, sink, stop, interval=0.02, fetch=tape))
        await asyncio.sleep(seconds)
        stop.set()
        await asyncio.wait_for(task, timeout=5)
        part = writer.close_part()
        if part:
            writer.upload(part)

    asyncio.run(run())
    return read_parts(tmp_path, "kalshi_trades")


def test_kalshi_trade_keeps_prices_and_sizes_as_numbers():
    line = json.loads(kalshi_trades.trade_line(trade("t", 1_796_338_000.25), "now"))
    assert line["yes_price"] == 0.41 and line["no_price"] == 0.59 and line["contracts"] == 10.0
    assert line["trade_id"] == "t" and line["taker_side"] == "yes" and line["is_block_trade"] is False
    assert kalshi_trades.created_us(trade("t", 1_796_338_000.25)) == 1_796_338_000_250_000


def test_trades_between_follows_the_pages():
    now = int(time.time())
    tape = Tape([trade(f"t{i}", now - 10 + i) for i in range(5)])
    found = kalshi_trades.trades_between(now - 20, now, fetch=tape)
    assert sorted(t["trade_id"] for t in found) == ["t0", "t1", "t2", "t3", "t4"] and tape.pages == 3


def test_each_trade_lands_once_and_oldest_first_across_overlapping_reads(tmp_path):
    now = int(time.time())
    tape = Tape([trade("t3", now - 0.5), trade("t1", now - 4.5), trade("t2", now - 3.5)])
    landed = follow_for_a_moment(tmp_path, tape, position_s=now - 5)
    assert [line["trade_id"] for line in landed] == ["t1", "t2", "t3"]
    assert tape.served["t3"] >= 2                                   # read again by each overlapping read, written once


def test_trades_resume_from_the_saved_position_a_window_at_a_time(tmp_path):
    position = int(time.time()) - 150
    tape = Tape([trade("a", position + 10), trade("b", position + 70), trade("c", position + 130)])
    landed = follow_for_a_moment(tmp_path, tape, position_s=position)
    assert [line["trade_id"] for line in landed] == ["a", "b", "c"]
    first, second = tape.asked[:2]
    assert first[0] == position - kalshi_trades.OVERLAP_SECONDS         # a little before the saved position
    assert second[0] == first[1] - kalshi_trades.OVERLAP_SECONDS        # each read overlaps the one before
    assert all(end - start <= kalshi_trades.WINDOW_SECONDS for start, end in tape.asked)


def test_a_failed_trade_read_is_retried_from_the_same_point(tmp_path):
    now = int(time.time())
    tape = Tape([trade("a", now - 3.5)], failures=1)
    landed = follow_for_a_moment(tmp_path, tape, position_s=now - 5)
    assert [line["trade_id"] for line in landed] == ["a"]
    assert tape.asked[1][0] == tape.asked[0][0]                     # the failed window is asked for again


def test_service_lands_trades_and_saves_where_to_resume(tmp_path):
    now = int(time.time())
    LocalSink(tmp_path).put_text(kalshi_trades.POSITION_KEY, str((now - 5) * 1_000_000))
    tape = Tape([trade("a", now - 4.5), trade("b", now - 2.5)])

    async def run():
        capture = Capture(str(tmp_path), ["KXNFLGAME"], [], part_seconds=3600, interval=0.05, trades_interval=0.05,
                          connect=lambda url, **kw: FakeSocket(EVENTS, capture.stop), fetch=tape, hosts=["h"])
        await capture.run()

    asyncio.run(run())
    assert [line["trade_id"] for line in read_parts(tmp_path, "kalshi_trades")] == ["a", "b"]
    newest = kalshi_trades.created_us(trade("b", now - 2.5))
    assert (tmp_path / kalshi_trades.POSITION_KEY).read_text() == str(newest)
