"""Bluesky Jetstream: every public event on the network, read as it happens.

Two outputs. `bluesky` is the stream exactly as received, one event per line. `bluesky_nfl` is
filtered as the events arrive: posts that name an NFL team, already parsed, plus every post
deletion (Bluesky's developer guidelines require honoring deletions, and a deletion does not
say what the post was about). The filtered stream is small enough to reach the dashboard in
minutes; the full stream is the lake.

The service remembers the time of the last event it has safely uploaded and asks Jetstream to
replay from there after a restart, so a redeploy leaves no hole in the data. Events around a
restart can arrive twice; they carry (did, rkey, time_us) and are de-duplicated in staging.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import asyncio
import json
import logging
import re

from stream.nfl_terms import ANY_TEAM, teams_in

_ANALYZER = None


def sentiment(text: str) -> float | None:
    """VADER's compound score, -1 (negative) to +1 (positive). A general-purpose lexicon: it reads
    "killed it" as negative, so it is a rough tone signal for comparing teams and windows, not a label."""
    global _ANALYZER
    try:
        if _ANALYZER is None:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
            _ANALYZER = SentimentIntensityAnalyzer()
        return round(_ANALYZER.polarity_scores(text)["compound"], 4)
    except ImportError:  # scoring is optional; capture never stops for it
        return None

log = logging.getLogger("stream.bluesky")

HOSTS = ["jetstream2.us-east.bsky.network", "jetstream1.us-east.bsky.network",
         "jetstream2.us-west.bsky.network", "jetstream1.us-west.bsky.network"]
POSTS = "app.bsky.feed.post"
CURSOR_KEY = "_state/bluesky_cursor"
REWIND_US = 5_000_000  # resume five seconds before the last event seen, as Jetstream's docs advise
# websockets waits 10 s for the server's close reply by default: all of Cloud Run's shutdown window after
# SIGTERM, which left no time to upload the open parts.
CLOSE_TIMEOUT_SECONDS = 1
TIME_US = re.compile(r'"time_us":\s*(\d+)')
POST_MARK = re.compile(r'"collection":\s*"app\.bsky\.feed\.post"')
DELETE_MARK = re.compile(r'"operation":\s*"delete"')


def url(host: str, collections: list[str], cursor: int | None) -> str:
    """The subscribe URL. No collections means every collection: the whole public event stream."""
    params = [f"wantedCollections={c}" for c in collections]
    if cursor:
        params.append(f"cursor={cursor}")
    return f"wss://{host}/subscribe" + ("?" + "&".join(params) if params else "")


def nfl_record(message: str) -> str | None:
    """The filtered-stream line for one raw event, or None if the event is not kept.

    Kept: a new post whose text names a team (with the teams it names), and any post deletion.
    """
    if not POST_MARK.search(message):
        return None
    is_delete = bool(DELETE_MARK.search(message))
    if not is_delete and not ANY_TEAM.search(message):
        return None  # the cheap test: no team word anywhere in the raw line, so skip the JSON parse
    try:
        event = json.loads(message)
        commit = event["commit"]
    except (ValueError, KeyError, TypeError):
        return None
    base = {"time_us": event.get("time_us"), "did": event.get("did"), "rkey": commit.get("rkey"),
            "operation": commit.get("operation")}
    if commit.get("operation") == "delete":
        return json.dumps(base, separators=(",", ":"))
    if commit.get("operation") != "create":
        return None
    record = commit.get("record") or {}
    text = record.get("text") or ""
    teams = teams_in(text)
    if not teams:
        return None
    base.update({"created_at": record.get("createdAt"), "langs": record.get("langs"), "text": text, "teams": teams,
                 "is_reply": "reply" in record, "sentiment": sentiment(text)})
    return json.dumps(base, separators=(",", ":"), ensure_ascii=False)


async def consume(raw_writer, nfl_writer, sink, collections: list[str], stop: asyncio.Event, connect=None,
                  hosts: list[str] | None = None) -> None:
    """Read the stream until `stop` is set, reconnecting to the next host whenever a connection drops."""
    if connect is None:
        import websockets

        connect = websockets.connect
    hosts = hosts or HOSTS
    saved = sink.get_text(CURSOR_KEY)
    cursor = int(saved) - REWIND_US if saved and saved.strip().isdigit() else None
    if cursor:
        log.info("resuming from saved position %s", cursor)
    attempt = 0
    while not stop.is_set():
        host = hosts[attempt % len(hosts)]
        try:
            async with connect(url(host, collections, cursor), max_size=2 ** 22,
                               close_timeout=CLOSE_TIMEOUT_SECONDS) as socket:
                log.info("connected to %s (%s)", host, ", ".join(collections) or "all collections")
                attempt = 0
                async for message in socket:
                    if isinstance(message, bytes):
                        message = message.decode("utf-8", "replace")
                    found = TIME_US.search(message, 0, 200)
                    time_us = int(found.group(1)) if found else None
                    raw_writer.write(message, time_us)
                    if nfl_writer is not None:
                        kept = nfl_record(message)
                        if kept:
                            nfl_writer.write(kept, time_us)
                    if time_us:
                        cursor = time_us - REWIND_US
                    if stop.is_set():
                        return
        except asyncio.CancelledError:
            raise
        except Exception as error:  # a dropped connection is routine: say so and move to the next host
            attempt += 1
            wait = min(30, 2 ** min(attempt, 5))
            log.warning("connection to %s ended (%s); trying the next host in %ss", host, error, wait)
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
