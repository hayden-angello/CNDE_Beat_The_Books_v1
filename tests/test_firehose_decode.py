"""The firehose decoder: DAG-CBOR and CAR read to spec, events counted once in the hour of their own time,
the hours split across tasks, and the firehose compared with Jetstream.

The fixtures are built here in the firehose's real wire format (DAG-CBOR messages, CAR v1 blocks with
sha2-256 CIDs), with made-up accounts: a real landed part would put Bluesky account IDs in the repository.
"""
import gzip
import hashlib
import json
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from stream import firehose_decode as fd
from warehouse import check

UTC = timezone.utc
HOUR = datetime(2026, 12, 5, 13, tzinfo=UTC)


# ---------- a small DAG-CBOR encoder and CAR builder, for the fixtures ----------

def head(major: int, n: int) -> bytes:
    if n < 24:
        return bytes([major << 5 | n])
    for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if n < 256 ** size:
            return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    raise ValueError(n)


def enc(value) -> bytes:
    if value is None:
        return b"\xf6"
    if value is True:
        return b"\xf5"
    if value is False:
        return b"\xf4"
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        data = value.encode()
        return head(3, len(data)) + data
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(enc(v) for v in value)
    if isinstance(value, dict):  # DAG-CBOR's key order: shorter first, then bytewise
        keys = sorted(value, key=lambda k: (len(k.encode()), k.encode()))
        return head(5, len(value)) + b"".join(enc(k) + enc(value[k]) for k in keys)
    if isinstance(value, fd.Link):
        return head(6, 42) + enc(b"\x00" + value.cid)
    raise TypeError(value)


def cid_of(block: bytes) -> bytes:
    return bytes([0x01, 0x71, 0x12, 0x20]) + hashlib.sha256(block).digest()  # CIDv1, dag-cbor, sha2-256


def varint(n: int) -> bytes:
    out = b""
    while True:
        byte, n = n & 0x7F, n >> 7
        out += bytes([byte | (0x80 if n else 0)])
        if not n:
            return out


def car(blocks: list[bytes], root: bytes | None = None) -> bytes:
    cids = [cid_of(b) for b in blocks]
    header = enc({"version": 1, "roots": [fd.Link(root or (cids[0] if cids else cid_of(b"")))]})
    return varint(len(header)) + header + b"".join(varint(len(c) + len(b)) + c + b for c, b in zip(cids, blocks))


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def tid(moment: datetime, clock: int = 0) -> str:
    """A TID, as a repository host writes a commit's revision: 53 bits of microseconds, 10 of clock id."""
    value = (int(moment.timestamp() * 1_000_000) << 10) | (clock % 1024)
    return "".join(fd.TID_CHARS[(value >> (5 * i)) & 31] for i in range(12, -1, -1))


def commit(seq: int, did: str, when: datetime, ops: list[tuple[str, str, dict | None]], drop: set = (),
           rev: str | None = None) -> bytes:
    """A #commit message. ops: (action, collection, record or None). Records whose index is in `drop` are
    left out of the blocks, as a broken commit would."""
    rev = rev or tid(when, seq)
    records, op_list = [], []
    for i, (action, collection, record) in enumerate(ops):
        entry = {"action": action, "path": f"{collection}/3k{seq}x{i}", "cid": None}
        if record is not None:
            block = enc(record)
            entry["cid"] = fd.Link(cid_of(block))
            if i not in drop:
                records.append(block)
        op_list.append(entry)
    signed = enc({"did": did, "rev": rev, "sig": b"\x01" * 64, "version": 3})
    body = {"seq": seq, "repo": did, "rev": rev, "since": None, "time": stamp(when), "ops": op_list,
            "blocks": car([signed] + records), "commit": fd.Link(cid_of(signed)), "blobs": [],
            "rebase": False, "tooBig": False}
    return enc({"op": 1, "t": "#commit"}) + enc(body)


def other(kind: str, seq: int, did: str, when: datetime) -> bytes:
    body = {"seq": seq, "did": did, "time": stamp(when)}
    if kind == "#account":
        body["active"] = True
    return enc({"op": 1, "t": kind}) + enc(body)


def post(text: str) -> dict:
    return {"$type": "app.bsky.feed.post", "text": text, "createdAt": "2026-12-05T13:00:00.000Z", "langs": ["en"]}


