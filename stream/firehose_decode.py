"""Decode Bluesky's raw firehose and count it hour by hour beside Jetstream: the biggest stream, processed.

mvm-firehose lands the relay's com.atproto.sync.subscribeRepos stream untouched (stream/firehose.py), about
150 GB raw a day, and until now nothing read it. This job decodes it and counts, for every UTC hour, the
repository operations by collection and action (a post created, a like deleted, ...) and the #identity,
#account and #sync events, each with its bytes and its distinct accounts. It counts Jetstream, the JSON
view of the same network that mvm-capture lands, the same way, so the two feeds can be compared hour by
hour: two independent copies of one network should report the same events.

  python -m stream.firehose_decode part PATH.frames.gz [--manifest PATH.json]
      one landed part (firehose or Jetstream), decoded and counted, against its manifest
  python -m stream.firehose_decode run --landing gs://BUCKET/landing --out gs://BUCKET/derived \\
      --start 2026-12-05 [--end 2026-12-05] [--hours 0-23] [--feeds firehose,jetstream] [--workers 2] [--force]
  python -m stream.firehose_decode summarize --out gs://BUCKET/derived      # writes reports/firehose_decode.md

The unit of work is one UTC hour of one feed. `run` splits those across Cloud Run job tasks
(CLOUD_RUN_TASK_INDEX / CLOUD_RUN_TASK_COUNT, as stream/player_scan.py does) and across the CPUs of each
task; `cloud/deploy.sh decode-firehose` runs it as its own job. An hour whose output manifest says it is
complete is skipped, so a rerun does only what is missing; an hour decoded incomplete (its late parts had not
landed yet) is decoded again. Every row carries the decode's run id and time, so when a redecoded hour's file
is loaded again the warehouse check reads only the latest decode. One worker owning a whole hour keeps the
de-duplication and the distinct-account counts exact; splitting an hour's parts across tasks would make both
approximate.

An event belongs to the hour of its own timestamp, not to the folder its part landed in: an event at
12:59:59.9 can land in a part opened at 13:00:00. For a commit that is its revision (`rev`, a TID: the clock
of the account's host when the commit was made), which both feeds carry, so a commit falls in the same hour
in both. Jetstream's `time_us` is when Jetstream itself processed the event: on Dec 5 it stalled from 13:24
to 13:30 and stamped the backlog with the minute it caught up. Other events (#identity, #account, #sync) have
no revision and go by the firehose's `time` and Jetstream's `time_us`. So an hour reads the parts in its
folder plus the neighbours whose time window reaches into it, and keeps only its own events. An event in the
hour's own folder that belongs to an hour that will not read its part (a revision clock hours off, say) is
counted nowhere else, so it is counted as `out_of_window`; an event whose fields have the wrong shape is
counted as `undecodable`, with the first few reasons in the manifest.
Repeats are dropped: firehose messages by the relay's sequence number (a reconnect re-reads the open part),
Jetstream events by account, revision, collection, record key and operation (it rewinds 5 s on reconnect).
An hour is marked complete when every one of its minutes, by the events' own times, holds at least half the
hour's median minute, and the parts read were still receiving at the end of the window (PAD_AFTER past the
hour). A minute with nothing received is not by itself a loss: after a dropped connection both captures
resume from their saved position and the feed sends the missed events again, minutes late, so they land in
a later part. Such receive gaps are recorded in the hour's manifest. Only hours that are complete in both
feeds are compared.

Output under --out, in stream/sink.py's layout. Counts only: no account IDs, no post text.
  bluesky_feed_hourly/dt=YYYY-MM-DD/hr=HH/<feed>-YYYY-MM-DDTHH.jsonl.gz   one row per type, collection, action,
                                                                          each with the run id and decode time
  _manifests/bluesky_feed_hourly/dt=YYYY-MM-DD/<feed>-YYYY-MM-DDTHH.json  the hour's totals and checks
  _runs/firehose_decode/<run>/task-NNN-of-MMM.json                         each task's run time
--out must not be inside landing/: stream.profile adds up every manifest there, and these are derived counts.

The firehose's encoding, DAG-CBOR (strict CBOR: definite lengths, one tag), and the CAR files inside each
commit are read by the small decoders below, written to the specs (RFC 8949, the IPLD CAR v1 format), so the
job needs no new package. `cbor2` (already in stream/requirements.txt) is not needed here.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import gzip
import json
import logging
import os
import re
import struct
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from multiprocessing import Pool
from pathlib import Path

from stream.sink import open_sink

log = logging.getLogger("stream.firehose_decode")

REPO = Path(__file__).resolve().parent.parent
OUT_SOURCE = "bluesky_feed_hourly"
# feed -> (the folder it lands in under landing/, its part suffix)
FEEDS = {"firehose": ("bluesky_firehose", ".frames.gz"), "jetstream": ("bluesky", ".jsonl.gz")}
PART_SECONDS = 300  # parts close after 5 minutes at most (stream/sink.py; size can close them sooner)
PAD_BEFORE = timedelta(minutes=2)  # clocks: an event can be stamped a moment after it was received
PAD_AFTER = timedelta(minutes=15)  # after a reconnect the relay replays: late arrivals of the hour's events
US_PER_HOUR = 3_600_000_000
TID_CHARS = "234567abcdefghijklmnopqrstuvwxyz"  # atproto's sortable base32 for record and revision keys
TID_FIRST_US, TID_LAST_US = 1_672_531_200_000_000, 4_102_444_800_000_000  # 2023 to 2100: a believable clock
MIN_MINUTE_SHARE = 0.5  # a minute of the hour holding under half its median minute's events is a hole
TAIL_MINUTES = 3  # the parts read must still be receiving in the last minutes of the window
TIME_US = re.compile(rb'"time_us":\s*(\d+)')
PART_NAME = re.compile(r"-(\d{8}T\d{6})-\d+\.(?:frames|jsonl)\.gz$")
# The check: per hour, collection and action, the firehose and Jetstream may differ by this share of
# Jetstream's count, or by MIN_ABS_DIFF events, whichever is larger. Both numbers are unmeasured guesses:
# no decoded day has been looked at yet. Set them from the first measured day before relying on the check.
FEED_COLLECTIONS = ("app.bsky.feed.post", "app.bsky.feed.like", "app.bsky.feed.repost")
FEED_TOLERANCE = 0.01
MIN_ABS_DIFF = 10
MAX_LISTED = 20  # mismatched parts named in a manifest
MAX_ERRORS = 5  # reasons kept in a manifest for events that could not be counted
# What one malformed event can raise while it is counted (a text where bytes belong, a list for an account,
# a JSON object nested too deep). Caught around each event only, so the hour goes on.
MALFORMED = (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError)


# ---------- DAG-CBOR, the firehose's encoding (RFC 8949, restricted as the IPLD DAG-CBOR spec says) ----------

class DecodeError(ValueError):
    pass


class Link:
    """A CID link (CBOR tag 42). `cid` is the binary CID, without the tag's leading 0x00 byte."""
    __slots__ = ("cid",)

    def __init__(self, cid: bytes):
        self.cid = cid

    def __eq__(self, other) -> bool:
        return isinstance(other, Link) and other.cid == self.cid

    def __hash__(self) -> int:
        return hash(self.cid)

    def __repr__(self) -> str:
        return f"Link({self.cid.hex()})"