def like() -> dict:
    return {"$type": "app.bsky.feed.like", "subject": {"uri": "at://did:plc:x/app.bsky.feed.post/1", "cid": "b"},
            "createdAt": "2026-12-05T13:00:00.000Z"}


def jet(did: str, when: datetime, collection: str, action: str, rkey: str, rev: str, kind: str = "commit",
        processed: datetime | None = None) -> bytes:
    """A Jetstream line. time_us is when Jetstream processed it: `processed`, else `when`."""
    us = int((processed or when).timestamp() * 1_000_000)
    if kind != "commit":
        return json.dumps({"did": did, "time_us": us, "kind": kind,
                           kind: {"did": did, "seq": int(rev), "time": stamp(when)}}).encode()
    return json.dumps({"did": did, "time_us": us, "kind": "commit",
                       "commit": {"rev": rev, "operation": action, "collection": collection, "rkey": rkey}}).encode()


# ---------- DAG-CBOR and CAR ----------

@pytest.mark.parametrize("hex_bytes, value", [
    ("00", 0), ("17", 23), ("1818", 24), ("1864", 100), ("1903e8", 1000), ("1a000f4240", 1000000),
    ("1b000000e8d4a51000", 1000000000000), ("20", -1), ("3863", -100), ("3903e7", -1000),
    ("f4", False), ("f5", True), ("f6", None), ("fb3ff199999999999a", 1.1), ("f93c00", 1.0),
    ("4401020304", b"\x01\x02\x03\x04"), ("6161", "a"), ("62c3bc", "ü"), ("80", []),
    ("8301820203820405", [1, [2, 3], [4, 5]]), ("a26161016162820203", {"a": 1, "b": [2, 3]}),
])
def test_cbor_items_from_rfc_8949_appendix_a(hex_bytes, value):
    assert fd.decode_one(bytes.fromhex(hex_bytes)) == value


def test_a_cid_link_and_what_dag_cbor_forbids():
    cid = cid_of(b"block")
    assert fd.decode_one(enc({"x": fd.Link(cid)})) == {"x": fd.Link(cid)}
    for bad in ("5f42010243030405ff",  # an indefinite-length byte string
                "c074323031332d30332d32315432303a30343a30305a",  # tag 0, a date: not in DAG-CBOR
                "1a000f42", "62c3", "8301"):  # cut off
        with pytest.raises(fd.DecodeError):
            fd.decode_one(bytes.fromhex(bad))
    with pytest.raises(fd.DecodeError):
        fd.decode_one(bytes.fromhex("0000"))  # a second item where one should end


def test_frames_split_on_their_length_prefix():
    messages = [b"a", b"", b"x" * 70000, other("#identity", 1, "did:plc:a", HOUR)]
    data = b"".join(len(m).to_bytes(4, "big") + m for m in messages)
    assert list(fd.split_frames(data)) == messages
    with pytest.raises(fd.DecodeError):
        list(fd.split_frames(data[:-3]))  # the last message cut off
    with pytest.raises(fd.DecodeError):
        list(fd.split_frames(data + b"\x00\x00"))  # a cut-off length prefix


def test_car_blocks_by_cid():
    blocks = [enc({"a": 1}), enc(post("hello")), b"raw bytes"]
    found = fd.car_blocks(car(blocks))
    assert found == {cid_of(b): b for b in blocks}
    v0 = b"\x12\x20" + hashlib.sha256(b"old").digest()  # a CIDv0 section
    header = enc({"version": 1, "roots": []})
    data = varint(len(header)) + header + varint(len(v0) + 3) + v0 + b"old"
    assert fd.car_blocks(data) == {v0: b"old"}
    with pytest.raises(fd.DecodeError):
        fd.car_blocks(car(blocks)[:-5])


# ---------- counting ----------

def table(counts: fd.Counts) -> dict:
    return {(r["event_type"], r["collection"], r["action"]): (r["events"], r["distinct_dids"])
            for r in counts.rows("firehose", True)}


def test_firehose_events_are_counted_once_in_the_hour_of_their_own_time():
    t = HOUR + timedelta(minutes=5)
    frames = [
        commit(1, "did:plc:a", t, [("create", "app.bsky.feed.post", post("hi")),
                                   ("create", "app.bsky.feed.like", like())]),
        commit(2, "did:plc:b", t, [("create", "app.bsky.feed.post", post("yo"))], drop={0}),  # record missing
        commit(3, "did:plc:a", t, [("delete", "app.bsky.feed.post", None)]),
        commit(4, "did:plc:c", t, [("create", "app.bsky.feed.like", post("wrong type"))]),
        other("#identity", 5, "did:plc:a", t), other("#account", 6, "did:plc:b", t), other("#sync", 7, "did:plc:c", t),
        commit(1, "did:plc:a", t, [("create", "app.bsky.feed.post", post("hi")),   # a reconnect's repeat
                                   ("create", "app.bsky.feed.like", like())]),
        commit(8, "did:plc:d", HOUR - timedelta(seconds=1), [("create", "app.bsky.feed.post", post("early"))]),
        commit(9, "did:plc:d", HOUR + timedelta(hours=1), [("create", "app.bsky.feed.post", post("late"))]),
        enc({"op": -1}) + enc({"error": "FutureCursor"}),  # an error frame: no time
        b"\xff\x00 not cbor",
    ]
    counts = fd.Counts(HOUR)
    for f in frames:
        fd.count_firehose(f, counts)
    assert table(counts) == {
        ("commit", "app.bsky.feed.post", "create"): (2, 2), ("commit", "app.bsky.feed.like", "create"): (2, 2),
        ("commit", "app.bsky.feed.post", "delete"): (1, 1), ("identity", "", ""): (1, 1),
        ("account", "", ""): (1, 1), ("sync", "", ""): (1, 1)}
    s = counts.stats
    assert (s["messages"], s["commits"], s["ops"], s["duplicates"]) == (7, 4, 5, 1)
    assert (s["records_found"], s["records_missing"], s["records_of_another_type"]) == (3, 1, 1)
    assert (s["no_time"], s["undecodable"]) == (1, 1)
    kept = frames[:7]
    assert s["bytes"] == sum(map(len, kept)) == sum(r["bytes"] for r in counts.rows("firehose", True))


def test_jetstream_repeats_from_a_rewind_or_another_host_are_dropped():
    t = HOUR + timedelta(minutes=30)
    lines = [jet("did:plc:a", t, "app.bsky.feed.post", "create", "k1", "r1"),
             jet("did:plc:a", t + timedelta(milliseconds=3), "app.bsky.feed.post", "create", "k1", "r1"),  # host 2
             jet("did:plc:b", t, "app.bsky.feed.like", "create", "k2", "r2"),
             jet("did:plc:b", t, "app.bsky.feed.like", "delete", "k2", "r3"),
             jet("did:plc:c", t, "", "", "", "7", kind="identity"),
             jet("did:plc:d", HOUR + timedelta(hours=1), "app.bsky.feed.post", "create", "k9", "r9"),  # next hour
             b'{"time_us": 1, broken']
    counts = fd.Counts(HOUR)
    for line in lines:
        fd.count_jetstream(line, counts)
    rows = {(r["event_type"], r["collection"], r["action"]): r["events"] for r in counts.rows("jetstream", True)}
    assert rows == {("commit", "app.bsky.feed.post", "create"): 1, ("commit", "app.bsky.feed.like", "create"): 1,
                    ("commit", "app.bsky.feed.like", "delete"): 1, ("identity", "", ""): 1}
    assert counts.stats["duplicates"] == 1 and counts.stats["bytes"] == sum(len(x) + 1 for x in lines[:1] + lines[2:5])


# ---------- sharding ----------

def test_hours_split_across_tasks_once_each():
    items = [(f, h) for h in fd.hours_between(date(2026, 12, 5), date(2026, 12, 6), fd.parse_hours("0-23"))
             for f in fd.FEEDS]
    assert len(items) == 96
    for tasks in (1, 3, 8, 16):
        taken = [x for task in range(tasks) for x in fd.shard(items, task, tasks)]
        assert sorted(taken) == sorted(items) and len(set(taken)) == len(items)
    assert fd.parse_hours("13") == [13] and fd.parse_hours("9-11") == [9, 10, 11]
    for bad in ("20-30", "5-3"):
        with pytest.raises(ValueError):
            fd.parse_hours(bad)
    with pytest.raises(ValueError):
        fd.shard(items, 8, 8)


# ---------- a whole hour, end to end, in local folders ----------