_HALF, _SINGLE, _DOUBLE = struct.Struct(">e"), struct.Struct(">f"), struct.Struct(">d")


def _decode(data: bytes, pos: int):
    """(value, position after it) for the CBOR item at `pos`."""
    first = data[pos]
    major, info = first >> 5, first & 0x1F
    pos += 1
    if major == 7:
        if info == 20:
            return False, pos
        if info == 21:
            return True, pos
        if info in (22, 23):
            return None, pos
        if info == 25:
            return _HALF.unpack_from(data, pos)[0], pos + 2
        if info == 26:
            return _SINGLE.unpack_from(data, pos)[0], pos + 4
        if info == 27:
            return _DOUBLE.unpack_from(data, pos)[0], pos + 8
        raise DecodeError(f"simple value {info}")
    if info < 24:
        n = info
    elif info == 24:
        n = data[pos]
        pos += 1
    elif info == 25:
        n = int.from_bytes(data[pos:pos + 2], "big")
        pos += 2
    elif info == 26:
        n = int.from_bytes(data[pos:pos + 4], "big")
        pos += 4
    elif info == 27:
        n = int.from_bytes(data[pos:pos + 8], "big")
        pos += 8
    else:  # 28-30 are reserved; 31 is an indefinite length, which DAG-CBOR forbids
        raise DecodeError(f"length code {info}")
    if pos > len(data):
        raise DecodeError("truncated")
    if major == 0:
        return n, pos
    if major == 1:
        return -1 - n, pos
    if major in (2, 3):
        end = pos + n
        if end > len(data):
            raise DecodeError("truncated string")
        return (data[pos:end] if major == 2 else data[pos:end].decode("utf-8")), end
    if major == 4:
        items = []
        for _ in range(n):
            value, pos = _decode(data, pos)
            items.append(value)
        return items, pos
    if major == 5:
        mapping = {}
        for _ in range(n):
            key, pos = _decode(data, pos)
            mapping[key], pos = _decode(data, pos)
        return mapping, pos
    value, pos = _decode(data, pos)  # major 6: a tag, then the item it tags
    if n == 42 and isinstance(value, bytes) and value[:1] == b"\x00":
        return Link(value[1:]), pos
    raise DecodeError(f"tag {n}")


_BAD = (IndexError, struct.error, UnicodeDecodeError, TypeError, RecursionError, OverflowError)


def decode_one(data: bytes):
    """One CBOR item that must fill `data` exactly."""
    try:
        value, end = _decode(data, 0)
    except _BAD as error:
        raise DecodeError(str(error)) from None
    if end != len(data):
        raise DecodeError("bytes after the item")
    return value


def decode_message(frame: bytes) -> tuple[dict, dict]:
    """A firehose message is two CBOR maps back to back: a header ({"op": 1, "t": "#commit"}) and a body."""
    try:
        header, pos = _decode(frame, 0)
        body, pos = _decode(frame, pos)
    except _BAD as error:
        raise DecodeError(str(error)) from None
    if pos != len(frame):
        raise DecodeError("bytes after the body")
    if not isinstance(header, dict) or not isinstance(body, dict):
        raise DecodeError("header and body are not maps")
    return header, body


def split_frames(data: bytes):
    """The messages of a landed .frames.gz part (decompressed): each is a 4-byte big-endian length, then the
    message (stream/sink.py, framing "length"). Raises DecodeError at a cut-off tail."""
    pos, size = 0, len(data)
    while pos < size:
        if pos + 4 > size:
            raise DecodeError("a length prefix is cut off")
        n = int.from_bytes(data[pos:pos + 4], "big")
        pos += 4
        if pos + n > size:
            raise DecodeError("a message runs past the end of the part")
        yield data[pos:pos + n]
        pos += n


# ---------- CAR v1: the blocks inside a commit ----------

def _varint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise DecodeError("varint too long")


def _cid_end(data: bytes, pos: int) -> int:
    if data[pos] == 0x12 and data[pos + 1] == 0x20:  # CIDv0: a bare sha2-256 multihash
        return pos + 34
    _, pos = _varint(data, pos)  # version
    _, pos = _varint(data, pos)  # codec
    _, pos = _varint(data, pos)  # hash function
    length, pos = _varint(data, pos)
    return pos + length


def car_blocks(car: bytes) -> dict[bytes, bytes]:
    """binary CID -> block bytes, for a CAR v1 file: a varint-sized header, then varint-sized (CID, block)."""
    if not isinstance(car, bytes):
        raise DecodeError(f"the CAR is {type(car).__name__}, not bytes")
    blocks = {}
    try:
        header_size, pos = _varint(car, 0)
        pos += header_size
        while pos < len(car):
            size, pos = _varint(car, pos)
            end = pos + size
            if end > len(car):
                raise DecodeError("a block runs past the end of the CAR")
            cid_end = _cid_end(car, pos)
            blocks[car[pos:cid_end]] = car[cid_end:end]
            pos = end
    except IndexError:
        raise DecodeError("CAR cut off") from None
    return blocks


# ---------- counting ----------