def land(root, feed: str, opened: datetime, messages: list[bytes], seq: int = 0, minutes: list[str] | None = None,
         events: int | None = None) -> str:
    """Write one landed part and its manifest the way stream/sink.py lays them out."""
    source, suffix = fd.FEEDS[feed]
    name = f"{source}-{opened:%Y%m%dT%H%M%S}-{seq:04d}"
    key = root / source / f"dt={opened:%Y-%m-%d}" / f"hr={opened:%H}" / f"{name}{suffix}"
    key.parent.mkdir(parents=True, exist_ok=True)
    if feed == "firehose":
        raw = b"".join(len(m).to_bytes(4, "big") + m for m in messages)
        size = sum(map(len, messages))
    else:
        raw = b"".join(m + b"\n" for m in messages)
        size = len(raw)
    key.write_bytes(gzip.compress(raw))
    span = minutes if minutes is not None else [f"{opened + timedelta(minutes=m):%Y-%m-%dT%H:%M}" for m in range(5)]
    manifest = root / "_manifests" / source / f"dt={opened:%Y-%m-%d}" / f"{name}.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"source": source, "part": name, "events": len(messages) if events is None else events,
                                    "raw_bytes": size, "minutes": [{"minute": m, "events": 1} for m in span]}))
    return str(key)


def landing_for_one_hour(root, broken_manifest: bool = False, jetstream_stall=None, revisions: bool = True):
    """Parts every 5 minutes from 12:50 to 14:15, both feeds, the same events: one post, one like and one
    repost each minute, stamped 20 s into it. The part opened at 13:55 holds an event of 14:00.
    jetstream_stall=(start, end): Jetstream processes the events made in between only at `end`."""
    seq = 0
    for i, start in enumerate(HOUR - timedelta(minutes=10) + timedelta(minutes=5 * k) for k in range(18)):
        frames, lines = [], []
        for m in range(5):
            when = start + timedelta(minutes=m, seconds=20)
            for collection, record in (("app.bsky.feed.post", post("p")), ("app.bsky.feed.like", like()),
                                       ("app.bsky.feed.repost", {"$type": "app.bsky.feed.repost"})):
                seq += 1
                frames.append(commit(seq, f"did:plc:{seq % 7}", when, [("create", collection, record)]))
                late = jetstream_stall and jetstream_stall[0] <= when < jetstream_stall[1]
                lines.append(jet(f"did:plc:{seq % 7}", when, collection, "create", f"k{seq}",
                                 tid(when, seq) if revisions else f"rev{seq}",
                                 processed=jetstream_stall[1] + timedelta(seconds=seq % 50) if late else None))
        land(root, "firehose", start, frames, events=len(frames) + (1 if broken_manifest and i == 5 else 0))
        land(root, "jetstream", start, lines)


def test_one_hour_end_to_end_and_a_rerun_skips_it(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing)
    summary = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    assert summary["feed_hours"] == 2 and summary["skipped"] == 0
    manifests = {p.name: json.loads(p.read_text()) for p in out.glob("_manifests/bluesky_feed_hourly/dt=*/*.json")}
    fire, jets = manifests["firehose-2026-12-05T13.json"], manifests["jetstream-2026-12-05T13.json"]
    for m in (fire, jets):
        assert m["complete"] and m["parts_checked"] == m["parts_matching_manifest"] == 12
        assert m["stats"]["messages"] == 180  # 60 minutes x 3, nothing from 12:59 or 14:00 counted
        assert "out_of_window" not in m["stats"] and "undecodable" not in m["stats"]  # every event accounted for
    assert fire["parts_read"] > fire["parts_in_hour_folder"]  # the neighbours were read too
    rows = [json.loads(line) for p in out.glob("bluesky_feed_hourly/dt=*/hr=*/*.jsonl.gz")
            for line in gzip.decompress(p.read_bytes()).splitlines()]
    result = fd.compare_feeds(rows)
    assert result["hours"] == ["2026-12-05T13"] and result["passed"] and result["firehose"] == result["jetstream"] == 180
    again = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    assert again["skipped"] == 2
    text = fd.summarize(str(out), write_repo=False)
    assert "every hour within it" in text and "| post | create | 60 | 60 | +0 |" in text
    assert "did:plc" not in text and "did:plc" not in "".join(json.dumps(r) for r in rows)


def test_a_part_that_disagrees_with_its_manifest_is_named(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing, broken_manifest=True)
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("firehose",), workers=1)
    m = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/firehose-*.json")).read_text())
    assert m["parts_matching_manifest"] == 11 and len(m["parts_mismatched"]) == 1
    assert m["parts_mismatched"][0]["manifest_events"] == m["parts_mismatched"][0]["messages"] + 1


def test_an_hour_with_a_hole_in_its_events_is_not_compared(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing)
    for path in landing.rglob("bluesky-20261205T1320*"):  # Jetstream's events of 13:20 to 13:24 never landed
        path.unlink()
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    rows = [json.loads(line) for p in out.glob("bluesky_feed_hourly/dt=*/hr=*/*.jsonl.gz")
            for line in gzip.decompress(p.read_bytes()).splitlines()]
    assert fd.compare_feeds(rows)["hours"] == []
    text = fd.summarize(str(out), write_repo=False)  # the report says which hour and which minutes
    assert "No hour is complete in both feeds yet." in text
    assert "| jetstream | 2026-12-05T13:00 | 5 | 13:20, 13:21, 13:22, 13:23, 13:24 | yes |" in text


def test_a_receive_gap_whose_events_were_sent_again_later_loses_nothing(tmp_path):
    """The capture's connection drops for five minutes, then it resumes from its saved position and the feed
    sends the missed events again. Nothing was received in those minutes, but no event is lost."""
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing)
    for path in landing.glob("_manifests/bluesky/dt=2026-12-05/bluesky-20261205T1320*.json"):
        path.write_text(json.dumps(dict(json.loads(path.read_text()), minutes=[])))
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    m = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json")).read_text())
    assert m["complete"] and m["receive_gap_minute_count"] == 5 and m["thin_minute_count"] == 0
    assert m["events_by_minute"] == [3] * 60


def test_an_hour_whose_parts_stop_before_the_window_ends_is_not_complete(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing)
    for stamp_ in ("1405", "1410"):  # nothing received after 14:05
        for path in landing.rglob(f"bluesky-20261205T{stamp_}*"):
            path.unlink()
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",), workers=1)
    m = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json")).read_text())
    assert not m["complete"] and m["thin_minute_count"] == 0 and not m["received_into_window_end"]


def test_output_inside_landing_is_refused(tmp_path):
    with pytest.raises(ValueError):
        fd.run(str(tmp_path / "landing"), str(tmp_path / "landing" / "derived"), date(2026, 12, 5), date(2026, 12, 5))


def test_one_part_against_its_manifest(tmp_path):
    t = HOUR + timedelta(minutes=1)
    frames = [commit(1, "did:plc:a", t, [("create", "app.bsky.feed.post", post("x"))]),
              other("#identity", 2, "did:plc:a", t)]
    key = land(tmp_path / "landing", "firehose", HOUR, frames)
    result = fd.check_part(key)
    assert result["matches_manifest"] and result["messages"] == 2 and result["stats"]["records_found"] == 1


def test_differences_beyond_the_tolerance_fail():
    def rows(feed, n):
        return {"feed": feed, "hour_utc": "2026-12-05T13:00:00Z", "event_type": "commit",
                "collection": "app.bsky.feed.post", "action": "create", "events": n, "complete": True}
    assert fd.compare_feeds([rows("firehose", 100_500), rows("jetstream", 100_000)])["passed"]  # 0.5%
    assert not fd.compare_feeds([rows("firehose", 102_000), rows("jetstream", 100_000)])["passed"]  # 2%
    assert fd.compare_feeds([rows("firehose", 9), rows("jetstream", 0)])["passed"]  # a handful of events


# ---------- the reconciliation check ----------

TABLE_COLUMNS = ["feed", "hour_utc", "event_type", "collection", "action", "events", "bytes", "distinct_dids",
                 "complete", "_part", "run_id", "decoded_at"]


class FakeSnowflake:
    target = "snowflake"

    def __init__(self, rows: list[dict] | None, columns: list[str] = TABLE_COLUMNS):
        self.rows = rows
        self.columns = columns

    def query(self, sql: str):
        if "information_schema.tables" in sql:
            names = ["stream_bluesky_feed_hourly"] if self.rows is not None else []
            return pd.DataFrame({"table_name": pd.Series(names, dtype=object)})
        if "information_schema.columns" in sql:
            return pd.DataFrame({"column_name": pd.Series([c.upper() for c in self.columns], dtype=object)})
        return pd.DataFrame(self.rows)