def tid_us(rev) -> int | None:
    """A commit's revision, a TID, as microseconds since 1970: 13 base32 characters holding 53 bits of the
    repository host's clock when the commit was made and 10 bits of clock id. None if it is not one."""
    if not isinstance(rev, str) or len(rev) != 13:
        return None
    value = 0
    for char in rev:
        digit = TID_CHARS.find(char)
        if digit < 0:
            return None
        value = value * 32 + digit
    if value >> 63:
        return None
    us = value >> 10
    return us if TID_FIRST_US <= us < TID_LAST_US else None


def hour_key(moment: datetime) -> str:
    return f"{moment:%Y-%m-%dT%H}"


def jetstream_window(hour: datetime) -> tuple[int, int]:
    """What Jetstream's own clock (time_us) can read for an hour's events: late by up to PAD_AFTER."""
    return (int((hour - PAD_BEFORE).timestamp()) * 1_000_000,
            int((hour + timedelta(hours=1) + PAD_AFTER).timestamp()) * 1_000_000)


def reads_part(hour: datetime, opened: datetime) -> bool:
    """Does the count of `hour` read a part opened at `opened`, if the part lies in the hour's folder or a
    neighbour's? It reads every part whose time window reaches into the hour."""
    start, end = hour - PAD_BEFORE, hour + timedelta(hours=1) + PAD_AFTER
    return opened < end and opened + timedelta(seconds=PART_SECONDS + 60) > start


def time_hour_us(when: str) -> int:
    """The start of the hour of a firehose `time` ("2026-12-05T13:..."), in microseconds since 1970."""
    return int(datetime.strptime(when[:13], "%Y-%m-%dT%H").replace(tzinfo=timezone.utc).timestamp()) * 1_000_000


class Counts:
    """What one feed did in one hour (or, with hour None, in a whole part): events, bytes and accounts per
    (event type, collection, action), and the totals behind them."""

    def __init__(self, hour: datetime | None = None):
        self.hour = hour
        self.key = hour_key(hour) if hour else None
        self.index = int(hour.timestamp()) * 1_000_000 // US_PER_HOUR if hour else None
        if hour:
            self.window = jetstream_window(hour)
        self.cells: dict[tuple, list] = {}
        self.stats = Counter()
        self.seen: set = set()
        self.seq_low = self.seq_high = None
        self.by_minute = [0] * 60  # events kept, by the minute of their own time
        self.part_opened: datetime | None = None  # when the part being counted opened, if decode_hour knows it
        self.errors: list[str] = []  # why the first few undecodable events could not be counted

    def undecodable(self, error: Exception) -> None:
        self.stats["undecodable"] += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(f"{type(error).__name__}: {error}"[:200])

    def outside_hour(self, event_us: int, received_us: int | None = None) -> None:
        """An event from this hour's own folder that belongs to another hour. That hour counts it only if it is
        a neighbour, reads this part and (for Jetstream, `received_us`) holds its time_us in its window;
        otherwise no hour counts it, and it is counted here as out_of_window."""
        event_index = event_us // US_PER_HOUR
        other = datetime.fromtimestamp(event_index * 3600, timezone.utc)
        counted_there = (abs(event_index - self.index) == 1 and self.part_opened is not None
                         and reads_part(other, self.part_opened))
        if counted_there and received_us is not None:
            start, end = jetstream_window(other)
            counted_there = start <= received_us < end
        if not counted_there:
            self.stats["out_of_window"] += 1

    def add(self, event_type: str, collection: str, action: str, size: int, account) -> None:
        cell = self.cells.get((event_type, collection, action))
        if cell is None:
            cell = self.cells[(event_type, collection, action)] = [0, 0, set()]
        cell[0] += 1
        cell[1] += size
        if account:
            cell[2].add(hash(account))  # 64-bit hashes: exact enough for counting, and no IDs kept

    def first_time(self, key) -> bool:
        if key in self.seen:
            self.stats["duplicates"] += 1
            return False
        self.seen.add(key)
        return True

    def rows(self, feed: str, complete: bool) -> list[dict]:
        hour = f"{self.key}:00:00Z" if self.key else None
        return [{"feed": feed, "hour_utc": hour, "event_type": t, "collection": c, "action": a, "events": n,
                 "bytes": size, "distinct_dids": len(accounts), "complete": complete}
                for (t, c, a), (n, size, accounts) in sorted(self.cells.items())]