def test_the_reconciliation_compares_the_two_feeds():
    rows = [{"feed": feed, "hour_utc": pd.Timestamp("2026-12-05 13:00"), "event_type": "commit",
             "collection": c, "action": "create", "events": n, "complete": True, "run_id": "run-1",
             "decoded_at": pd.Timestamp("2026-12-08 10:00")}
            for feed in ("firehose", "jetstream") for c, n in (("app.bsky.feed.post", 1000), ("app.bsky.feed.like", 5000))]
    checks = check.Checks()
    check.feed_checks(FakeSnowflake(rows), checks)
    (row,) = checks.rows
    assert row["kind"] == "feeds" and row["passed"] and row["expected"] == row["actual"] == 6000
    checks = check.Checks()
    check.feed_checks(FakeSnowflake(None), checks)
    assert checks.rows[0]["skipped"]


def test_the_slow_firehose_hours_are_spread_evenly_across_tasks(tmp_path, monkeypatch):
    dealt = []
    monkeypatch.setattr(fd, "decode_hour", lambda job: dealt.append(job) or {"skipped": True, "feed": job[2], "hour_utc": job[3]})
    for task in range(16):
        monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", str(task))
        monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "16")
        before = len(dealt)
        fd.run(str(tmp_path / "landing"), str(tmp_path / "derived"), date(2026, 12, 5), date(2026, 12, 5), workers=1)
        assert sum(job[2] == "firehose" for job in dealt[before:]) in (1, 2)
    assert len(dealt) == 48


def test_a_revision_is_read_as_its_hosts_clock():
    moment = datetime(2026, 12, 5, 13, 24, 7, 123456, tzinfo=UTC)
    assert fd.tid_us(tid(moment, 999)) == int(moment.timestamp() * 1_000_000)
    for bad in (None, 7, "rev12", "3jzfcijpj2z2", "3jzfcijpj2z2aa", "3jzfcijpj2z2A", "zzzzzzzzzzzzz", "2222222222222"):
        assert fd.tid_us(bad) is None  # not a TID, the top bit set, or a clock before 2023


def test_jetstream_stalling_and_catching_up_changes_no_hour(tmp_path):
    """What happened on Dec 5: Jetstream stopped from 13:24 to 13:30, then sent the backlog stamped with the
    minute it caught up. By its own clock six minutes were empty and 13:30 held seven; by each commit's
    revision, which the firehose carries too, the hour is whole and the two feeds agree event for event."""
    landing, out = tmp_path / "landing", tmp_path / "derived"
    stall = (HOUR + timedelta(minutes=24), HOUR + timedelta(minutes=30))
    landing_for_one_hour(landing, jetstream_stall=stall)
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    m = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json")).read_text())
    assert m["complete"] and m["events_by_minute"] == [3] * 60 and m["stats"]["commits_by_revision"] == 180
    rows = [json.loads(line) for p in out.glob("bluesky_feed_hourly/dt=*/hr=*/*.jsonl.gz")
            for line in gzip.decompress(p.read_bytes()).splitlines()]
    result = fd.compare_feeds(rows)
    assert result["hours"] == ["2026-12-05T13"] and all(c["diff"] == 0 for c in result["cells"])


def test_without_revisions_a_stall_shows_as_a_hole(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing, jetstream_stall=(HOUR + timedelta(minutes=24), HOUR + timedelta(minutes=30)),
                         revisions=False)
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",), workers=1)
    m = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json")).read_text())
    assert not m["complete"] and m["thin_minute_count"] == 6 and m["events_by_minute"][30] == 21
    assert m["stats"]["commits_by_time_no_revision"] == 180


# ---------- review fixes: reruns, incomplete hours, malformed events, events no hour reads, local paths ----------

def altered(frame: bytes, **fields) -> bytes:
    """A firehose message with some of its body's fields replaced, as a broken relay or host might send it."""
    header, body = fd.decode_message(frame)
    return enc(header) + enc(dict(body, **fields))


def test_every_row_names_its_decode_and_the_file_has_no_timestamp(tmp_path):
    landing, out = tmp_path / "landing", tmp_path / "derived"
    landing_for_one_hour(landing)
    summary = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",),
                     workers=1)
    manifest = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json")).read_text())
    raw = next(out.glob("bluesky_feed_hourly/dt=*/hr=*/jetstream-*.jsonl.gz")).read_bytes()
    assert raw[4:8] == b"\x00\x00\x00\x00"  # gzip's mtime field: the same rows give the same bytes
    rows = [json.loads(line) for line in gzip.decompress(raw).splitlines()]
    assert rows and all(r["run_id"] == summary["run"] and r["decoded_at"] == manifest["decoded_at"] for r in rows)


def test_the_check_reads_only_the_latest_decode_of_each_hour():
    """An hour decoded twice is in the table twice (COPY loads the rewritten file again); only the latest
    decode counts. A row from before rows carried a decode time is left out and said so."""
    def row(feed, events, decoded_at, complete=True):
        return {"feed": feed, "hour_utc": pd.Timestamp("2026-12-05 13:00"), "event_type": "commit",
                "collection": "app.bsky.feed.post", "action": "create", "events": events, "complete": complete,
                "run_id": "run-1" if decoded_at else None, "decoded_at": pd.Timestamp(decoded_at) if decoded_at else pd.NaT}
    rows = [row("firehose", 900, "2026-12-08 10:00", complete=False),  # first decode, before the late parts
            row("firehose", 1000, "2026-12-08 11:00"),  # decoded again once they landed
            row("jetstream", 1000, "2026-12-08 10:00"),
            row("firehose", 500, None)]  # loaded before rows named their decode
    checks = check.Checks()
    check.feed_checks(FakeSnowflake(rows), checks)
    (result,) = checks.rows
    assert result["passed"] and result["expected"] == result["actual"] == 1000
    assert "1 rows of earlier decodes left out" in result["note"] and "1 rows with no decode time" in result["note"]
    checks = check.Checks()
    check.feed_checks(FakeSnowflake(rows, columns=TABLE_COLUMNS[:10]), checks)  # the ALTER TABLEs not run yet
    assert checks.rows[0]["skipped"] and "ALTER TABLE" in checks.rows[0]["note"]


def test_an_hour_decoded_incomplete_is_decoded_again_once_its_parts_land(tmp_path):
    landing, out, held = tmp_path / "landing", tmp_path / "derived", tmp_path / "held"
    landing_for_one_hour(landing)
    held.mkdir()
    late = [path for stamp_ in ("1405", "1410") for path in landing.rglob(f"bluesky-20261205T{stamp_}*")]
    for path in late:  # Jetstream's parts after 14:05 have not landed yet
        path.rename(held / path.name)
    first = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",), workers=1)
    manifest_path = next(out.glob("_manifests/bluesky_feed_hourly/dt=*/jetstream-*.json"))
    assert first["skipped"] == 0 and not json.loads(manifest_path.read_text())["complete"]
    for path in late:
        (held / path.name).rename(path)
    again = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",), workers=1)
    assert again["skipped"] == 0 and json.loads(manifest_path.read_text())["complete"]
    third = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("jetstream",), workers=1)
    assert third["skipped"] == 1  # complete now: left alone without --force


def test_one_malformed_event_is_counted_as_undecodable_and_the_hour_goes_on(tmp_path):
    t = HOUR + timedelta(minutes=5)
    good = commit(1, "did:plc:a", t, [("create", "app.bsky.feed.post", post("hi"))])
    frames = [good,
              altered(commit(2, "did:plc:b", t, [("create", "app.bsky.feed.post", post("yo"))]), blocks="text"),
              altered(commit(3, "did:plc:c", t, [("delete", "app.bsky.feed.post", None)]), ops=7),
              altered(commit(4, "did:plc:d", t, [("delete", "app.bsky.feed.post", None)]), repo=["did:plc:d"]),
              enc({"op": 1, "t": "#identity"}) + enc({"seq": 5, "did": {"a": 1}, "time": stamp(t)}),
              other("#identity", 6, "did:plc:e", t)]
    counts = fd.Counts(HOUR)
    fd.count_part("firehose", b"".join(len(f).to_bytes(4, "big") + f for f in frames), counts)
    s = counts.stats
    assert (s["undecodable"], s["messages"], s["bad_car"]) == (3, 3, 1)  # a text CAR: the commit counts, its records not
    assert len(counts.errors) == 3 and "ops is int" in counts.errors[0]
    us = int(t.timestamp() * 1_000_000)
    lines = [jet("did:plc:a", t, "app.bsky.feed.post", "create", "k1", tid(t)),
             json.dumps({"did": "did:plc:b", "time_us": us, "kind": "commit", "commit": "x"}).encode(),
             json.dumps({"did": ["did:plc:c"], "time_us": us, "kind": "commit", "commit": {}}).encode(),
             json.dumps({"did": "did:plc:d", "time_us": us, "kind": "identity", "identity": 5}).encode()]
    counts = fd.Counts(HOUR)
    fd.count_part("jetstream", b"".join(line + b"\n" for line in lines), counts)
    assert (counts.stats["undecodable"], counts.stats["messages"]) == (3, 1) and len(counts.errors) == 3
    landing, out = tmp_path / "landing", tmp_path / "derived"
    land(landing, "firehose", HOUR + timedelta(minutes=5), frames)
    fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], feeds=("firehose",), workers=1)
    manifest = json.loads(next(out.glob("_manifests/bluesky_feed_hourly/dt=*/firehose-*.json")).read_text())
    assert manifest["stats"]["undecodable"] == 3 and len(manifest["undecodable_examples"]) == 3