def count_firehose(frame: bytes, counts: Counts, own: bool = True) -> None:
    """Count one landed firehose message, if its own time falls in the hour being counted. A message whose
    fields have the wrong shape raises DecodeError before anything is counted (count_part catches it)."""
    stats = counts.stats
    try:
        header, body = decode_message(frame)
    except DecodeError as error:
        if own:
            counts.undecodable(error)
        return
    when = body.get("time")
    if not isinstance(when, str) or len(when) < 13:  # #info and error frames carry no time
        if own:
            stats["no_time"] += 1
        return
    kind = header.get("t") if header.get("op") == 1 else "#error"
    if not isinstance(kind, str):
        raise DecodeError(f"the message type is {type(kind).__name__}, not text")
    # checked before the hour test, so a malformed event is counted by its own folder's hour, whatever its time
    account = body.get("repo") if kind == "#commit" else body.get("did") or body.get("repo")
    if account is not None and not isinstance(account, str):
        raise DecodeError(f"the account is {type(account).__name__}, not text")
    ops = (body.get("ops") or []) if kind == "#commit" else []
    if not isinstance(ops, list):
        raise DecodeError(f"ops is {type(ops).__name__}, not a list")
    us = tid_us(body.get("rev")) if kind == "#commit" else None  # a commit belongs to the hour of its revision
    if counts.index is not None and ((us // US_PER_HOUR != counts.index) if us is not None
                                     else when[:13] != counts.key):
        if own:
            counts.outside_hour(us if us is not None else time_hour_us(when))
        return
    seq = body.get("seq")
    if isinstance(seq, int):
        if not counts.first_time(seq):
            return
        counts.seq_low = seq if counts.seq_low is None else min(counts.seq_low, seq)
        counts.seq_high = seq if counts.seq_high is None else max(counts.seq_high, seq)
    size = len(frame)
    stats["messages"] += 1
    stats["bytes"] += size
    if us is not None:
        counts.by_minute[us // 60_000_000 % 60] += 1
    elif when[14:16].isdecimal() and int(when[14:16]) < 60:  # isdigit() passes "²", which int() rejects
        counts.by_minute[int(when[14:16])] += 1
    if kind == "#commit":
        stats["commits_by_revision" if us is not None else "commits_by_time_no_revision"] += 1
    if kind != "#commit":
        stats[kind] += 1
        counts.add(kind.lstrip("#") or "unknown", "", "", size, account)
        return
    stats["commits"] += 1
    if not ops:
        counts.add("commit", "", "", size, account)
        return
    share, rest = divmod(size, len(ops))
    blocks = None
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            stats["bad_ops"] += 1
            continue
        collection = str(op.get("path") or "").split("/", 1)[0]
        action = str(op.get("action") or "")
        counts.add("commit", collection, action, share + (rest if i == 0 else 0), account)
        stats["ops"] += 1
        if action not in ("create", "update"):
            continue
        link = op.get("cid")
        if blocks is None:
            try:
                blocks = car_blocks(body.get("blocks") or b"")
            except DecodeError:
                blocks = {}
                stats["bad_car"] += 1
        block = blocks.get(link.cid) if isinstance(link, Link) else None
        if block is None:
            stats["records_missing"] += 1
            continue
        stats["records_found"] += 1
        try:
            record = decode_one(block)
        except DecodeError:
            stats["records_undecodable"] += 1
            continue
        if not isinstance(record, dict) or record.get("$type") != collection:
            stats["records_of_another_type"] += 1


def count_jetstream(line: bytes, counts: Counts, own: bool = True) -> None:
    """Count one landed Jetstream event (one JSON line), if its own time falls in the hour being counted. An
    event whose fields have the wrong shape raises before anything is counted (count_part catches it)."""
    stats = counts.stats
    found = TIME_US.search(line, 0, 200)
    if found is None:
        if own:
            stats["no_time"] += 1
        return
    time_us = int(found.group(1))
    # A neighbour's part: an event outside the window cannot belong to this hour, so skip the JSON parse. The
    # hour's own parts are parsed whole, so an event that belongs to no hour that reads it is counted.
    if counts.index is not None and not own and not counts.window[0] <= time_us < counts.window[1]:
        return
    try:
        event = json.loads(line)
    except ValueError as error:
        if own:
            counts.undecodable(error)
        return
    if not isinstance(event, dict):
        if own:
            counts.undecodable(DecodeError("the line is not a JSON object"))
        return
    kind, account = event.get("kind"), event.get("did")
    if account is not None and not isinstance(account, str):
        raise DecodeError(f"the account is {type(account).__name__}, not text")
    if kind == "commit":
        commit = event.get("commit") or {}
        collection, action = commit.get("collection") or "", commit.get("operation") or ""
        key = ("c", account, commit.get("rev"), collection, commit.get("rkey"), action)
    elif kind in ("identity", "account"):
        inner = event.get(kind) or {}
        collection = action = ""
        key = (kind, account, inner.get("seq"), inner.get("time"))
    else:
        collection = action = ""
        key = ("other", line)
    # A commit belongs to the hour of its revision, as on the firehose. time_us is when Jetstream itself
    # processed the event: after a stall it stamps minutes of backlog with the minute it caught up.
    us = tid_us(commit.get("rev")) if kind == "commit" else None
    when = us if us is not None else time_us
    key_hash = hash(key)  # before the hour test: an unhashable field is undecodable in its own folder's hour
    if counts.index is not None and when // US_PER_HOUR != counts.index:
        if own:
            counts.outside_hour(when, time_us)
        return
    if not counts.first_time(key_hash):
        return
    size = len(line) + 1  # the newline, as the manifests count it
    counts.by_minute[when // 60_000_000 % 60] += 1
    if kind == "commit":
        stats["commits_by_revision" if us is not None else "commits_by_time_no_revision"] += 1
    stats["messages"] += 1
    stats["bytes"] += size
    if kind == "commit":
        stats["ops"] += 1
    else:
        stats[f"#{kind}"] += 1
    counts.add(str(kind or "unknown"), collection, action, size, account)


def count_event(count, message: bytes, counts: Counts, own: bool) -> None:
    """Count one event with `count` (count_firehose or count_jetstream). An event whose fields have the wrong
    shape is counted as undecodable by its own folder's hour, and the hour goes on."""
    try:
        count(message, counts, own)
    except MALFORMED as error:
        if own:
            counts.undecodable(error)


def count_part(feed: str, data: bytes, counts: Counts, own: bool = True) -> tuple[int, int]:
    """Count a decompressed part into `counts`; (messages in the part, their raw bytes) for the manifest check."""
    messages = size = 0
    if feed == "firehose":
        try:
            for frame in split_frames(data):
                messages += 1
                size += len(frame)
                count_event(count_firehose, frame, counts, own)
        except DecodeError:
            counts.stats["cut_off_parts"] += 1
    else:
        for line in data.split(b"\n"):
            if not line:
                continue
            messages += 1
            size += len(line) + 1
            count_event(count_jetstream, line, counts, own)
    return messages, size


# ---------- storage: gs://bucket/prefix or a local folder (the player scan's helpers) ----------

def list_files(uri: str, suffix: str = "") -> list[str]:
    from stream.player_scan import list_files as listing
    return listing(uri, suffix)


def read_bytes(uri: str) -> bytes:
    from stream.player_scan import read_bytes as reading
    return reading(uri)


def read_json(uri: str) -> dict | None:
    try:
        return json.loads(read_bytes(uri))
    except Exception:  # a missing manifest is reported, not fatal
        return None


def write_bytes(uri: str, data: bytes) -> None:
    from stream.player_scan import write_bytes as writing
    writing(uri, data)


def as_key(uri: str) -> str:
    """A location in the one form the patterns below match: a gs:// key as it is, a local path with / between
    folders (on Windows the listing returns backslashes)."""
    return uri if uri.startswith("gs://") else Path(uri).as_posix()


# ---------- one hour of one feed ----------

def part_opened(key: str) -> datetime | None:
    found = PART_NAME.search(key)
    return datetime.strptime(found.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc) if found else None


def manifest_of(landing: str, key: str) -> str:
    """landing/<source>/dt=D/hr=HH/<name><suffix> -> landing/_manifests/<source>/dt=D/<name>.json"""
    found = re.search(r"/([^/]+)/dt=(\d{4}-\d{2}-\d{2})/hr=\d{2}/([^/]+?)\.(?:frames|jsonl)\.gz$", as_key(key))
    if not found:
        raise ValueError(f"not a landed part: {key}")
    source, day, name = found.groups()
    return f"{as_key(landing).rstrip('/')}/_manifests/{source}/dt={day}/{name}.json"


def parts_for_hour(landing: str, feed: str, hour: datetime) -> tuple[list[str], set[str]]:
    """The parts that can hold events of `hour`: those landed in its folder and the neighbours whose window
    reaches into it. Returns (selected parts in time order, the ones in the hour's own folder)."""
    source, suffix = FEEDS[feed]
    keys = []
    for moment in (hour - timedelta(hours=1), hour, hour + timedelta(hours=1)):
        keys += [as_key(key) for key in
                 list_files(f"{landing.rstrip('/')}/{source}/dt={moment:%Y-%m-%d}/hr={moment:%H}", suffix)]
    timed = sorted((opened, key) for key in set(keys) if (opened := part_opened(key)) is not None)
    selected = [key for opened, key in timed if reads_part(hour, opened)]
    own_folder = f"/dt={hour:%Y-%m-%d}/hr={hour:%H}/"
    return selected, {key for key in selected if own_folder in key}


def completeness(hour: datetime, by_minute: list[int], received: set[str]) -> dict:
    """Is every event of the hour in the parts read? Judged by the events' own times, not by when they
    arrived: after a dropped connection both captures resume from their saved position and the feed sends
    the missed events again, minutes late, so a minute with nothing received loses nothing by itself.
    Complete when every minute of the hour holds at least MIN_MINUTE_SHARE of the hour's median minute,
    and the parts read go on receiving into the last minutes of the window, so late arrivals were read."""
    typical = sorted(by_minute)[len(by_minute) // 2]
    thin = [f"{hour + timedelta(minutes=m):%Y-%m-%dT%H:%M}" for m, n in enumerate(by_minute)
            if n < MIN_MINUTE_SHARE * typical or n == 0]
    end = hour + timedelta(hours=1) + PAD_AFTER
    tail = {f"{end - timedelta(minutes=m):%Y-%m-%dT%H:%M}" for m in range(1, TAIL_MINUTES + 1)}
    gaps = sorted(minutes_needed(hour) - received)
    return {"complete": typical > 0 and not thin and bool(tail & received), "thin_minutes": thin[:MAX_LISTED],
            "thin_minute_count": len(thin), "median_minute_events": typical,
            "received_into_window_end": bool(tail & received), "receive_gap_minutes": gaps[:MAX_LISTED],
            "receive_gap_minute_count": len(gaps), "events_by_minute": by_minute}


def minutes_needed(hour: datetime) -> set[str]:
    span = int((timedelta(hours=1) + PAD_AFTER).total_seconds() // 60)
    return {f"{hour + timedelta(minutes=m):%Y-%m-%dT%H:%M}" for m in range(span)}


def out_keys(feed: str, hour: datetime) -> tuple[str, str, str]:
    name = f"{feed}-{hour_key(hour)}"
    return (name, f"{OUT_SOURCE}/dt={hour:%Y-%m-%d}/hr={hour:%H}/{name}.jsonl.gz",
            f"_manifests/{OUT_SOURCE}/dt={hour:%Y-%m-%d}/{name}.json")


def decoded_complete(manifest_text: str | None) -> bool:
    """Does an hour's output manifest say it was decoded complete? An incomplete hour is decoded again: the
    parts it lacked may have landed since."""
    if not manifest_text:
        return False
    try:
        return bool(json.loads(manifest_text).get("complete"))
    except (ValueError, AttributeError):  # unreadable, or not a JSON object: decode the hour again
        return False


def decode_hour(job: tuple) -> dict:
    """Decode and count one hour of one feed, write its rows and manifest, and return the manifest."""
    landing, out, feed, hour_iso, force, task, tasks, run_id = job
    hour = datetime.fromisoformat(hour_iso)
    sink = open_sink(out)
    name, rows_key, manifest_key = out_keys(feed, hour)
    previous = sink.get_text(manifest_key)
    if not force and decoded_complete(previous):
        return {"feed": feed, "hour_utc": hour_key(hour), "skipped": True}
    if previous and not force:
        log.info("%s %s: decoded incomplete before, decoding it again", feed, hour_key(hour))
    started = time.monotonic()
    selected, own = parts_for_hour(landing, feed, hour)
    counts = Counts(hour)
    received, checked, matching, mismatched, without_manifest, gz_read = set(), 0, 0, [], 0, 0
    for key in selected:
        manifest = read_json(manifest_of(landing, key))
        if manifest is None:
            without_manifest += 1
        else:
            received.update(m["minute"] for m in manifest.get("minutes", []) if m.get("events"))
        raw = read_bytes(key)
        gz_read += len(raw)
        counts.part_opened = part_opened(key)
        messages, size = count_part(feed, gzip.decompress(raw), counts, own=key in own)
        if key in own and manifest is not None:
            checked += 1
            if (messages, size) == (manifest.get("events"), manifest.get("raw_bytes")):
                matching += 1
            elif len(mismatched) < MAX_LISTED:
                mismatched.append({"part": key.rsplit("/", 1)[-1], "messages": messages, "bytes": size,
                                   "manifest_events": manifest.get("events"),
                                   "manifest_raw_bytes": manifest.get("raw_bytes")})
    judged = completeness(hour, counts.by_minute, received)
    complete = bool(selected) and judged["complete"]
    # Each row names its decode: a redecoded hour's file has new contents, so Snowflake's COPY loads it again
    # beside the old rows, and warehouse/check.py keeps only the latest decode of each feed and hour.
    decoded_at = datetime.now(timezone.utc).isoformat()
    rows = [dict(row, run_id=run_id, decoded_at=decoded_at) for row in counts.rows(feed, complete)]
    body = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows).encode()
    with tempfile.NamedTemporaryFile(suffix=".jsonl.gz", delete=False) as handle:
        handle.write(gzip.compress(body, mtime=0))  # no timestamp in the header: the same rows, the same bytes
        local = handle.name
    try:
        sink.put(Path(local), rows_key)
        gz_bytes = os.path.getsize(local)
    finally:
        os.remove(local)
    stats = dict(counts.stats)
    if counts.seq_low is not None:
        # Not a count of lost messages: the span runs from the lowest to the highest relay sequence number kept
        # in this hour, and commits are kept by revision, not by relay order, so it also covers every message of
        # the neighbouring hours relayed in between (and any numbers the relay never used).
        stats["seq_span"] = counts.seq_high - counts.seq_low + 1
        stats["seqs_in_span_not_seen"] = stats["seq_span"] - len(counts.seen)
    if stats.get("undecodable"):
        log.warning("%s %s: %d events could not be counted, the first because %s", feed, hour_key(hour),
                    stats["undecodable"], "; ".join(counts.errors))
    if stats.get("out_of_window"):
        log.warning("%s %s: %d events in the hour's own parts belong to an hour that does not read them",
                    feed, hour_key(hour), stats["out_of_window"])
    manifest = {"source": OUT_SOURCE, "part": name, "key": rows_key, "events": len(rows), "raw_bytes": len(body),
                "gz_bytes": gz_bytes, "feed": feed, "hour_utc": f"{hour_key(hour)}:00:00Z", "complete": complete,
                **{k: v for k, v in judged.items() if k != "complete"},
                "parts_read": len(selected), "parts_in_hour_folder": len(own), "gz_bytes_read": gz_read,
                "parts_without_manifest": without_manifest, "parts_checked": checked,
                "parts_matching_manifest": matching, "parts_mismatched": mismatched, "stats": stats,
                "undecodable_examples": counts.errors, "seconds": round(time.monotonic() - started, 1),
                "task": task, "tasks": tasks, "run": run_id, "decoded_at": decoded_at,
                "finished_at": datetime.now(timezone.utc).isoformat()}
    sink.put_text(manifest_key, json.dumps(manifest))  # last: the manifest marks the hour done
    return manifest


# ---------- the job ----------

def parse_hours(text: str | None) -> list[int]:
    """"0-23", "13" or "9-11" -> the UTC hours of each day to decode."""
    if not text:
        return list(range(24))
    first, _, last = text.partition("-")
    hours = list(range(int(first), int(last or first) + 1))
    if not hours or hours[0] < 0 or hours[-1] > 23:
        raise ValueError(f"hours must lie in 0-23: {text!r}")
    return hours


def hours_between(start: date, end: date, hours: list[int]) -> list[datetime]:
    days = (end - start).days + 1
    if days < 1:
        raise ValueError("end is before start")
    return [datetime(d.year, d.month, d.day, h, tzinfo=timezone.utc)
            for d in (start + timedelta(days=i) for i in range(days)) for h in hours]


def shard(items: list, task: int, tasks: int) -> list:
    """Task `task` of `tasks` takes every tasks-th item, starting at its own index."""
    if not 0 <= task < tasks:
        raise ValueError(f"task {task} of {tasks}")
    return items[task::tasks]


def run(landing: str, out: str, start: date, end: date, hours: list[int] | None = None,
        feeds: tuple[str, ...] = tuple(FEEDS), workers: int | None = None, force: bool = False) -> dict:
    if re.search(r"(^|/)landing(/|$)", as_key(out).rstrip("/")):
        raise ValueError("--out must not be inside landing/: stream.profile would count these files as landed")
    task, tasks = int(os.environ.get("CLOUD_RUN_TASK_INDEX", 0)), int(os.environ.get("CLOUD_RUN_TASK_COUNT", 1))
    run_id = os.environ.get("CLOUD_RUN_EXECUTION") or f"local-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}"
    # every firehose hour first, then Jetstream's: dealt out in turn, each task gets as few of the slow firehose
    # hours as possible (hour by hour, an even task count would give the even tasks only firehose hours)
    pairs = [(feed, hour) for feed in feeds for hour in hours_between(start, end, hours or list(range(24)))]
    jobs = [(landing, out, feed, hour.isoformat(), force, task, tasks, run_id) for feed, hour in shard(pairs, task, tasks)]
    log.info("task %d of %d: %d feed-hours of %d", task + 1, tasks, len(jobs), len(pairs))
    started, results = time.monotonic(), []
    if (workers or 1) <= 1:
        results = [decode_hour(job) for job in jobs]
    else:
        with Pool(workers) as pool:
            results = list(pool.imap_unordered(decode_hour, jobs))
    for r in results:
        if r.get("skipped"):
            log.info("%s %s: already done, skipped", r["feed"], r["hour_utc"])
        else:
            log.info("%s %s: %s messages, %.2f GB raw, complete=%s, %d of %d parts match their manifests, "
                     "%d undecodable, %d out of window, %.0f s",
                     r["feed"], r["hour_utc"], f"{r['stats'].get('messages', 0):,}",
                     r["stats"].get("bytes", 0) / 1e9, r["complete"], r["parts_matching_manifest"],
                     r["parts_checked"], r["stats"].get("undecodable", 0), r["stats"].get("out_of_window", 0),
                     r["seconds"])
    decoded = [r for r in results if not r.get("skipped")]
    summary = {"run": run_id, "task": task, "tasks": tasks, "workers": workers or 1, "start": str(start),
               "end": str(end), "feed_hours": len(jobs), "skipped": len(results) - len(decoded),
               "undecodable": sum(r["stats"].get("undecodable", 0) for r in decoded),
               "out_of_window": sum(r["stats"].get("out_of_window", 0) for r in decoded),
               "seconds": round(time.monotonic() - started, 1),
               "finished_at": datetime.now(timezone.utc).isoformat()}
    write_bytes(f"{out.rstrip('/')}/_runs/firehose_decode/{run_id}/task-{task:03d}-of-{tasks:03d}.json",
                json.dumps(summary).encode())
    return summary


def check_part(path: str, manifest_path: str | None = None) -> dict:
    """Decode one landed part, count everything in it (every hour), and compare with its manifest."""
    feed = "firehose" if path.endswith(".frames.gz") else "jetstream"
    if manifest_path is None:
        found = re.match(r"(.*)/[^/]+/dt=\d{4}-\d{2}-\d{2}/hr=\d{2}/[^/]+$", as_key(path))
        manifest_path = manifest_of(found.group(1), path) if found else None
    started = time.monotonic()
    counts = Counts(None)
    raw = read_bytes(path)
    messages, size = count_part(feed, gzip.decompress(raw), counts)
    seconds = time.monotonic() - started
    manifest = read_json(manifest_path) if manifest_path else None
    result = {"part": path, "feed": feed, "messages": messages, "raw_bytes": size, "gz_bytes": len(raw),
              "manifest": manifest_path if manifest else None,
              "manifest_events": manifest.get("events") if manifest else None,
              "manifest_raw_bytes": manifest.get("raw_bytes") if manifest else None,
              "matches_manifest": (messages, size) == (manifest.get("events"), manifest.get("raw_bytes"))
              if manifest else None,
              "stats": dict(counts.stats), "undecodable_examples": counts.errors, "seconds": round(seconds, 2),
              "mb_per_second": round(size / 1e6 / seconds, 1) if seconds else None,
              "top": sorted(counts.rows(feed, True), key=lambda r: -r["events"])[:12]}
    return result


# ---------- the comparison, shared by the report and warehouse/check.py ----------

def compare_feeds(rows, tolerance: float = FEED_TOLERANCE, min_abs: int = MIN_ABS_DIFF,
                  collections: tuple[str, ...] = FEED_COLLECTIONS) -> dict:
    """Firehose against Jetstream for the posts, likes and reposts of every hour complete in both feeds.
    `rows`: dicts with feed, hour_utc, event_type, collection, action, events, complete."""
    cells = defaultdict(lambda: {"firehose": 0, "jetstream": 0})
    complete: dict[str, dict[str, bool]] = defaultdict(dict)
    for r in rows:
        hour, feed = str(r["hour_utc"])[:13], r["feed"]  # "2026-12-05T13"
        complete[hour][feed] = complete[hour].get(feed, True) and bool(r["complete"])
        if r["event_type"] == "commit" and r["collection"] in collections:
            cells[(hour, r["collection"], r["action"])][feed] += int(r["events"])
    hours = sorted(h for h, feeds in complete.items() if feeds.get("firehose") and feeds.get("jetstream"))
    compared, totals = [], defaultdict(lambda: {"firehose": 0, "jetstream": 0})
    for (hour, collection, action), n in sorted(cells.items()):
        if hour not in hours:
            continue
        diff = n["firehose"] - n["jetstream"]
        allowed = max(tolerance * n["jetstream"], min_abs)
        compared.append({"hour_utc": hour, "collection": collection, "action": action, "firehose": n["firehose"],
                         "jetstream": n["jetstream"], "diff": diff,
                         "share": diff / n["jetstream"] if n["jetstream"] else None, "within": abs(diff) <= allowed})
        for feed in ("firehose", "jetstream"):
            totals[(collection, action)][feed] += n[feed]
    worst = max(compared, key=lambda c: abs(c["share"] or 0), default=None)
    return {"hours": hours, "cells": compared, "worst": worst,
            "totals": [{"collection": c, "action": a, **n} for (c, a), n in sorted(totals.items())],
            "firehose": sum(c["firehose"] for c in compared), "jetstream": sum(c["jetstream"] for c in compared),
            "passed": bool(compared) and all(c["within"] for c in compared), "tolerance": tolerance,
            "min_abs": min_abs}


# ---------- the report ----------

def _short(collection: str) -> str:
    return collection.rsplit(".", 1)[-1] if collection else "(none)"


def report_markdown(manifests: list[dict], rows: list[dict], runs: list[dict]) -> str:
    done = [m for m in manifests if not m.get("skipped")]
    lines = ["# Bluesky's raw firehose, decoded and counted beside Jetstream", "",
             "`stream.firehose_decode` decodes the raw firehose that `mvm-firehose` lands (the relay's "
             "`com.atproto.sync.subscribeRepos` stream, untouched) and counts it by UTC hour, collection and "
             "action. It counts Jetstream, the JSON view of the same network that `mvm-capture` lands, the same "
             "way. Two independent feeds of one network should agree. Counts only: no account IDs or post text "
             "are kept. Generated by `python -m stream.firehose_decode summarize`.", ""]
    if not done:
        return "\n".join(lines + ["Nothing has been decoded yet.", ""])
    if runs:
        latest = max(runs, key=lambda r: r.get("finished_at", ""))["run"]  # by time: execution names are random
        these = [r for r in runs if r["run"] == latest]
        lines += [f"**Latest run** `{latest}`: {len(these)} of {these[0]['tasks']} tasks reported, "
                  f"{sum(r['feed_hours'] for r in these)} feed-hours ({sum(r['skipped'] for r in these)} already "
                  f"done and skipped), {these[0]['workers']} workers a task, longest task "
                  f"{max(r['seconds'] for r in these) / 60:.1f} minutes.", ""]
    lines += ["## What was decoded", "",
              "| Feed | Hours (complete) | Parts read | Messages kept | Raw GB in those hours | Repeats dropped | "
              "Undecodable | Out of window | Parts matching their manifest | Worker minutes |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for feed in FEEDS:
        part = [m for m in done if m["feed"] == feed]
        if not part:
            continue
        s = Counter()
        for m in part:
            s.update({k: v for k, v in m["stats"].items() if isinstance(v, int)})
        lines.append(f"| {feed} | {len(part)} ({sum(m['complete'] for m in part)}) | "
                     f"{sum(m['parts_read'] for m in part):,} | {s['messages']:,} | {s['bytes'] / 1e9:,.1f} | "
                     f"{s['duplicates']:,} | {s['undecodable']:,} | {s['out_of_window']:,} | "
                     f"{sum(m['parts_matching_manifest'] for m in part):,} of {sum(m['parts_checked'] for m in part):,} | "
                     f"{sum(m['seconds'] for m in part) / 60:,.1f} |")
    fire = Counter()
    for m in done:
        if m["feed"] == "firehose":
            fire.update({k: v for k, v in m["stats"].items() if isinstance(v, int)})
    if fire:
        lines += ["", f"Inside the firehose: {fire['commits']:,} commits holding {fire['ops']:,} operations; "
                  f"{fire['records_found']:,} created or updated records found in their commit's blocks, "
                  f"{fire['records_missing']:,} not found, {fire['records_of_another_type']:,} of another type than "
                  f"their collection; {fire['#identity']:,} #identity, {fire['#account']:,} #account and "
                  f"{fire['#sync']:,} #sync events. Parts read include the neighbours of each hour, so the boundary "
                  "parts are read twice; messages and bytes count each event once, in the hour of its own time. "
                  "Out of window: events in an hour's own parts that belong to an hour that does not read those "
                  "parts, so no hour counts them."]
    result = compare_feeds(rows)
    lines += ["", "## Firehose against Jetstream", ""]
    if not result["hours"]:
        return "\n".join(lines + ["No hour is complete in both feeds yet."] + _incomplete(done) + [""])
    lines += [f"{len(result['hours'])} hours complete in both feeds, {result['hours'][0]}:00 to "
              f"{result['hours'][-1]}:59 UTC. Allowed per hour and action: {result['tolerance']:.1%} of Jetstream's "
              f"count or {result['min_abs']} events, whichever is larger. "
              f"Result: **{'every hour within it' if result['passed'] else 'some hours outside it'}**.", "",
              "| Collection | Action | Jetstream | Firehose | Difference | Share |", "|---|---|---|---|---|---|"]
    for t in result["totals"]:
        diff = t["firehose"] - t["jetstream"]
        share = f"{diff / t['jetstream']:+.3%}" if t["jetstream"] else ""
        lines.append(f"| {_short(t['collection'])} | {t['action']} | {t['jetstream']:,} | {t['firehose']:,} | "
                     f"{diff:+,} | {share} |")
    w = result["worst"]
    if w:
        lines += ["", f"Largest difference in one hour: {_short(w['collection'])} {w['action']} at "
                  f"{w['hour_utc']}:00 UTC, {w['firehose']:,} against {w['jetstream']:,} "
                  f"({(w['share'] or 0):+.3%})."]
    outside = [c for c in result["cells"] if not c["within"]]
    if outside:
        lines += ["", "| Hour (UTC) | Collection | Action | Jetstream | Firehose | Share |", "|---|---|---|---|---|---|"]
        lines += [f"| {c['hour_utc']}:00 | {_short(c['collection'])} | {c['action']} | {c['jetstream']:,} | "
                  f"{c['firehose']:,} | {(c['share'] or 0):+.3%} |" for c in outside[:30]]
    return "\n".join(lines + _incomplete(done) + [""])


def _incomplete(done: list[dict]) -> list[str]:
    """The hours left out of the comparison, each with the minutes in which its parts received nothing."""
    bad = sorted((m for m in done if not m["complete"]), key=lambda m: (m["hour_utc"], m["feed"]))
    if not bad:
        return []
    lines = ["", f"Not compared: {len(bad)} feed-hours with a hole, a minute holding under "
             f"{MIN_MINUTE_SHARE:.0%} of the hour's median minute by the events' own times, or with parts that stop "
             f"receiving before {int(PAD_AFTER.total_seconds() // 60)} minutes past the hour.", "",
             "| Feed | Hour (UTC) | Thin minutes | First of them | Received to the window's end |", "|---|---|---|---|---|"]
    for m in bad[:30]:
        thin = m.get("thin_minutes", m.get("missing_minutes")) or []
        count = m.get("thin_minute_count", m.get("missing_minute_count", len(thin)))
        shown = ", ".join(x[11:] for x in thin[:6]) + (", ..." if count > 6 else "")
        tail = "yes" if m.get("received_into_window_end", True) else "no"
        lines.append(f"| {m['feed']} | {m['hour_utc'][:13]}:00 | {count} | {shown or '-'} | {tail} |")
    return lines + (["", f"... and {len(bad) - 30} more."] if len(bad) > 30 else [])


def summarize(out: str, write_repo: bool = True) -> str:
    out = out.rstrip("/")
    manifests = [m for p in list_files(f"{out}/_manifests/{OUT_SOURCE}", ".json") if (m := read_json(p))]
    rows = [json.loads(line) for p in list_files(f"{out}/{OUT_SOURCE}", ".jsonl.gz")
            for line in gzip.decompress(read_bytes(p)).splitlines() if line]
    runs = [r for p in list_files(f"{out}/_runs/firehose_decode", ".json") if (r := read_json(p))]
    text = report_markdown(manifests, rows, runs)
    if write_repo:
        (REPO / "reports").mkdir(exist_ok=True)
        (REPO / "reports" / "firehose_decode.md").write_text(text, encoding="utf-8")
    write_bytes(f"{out}/summary/firehose_decode.md", text.encode())
    return text


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("part", help="decode one landed part and compare it with its manifest")
    p.add_argument("path")
    p.add_argument("--manifest", default=None)
    r = sub.add_parser("run", help="decode and count hours of the firehose and Jetstream")
    r.add_argument("--landing", required=True, help="gs://BUCKET/landing, or a local folder")
    r.add_argument("--out", required=True, help="gs://BUCKET/derived, or a local folder (not inside landing/)")
    r.add_argument("--start", type=date.fromisoformat, required=True, help="first UTC day")
    r.add_argument("--end", type=date.fromisoformat, default=None, help="last UTC day (default: --start)")
    r.add_argument("--hours", default="0-23", help='UTC hours of each day: "0-23", "13" or "9-11"')
    r.add_argument("--feeds", default=",".join(FEEDS))
    r.add_argument("--workers", type=int, default=None)
    r.add_argument("--force", action="store_true", help="redo hours already decoded complete")
    s = sub.add_parser("summarize", help="write reports/firehose_decode.md from what the tasks wrote")
    s.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.command == "part":
        print(json.dumps(check_part(args.path, args.manifest), indent=2))
    elif args.command == "run":
        feeds = tuple(f for f in args.feeds.split(",") if f)
        unknown = set(feeds) - set(FEEDS)
        if unknown:
            parser.error(f"unknown feeds: {', '.join(sorted(unknown))}")
        run(args.landing, args.out, args.start, args.end or args.start, parse_hours(args.hours), feeds,
            args.workers, args.force)
    else:
        print(summarize(args.out))


if __name__ == "__main__":
    main()