def test_events_no_hour_reads_are_counted_out_of_window(tmp_path):
    """Hour 13 reads its own folder. An event of hour 12 in the part opened at 13:00 is hour 12's (it reads
    parts opened before 13:15); one in the part opened at 13:30, or one hours off, is read by no hour."""
    landing, out = tmp_path / "landing", tmp_path / "derived"
    at_1300, at_1330 = HOUR, HOUR + timedelta(minutes=30)
    land(landing, "firehose", at_1300, [
        commit(1, "did:plc:a", at_1300 + timedelta(seconds=1), [("delete", "app.bsky.feed.post", None)],
               rev=tid(HOUR - timedelta(seconds=2))),  # hour 12's, and hour 12 reads this part
        commit(2, "did:plc:b", at_1300 + timedelta(seconds=10), [("delete", "app.bsky.feed.post", None)])])
    land(landing, "firehose", at_1330, [
        commit(3, "did:plc:c", at_1330 + timedelta(seconds=10), [("delete", "app.bsky.feed.post", None)],
               rev=tid(HOUR - timedelta(seconds=1))),  # hour 12's, but hour 12 does not read this part
        commit(4, "did:plc:d", at_1330 + timedelta(seconds=10), [("delete", "app.bsky.feed.post", None)],
               rev=tid(HOUR - timedelta(hours=3))),  # a host clock three hours behind
        other("#identity", 5, "did:plc:e", HOUR - timedelta(hours=2)),
        commit(6, "did:plc:f", at_1330 + timedelta(seconds=20), [("delete", "app.bsky.feed.post", None)])])
    land(landing, "jetstream", at_1300, [jet("did:plc:a", HOUR - timedelta(seconds=2), "app.bsky.feed.post",
                                             "delete", "k1", tid(HOUR - timedelta(seconds=2)),
                                             processed=at_1300 + timedelta(seconds=1))])
    land(landing, "jetstream", at_1330, [jet("did:plc:c", HOUR - timedelta(seconds=1), "app.bsky.feed.post",
                                             "delete", "k3", tid(HOUR - timedelta(seconds=1)),
                                             processed=at_1330 + timedelta(seconds=10)),
                                         jet("did:plc:f", at_1330, "app.bsky.feed.post", "delete", "k6", tid(at_1330))])
    summary = fd.run(str(landing), str(out), date(2026, 12, 5), date(2026, 12, 5), [13], workers=1)
    manifests = {p.name: json.loads(p.read_text()) for p in out.glob("_manifests/bluesky_feed_hourly/dt=*/*.json")}
    fire, jets = manifests["firehose-2026-12-05T13.json"], manifests["jetstream-2026-12-05T13.json"]
    assert (fire["stats"].get("out_of_window"), fire["stats"]["messages"]) == (3, 2)
    assert (jets["stats"].get("out_of_window"), jets["stats"]["messages"]) == (1, 1)
    assert summary["out_of_window"] == 4
    assert "| Out of window |" in fd.summarize(str(out), write_repo=False)


def test_local_paths_with_the_systems_separator_are_matched(tmp_path):
    """On Windows a local listing returns backslashes; the patterns match on /."""
    root = tmp_path / "landing"
    key = land(root, "jetstream", HOUR, [jet("did:plc:a", HOUR, "app.bsky.feed.post", "create", "k1", tid(HOUR))])
    expected = root / "_manifests" / "bluesky" / "dt=2026-12-05" / "bluesky-20261205T130000-0000.json"
    assert fd.manifest_of(str(root), key) == expected.as_posix()
    selected, own = fd.parts_for_hour(str(root), "jetstream", HOUR)
    assert len(selected) == 1 and own == set(selected)
    assert fd.check_part(key)["matches_manifest"]
    with pytest.raises(ValueError):
        fd.run(str(root), str(root / "derived"), date(2026, 12, 5), date(2026, 12, 5))
