"""World news as GDELT publishes it, and the part of it that is about the NFL.

GDELT's Web News NGrams 3.0 is a public feed of online news from around the world, with no key and no
list file. About every 15 minutes it publishes one or two gzip files of JSON lines at

    https://data.gdeltproject.org/gdeltv3/webngrams/<YYYYMMDDHHMMSS>.webngrams.json.gz

named for the minute they were written. Only some minutes have a file (minutes 1 to 4 of a quarter hour on
the days sampled), so every minute is a candidate and a 404 means "no file for this minute".

What a file holds (read from real files, December 2026): ONE ROW PER WORD of every article, not one row
per article. A 704,175-row file held 1,405 articles.
    date   the file's own minute, the same on every row
    url    the article; an article's rows sit together in the file, sorted by word, not in reading order
    ngram  one word as written, punctuation attached
    pre    the seven words before it; post, up to seven words after it (fewer only at the article's end)
    pos    which tenth of the article the word is in: 0, 10, ... 90 (an article's last words are all 90)
    lang   the article's language code
    type   1, or 2 on languages written without spaces (zh, ja, th), where a row is one character
Almost no row has a short `pre`, so an article's first seven words seem to have no row of their own and
appear only as the context of the rows after them. An article cannot be read back in order, but every
word comes with a 15-word window around it.

Two streams land from it, under the SOURCE FILE's own UTC day and hour (history lands under its own day):
    gdelt_news/dt=YYYY-MM-DD/hr=HH/<stamp>.webngrams.json.gz    the file, byte for byte as published
    gdelt_nfl/dt=YYYY-MM-DD/hr=HH/gdelt_nfl-<stamp>.jsonl.gz    every row of every article about the NFL
    _manifests/<stream>/dt=YYYY-MM-DD/<stream>-<stamp>.json     written last: its presence means "landed"
A stamp whose manifest exists is never fetched again, so every run can be stopped and repeated.

Which articles are "about the NFL" is decided generously, because scanning the history again is expensive
and a stricter rule can be applied later in SQL. An article is kept if ANY of its rows gives a reason:
    nfl_word   the word NFL, in capitals, anywhere in the row
    nfl_url    "nfl" in the address with no letter on either side (/nfl/, nfl.com, nfl-draft, nfl2026)
    team_name  a club's full name ("Kansas City Chiefs", or all capitals) in the row's text
    team_site  the article is on one of the 32 clubs' own sites (bengals.com), which often say neither
Every kept row carries `why`, the reasons its ARTICLE was kept, beside `file` (the stamp), `teams` (the
nicknames in its 15-word window, by stream/nfl_terms.py) and `sentiment` (VADER's tone of that window, only
where a team is named). A nickname alone is never a reason: "Giants" is a baseball team as often as not.

Manifests have the fields stream/sink.py writes, in the file's own time: opened_at, closed_at and the event
times are the stamp, and `minutes` spreads the file's rows evenly over the 15 minutes of its quarter hour
(a file is one batch; the shape inside a quarter hour is not measured). That way stream/profile.py reports
the true rate per day. `landed_at` is the wall clock.

Run: python -m stream.gdelt live --sink gs://BUCKET/landing       always on (Cloud Run service), both streams
     python -m stream.gdelt backfill --sink gs://BUCKET/landing --start 2025-06-01 --end 2026-12-08
                                                                 history (Cloud Run job), gdelt_nfl only
`live` is a service and not a job on a timer because a timer needs an IAM grant an Editor cannot make.
GDELT's terms: free for any use, with a citation of the GDELT Project.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import asyncio
import base64
import gzip
import hashlib
import json
import logging
import math
import os
import random
import re
import signal
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

from stream.bluesky import sentiment
from stream.nfl_terms import teams_in
from stream.sink import open_sink, utc_now

log = logging.getLogger("stream.gdelt")

BASE = "https://data.gdeltproject.org/gdeltv3/webngrams"
CLIENT_NAME = "news-collector/1.0"  # generic on purpose: nothing about the project or its people goes to GDELT
NEWS, NFL = "gdelt_news", "gdelt_nfl"
QUARTER_MINUTES = 15  # GDELT's publishing cycle
ATTEMPTS = 4  # tries per request
RETRY_SECONDS = 2.0  # the wait after the first failed try; it doubles each time
RETRY_AFTER_MAX_SECONDS = 60.0  # the longest wait a refusal's own Retry-After is allowed to ask for
TIMEOUT_SECONDS = (10, 120)  # to connect, and between two reads
PROBE_THREADS = 8  # "is there a file for this minute?" is asked for several minutes at once
MAX_ROW_BYTES = 1 << 20  # a row is about 330 bytes; a "row" longer than this is read in pieces, never whole
UNREADABLE_SHARE = 0.05  # of a kept article's rows: above this the file is not landed, it is reported
TASK_STAGGER_SECONDS = 3  # history tasks start this far apart, so their first bursts of questions do not pile up
LIVE_POLL_SECONDS = 300
LIVE_RECENT_MINUTES = 60  # every pass looks this far back
LIVE_DEEP_MINUTES = 24 * 60  # the first pass and one every few hours look this far back: late files, restarts
LIVE_DEEP_EVERY_SECONDS = 3 * 3600
LIVE_FILE_TRIES = 3  # passes in which one file may fail before it is left until the next long look back
HISTORY_MAX_FAILED_FILES = 20  # a history task stops once this many files could not be landed: something is wrong
SHUTDOWN_WAIT_SECONDS = 3  # of Cloud Run's 10 s after SIGTERM

# nflverse team code -> the club's full name, and its own site. stream/nfl_terms.py holds nicknames only.
TEAM_NAMES = {
    "ARI": "Arizona Cardinals", "ATL": "Atlanta Falcons", "BAL": "Baltimore Ravens", "BUF": "Buffalo Bills",
    "CAR": "Carolina Panthers", "CHI": "Chicago Bears", "CIN": "Cincinnati Bengals", "CLE": "Cleveland Browns",
    "DAL": "Dallas Cowboys", "DEN": "Denver Broncos", "DET": "Detroit Lions", "GB": "Green Bay Packers",
    "HOU": "Houston Texans", "IND": "Indianapolis Colts", "JAX": "Jacksonville Jaguars", "KC": "Kansas City Chiefs",
    "LV": "Las Vegas Raiders", "LAC": "Los Angeles Chargers", "LA": "Los Angeles Rams", "MIA": "Miami Dolphins",
    "MIN": "Minnesota Vikings", "NE": "New England Patriots", "NO": "New Orleans Saints", "NYG": "New York Giants",
    "NYJ": "New York Jets", "PHI": "Philadelphia Eagles", "PIT": "Pittsburgh Steelers", "SF": "San Francisco 49ers",
    "SEA": "Seattle Seahawks", "TB": "Tampa Bay Buccaneers", "TEN": "Tennessee Titans", "WAS": "Washington Commanders",
}
TEAM_SITES = {
    "ARI": "azcardinals.com", "ATL": "atlantafalcons.com", "BAL": "baltimoreravens.com", "BUF": "buffalobills.com",
    "CAR": "panthers.com", "CHI": "chicagobears.com", "CIN": "bengals.com", "CLE": "clevelandbrowns.com",
    "DAL": "dallascowboys.com", "DEN": "denverbroncos.com", "DET": "detroitlions.com", "GB": "packers.com",
    "HOU": "houstontexans.com", "IND": "colts.com", "JAX": "jaguars.com", "KC": "chiefs.com",
    "LV": "raiders.com", "LAC": "chargers.com", "LA": "therams.com", "MIA": "miamidolphins.com",
    "MIN": "vikings.com", "NE": "patriots.com", "NO": "neworleanssaints.com", "NYG": "giants.com",
    "NYJ": "newyorkjets.com", "PHI": "philadelphiaeagles.com", "PIT": "steelers.com", "SF": "49ers.com",
    "SEA": "seahawks.com", "TB": "buccaneers.com", "TEN": "tennesseetitans.com", "WAS": "commanders.com",
}
REASONS = ("nfl_word", "nfl_url", "team_name", "team_site")  # the order `why` lists them in

NFL_WORD = re.compile(rb"\bNFL\b")
NFL_IN_URL = re.compile(rb"(?<![a-z])nfl(?![a-z])")  # tested on the lower-cased address
# Title case and all capitals only. A pattern that ignores case reads the same file 20 times slower, and on
# three real files it kept exactly the same articles.
TEAM_NAME = re.compile("|".join(list(TEAM_NAMES.values())
                                + [name.upper() for name in TEAM_NAMES.values()]).encode())
ROW_HINT = re.compile(b"NFL|" + TEAM_NAME.pattern)  # one cheap test per row; the exact tests run only on a hit
SITE_ENDINGS = tuple(f".{site}".encode() for site in TEAM_SITES.values())
URL_FIELD = re.compile(rb'"url":\s*"((?:[^"\\]|\\.)*)"')


class Unavailable(Exception):
    """GDELT answered with a server error, or sent something other than the file: worth another try."""

    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = retry_after  # seconds the answer itself asked us to wait, 0 when it named none


def retry_after_seconds(response) -> float:
    """The wait a refusal asks for in its Retry-After header, in seconds and capped; 0 when it names none
    (or names a date, which is not worth parsing for a wait this short)."""
    try:
        asked = float(response.headers.get("Retry-After") or 0)
    except (TypeError, ValueError):
        return 0.0
    return min(max(asked, 0.0), RETRY_AFTER_MAX_SECONDS) if math.isfinite(asked) else 0.0


# ---------- names and times ----------
def stamp_of(moment: datetime) -> str:
    """The file name GDELT uses for a UTC minute."""
    return f"{moment:%Y%m%d%H%M}00"


def moment_of(stamp: str) -> datetime:
    """The UTC minute a file name stands for."""
    return datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)


def minutes_between(start: datetime, end: datetime) -> list[datetime]:
    """Every whole UTC minute from start to end, both included, oldest first."""
    first = start.replace(second=0, microsecond=0)
    if first < start:
        first += timedelta(minutes=1)
    count = int((end - first).total_seconds() // 60) + 1
    return [first + timedelta(minutes=step) for step in range(max(count, 0))]


def part_key(stream: str, stamp: str) -> str:
    """Where a stream's part for one source file lands: under the file's own day and hour."""
    moment = moment_of(stamp)
    name = f"{stamp}.webngrams.json.gz" if stream == NEWS else f"{stream}-{stamp}.jsonl.gz"
    return f"{stream}/dt={moment:%Y-%m-%d}/hr={moment:%H}/{name}"


def manifest_key(stream: str, stamp: str) -> str:
    return f"_manifests/{stream}/dt={moment_of(stamp):%Y-%m-%d}/{stream}-{stamp}.json"


def landed(sink, stream: str, day: date) -> set[str]:
    """The stamps of one UTC day whose manifest is in the sink: the files of that day that are done."""
    prefix = f"_manifests/{stream}/dt={day:%Y-%m-%d}/{stream}-"
    return {key[len(prefix):-len(".json")] for key in sink.keys(prefix) if key.endswith(".json")}


# ---------- GDELT's file server ----------
class Gdelt:
    """GDELT's file server: one connection pool, a generic client name, a growing wait between tries."""

    def __init__(self, base: str = BASE, session: requests.Session | None = None, sleep=time.sleep,
                 jitter=random.uniform):
        self.base, self.sleep, self.jitter = base, sleep, jitter
        self.session = session or self.new_session()

    @staticmethod
    def new_session() -> requests.Session:
        session = requests.Session()
        # identity: the bytes on the wire are the bytes of the file, never a re-compressed copy
        session.headers.update({"User-Agent": CLIENT_NAME, "Accept-Encoding": "identity"})
        session.mount("https://", HTTPAdapter(pool_maxsize=PROBE_THREADS))
        return session

    def url(self, stamp: str) -> str:
        return f"{self.base}/{stamp}.webngrams.json.gz"

    def attempt(self, action, what: str):
        """Run one request up to ATTEMPTS times. Network errors and server errors are tried again; a 404 is an
        answer, not an error, and any other refusal is raised at once."""
        for number in range(1, ATTEMPTS + 1):
            try:
                return action()
            except (requests.RequestException, Unavailable) as error:
                if number == ATTEMPTS:
                    raise
                wait = RETRY_SECONDS * 2 ** (number - 1)
                # at least what the answer asked for, plus a random extra so many tasks never retry in step
                wait = max(wait, getattr(error, "retry_after", 0.0)) + self.jitter(0, wait / 2)
                log.warning("%s failed (%s); try %d of %d in %.0f s", what, error, number + 1, ATTEMPTS, wait)
                self.sleep(wait)

    @staticmethod
    def check(response) -> None:
        if response.status_code >= 500 or response.status_code == 429:
            raise Unavailable(f"HTTP {response.status_code}", retry_after_seconds(response))
        if response.status_code != 200:
            raise RuntimeError(f"GDELT answered HTTP {response.status_code} for {response.url}")

    def size(self, stamp: str) -> int | None:
        """The stored size of the file published for this minute, or None when there is none."""
        def ask() -> int | None:
            response = self.session.head(self.url(stamp), timeout=TIMEOUT_SECONDS, allow_redirects=True)
            if response.status_code == 404:
                return None
            self.check(response)
            return int(response.headers.get("Content-Length") or 0)
        return self.attempt(ask, f"asking for {stamp}")

    def download(self, stamp: str, target: Path) -> bool:
        """Write the file published for this minute to `target`, byte for byte. False when there is none.
        The length and Google's MD5 of the stored file are checked, so a cut-off download is tried again."""
        def fetch() -> bool:
            with self.session.get(self.url(stamp), stream=True, timeout=TIMEOUT_SECONDS) as response:
                if response.status_code == 404:
                    return False
                self.check(response)
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise Unavailable(f"sent as {response.headers['Content-Encoding']}, not as stored")
                digest, received = hashlib.md5(), 0
                with open(target, "wb") as out:
                    for chunk in response.iter_content(1 << 20):
                        out.write(chunk)
                        digest.update(chunk)
                        received += len(chunk)
                expected = response.headers.get("Content-Length")
                if expected is not None and int(expected) != received:
                    raise Unavailable(f"{received} bytes of {expected}")
                stored = re.search(r"md5=([A-Za-z0-9+/=]+)", response.headers.get("x-goog-hash", ""))
                if stored and stored.group(1) != base64.b64encode(digest.digest()).decode():
                    raise Unavailable("the bytes do not match the stored file's MD5")
                return True
        return self.attempt(fetch, f"downloading {stamp}")


# ---------- which articles are about the NFL ----------
def url_reasons(url: bytes) -> set[str]:
    """The reasons an article's address alone gives for keeping it."""
    lowered = url.lower()
    reasons = set()
    if NFL_IN_URL.search(lowered):
        reasons.add("nfl_url")
    pieces = lowered.split(b"/", 3)  # scheme, "", host, path
    host = pieces[2].split(b":")[0] if len(pieces) > 2 else b""
    if (b"." + host).endswith(SITE_ENDINGS):
        reasons.add("team_site")
    return reasons


@dataclass
class Scan:
    """What one read of a published file found: its size, and every article with its reasons (none for most)."""
    rows: int = 0
    raw_bytes: int = 0
    rows_without_url: int = 0
    articles: dict[bytes, set[str]] = field(default_factory=dict)

    def nfl_articles(self) -> dict[bytes, list[str]]:
        """The kept articles, each with its reasons in REASONS order."""
        return {url: [reason for reason in REASONS if reason in reasons]
                for url, reasons in self.articles.items() if reasons}

    def reason_counts(self) -> dict[str, int]:
        """Articles per reason (an article with two reasons counts under both)."""
        counts = Counter(reason for reasons in self.articles.values() for reason in reasons)
        return {reason: counts[reason] for reason in REASONS}


def bounded_rows(rows):
    """A gzip file's rows, none longer than MAX_ROW_BYTES. A broken file that is one endless line arrives as
    many pieces instead of filling memory; the pieces have no address or are not JSON, so both reads count
    them as unreadable, and count them the same way."""
    return iter(partial(rows.readline, MAX_ROW_BYTES), b"")


def find_nfl_articles(published: Path) -> Scan:
    """Pass 1: read every row once, as bytes with no JSON parsing, and note each article and its reasons.

    An article's rows sit together and the address is a row's last field, so "same article as the row
    before" is one comparison of the row's ending; the address is only searched for when that fails. If GDELT
    ever orders rows or fields differently this stays correct and only gets slower."""
    scan = Scan()
    tail, reasons = None, None  # tail None: no article in hand, so the next row's address is always looked for
    with gzip.open(published, "rb") as rows:
        for row in bounded_rows(rows):
            scan.rows += 1
            scan.raw_bytes += len(row)
            if tail is None or not row.endswith(tail):
                found = URL_FIELD.search(row)
                if found is None:
                    scan.rows_without_url += 1
                    tail, reasons = None, None
                    continue
                tail = row[found.start():]
                url = found.group(1)
                reasons = scan.articles.get(url)
                if reasons is None:
                    reasons = scan.articles[url] = url_reasons(url)
            if ROW_HINT.search(row):
                if NFL_WORD.search(row):
                    reasons.add("nfl_word")
                if TEAM_NAME.search(row):
                    reasons.add("team_name")
    return scan


def nfl_row(row: bytes, stamp: str, why: list[str]) -> str | None:
    """One gdelt_nfl line: the row as GDELT wrote it, plus the file it came from, why its article was kept,
    the teams its 15-word window names and, where it names one, the tone of that window. None when the row
    is not a JSON object."""
    try:
        record = json.loads(row)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    window = " ".join(str(record.get(part) or "") for part in ("pre", "ngram", "post"))
    teams = teams_in(window)
    record.update({"file": stamp, "why": why, "teams": teams, "sentiment": sentiment(window) if teams else None})
    return json.dumps(record, separators=(",", ":"), ensure_ascii=False)


def write_nfl_rows(published: Path, kept: dict[bytes, list[str]], stamp: str, target: Path) -> Counter:
    """Pass 2: write every row of the kept articles to a gzip part, and count where every row went:
    rows = kept + not_kept + unreadable (no address, or a kept article's row that is not JSON or could not be
    tagged). `repaired` counts kept rows holding half of a two-part character (an emoji cut at a word's edge),
    which cannot be written as UTF-8: the row is kept and that half is written as "?"."""
    counts = Counter(rows=0, kept=0, not_kept=0, unreadable=0, repaired=0, raw_bytes=0)
    tail, why = None, None
    with gzip.open(published, "rb") as rows, gzip.open(target, "wb", compresslevel=6) as out:
        for row in bounded_rows(rows):
            counts["rows"] += 1
            if tail is None or not row.endswith(tail):
                found = URL_FIELD.search(row)
                if found is None:
                    counts["unreadable"] += 1
                    tail, why = None, None
                    continue
                tail = row[found.start():]
                why = kept.get(found.group(1))
            if why is None:
                counts["not_kept"] += 1
                continue
            try:
                line = nfl_row(row, stamp, why)
            except Exception:  # one odd row must never cost the whole file; it is counted, and the first is shown
                if not counts["untagged"]:
                    log.exception("%s: a kept row could not be tagged; such rows are counted as unreadable", stamp)
                counts["untagged"] += 1
                line = None
            if line is None:
                counts["unreadable"] += 1
                continue
            try:
                data = line.encode("utf-8")
            except UnicodeEncodeError:
                data = line.encode("utf-8", errors="replace")
                counts["repaired"] += 1
            out.write(data)
            out.write(b"\n")
            counts["kept"] += 1
            counts["raw_bytes"] += len(data) + 1
    return counts


# ---------- landing ----------
def quarter_hour_minutes(stamp: str, events: int, raw_bytes: int) -> list[dict]:
    """A file's rows and bytes spread evenly over the 15 minutes of its quarter hour, in the manifest's
    per-minute form. The sums are exact; the shape inside the quarter hour is not measured."""
    moment = moment_of(stamp)
    start = moment - timedelta(minutes=moment.minute % QUARTER_MINUTES)
    minutes = []
    for step in range(QUARTER_MINUTES):
        share_events = events // QUARTER_MINUTES + (1 if step < events % QUARTER_MINUTES else 0)
        share_bytes = raw_bytes // QUARTER_MINUTES + (1 if step < raw_bytes % QUARTER_MINUTES else 0)
        if share_events or share_bytes:
            minutes.append({"minute": f"{start + timedelta(minutes=step):%Y-%m-%dT%H:%M}", "events": share_events,
                            "raw_bytes": share_bytes})
    return minutes


def land(sink, stream: str, stamp: str, part: Path, events: int, raw_bytes: int, counts: dict) -> dict:
    """Upload one part and then its manifest, in that order: a manifest never points at nothing, and a
    manifest that exists means the file is done for this stream."""
    moment = moment_of(stamp)
    event_us = int(moment.timestamp()) * 1_000_000
    key = part_key(stream, stamp)
    manifest = {"source": stream, "part": f"{stream}-{stamp}", "events": events, "raw_bytes": raw_bytes,
                "gz_bytes": part.stat().st_size, "opened_at": moment.isoformat(), "closed_at": moment.isoformat(),
                "first_event_us": event_us, "last_event_us": event_us,
                "minutes": quarter_hour_minutes(stamp, events, raw_bytes), "landed_at": utc_now().isoformat(),
                "file": stamp, **counts, "key": key}
    sink.put(part, key)
    sink.put_text(manifest_key(stream, stamp), json.dumps(manifest))
    return manifest


def collect(sink, source: Gdelt, stamp: str, streams: tuple[str, ...], tmp_dir: str | None = None) -> dict | None:
    """Fetch the file published for one minute and land the given streams from it. Returns each landed
    stream's manifest, or None when GDELT has no file for that minute."""
    with tempfile.TemporaryDirectory(prefix="gdelt-", dir=tmp_dir) as folder:
        published = Path(folder) / f"{stamp}.webngrams.json.gz"
        if not source.download(stamp, published):
            return None
        started = time.monotonic()
        scan = find_nfl_articles(published)
        kept = scan.nfl_articles()
        found = {"rows_read": scan.rows, "articles": len(scan.articles), "nfl_articles": len(kept),
                 "reasons": scan.reason_counts(), "published_gz_bytes": published.stat().st_size,
                 "published_raw_bytes": scan.raw_bytes}
        manifests = {}
        if NFL in streams:
            part = Path(folder) / f"{NFL}-{stamp}.jsonl.gz"
            wrote = write_nfl_rows(published, kept, stamp, part)
            if wrote["rows"] != scan.rows:
                raise RuntimeError(f"{stamp}: the two reads disagree, {scan.rows} rows then {wrote['rows']}")
            lost = wrote["unreadable"] - scan.rows_without_url  # rows of kept articles that could not be written
            if lost > 20 and lost > UNREADABLE_SHARE * (wrote["kept"] + lost):
                raise RuntimeError(f"{stamp}: {lost} of {wrote['kept'] + lost} rows of kept articles could not be "
                                   "written; the file is left un-landed so the cause can be found")
            manifests[NFL] = land(sink, NFL, stamp, part, wrote["kept"], wrote["raw_bytes"],
                                  {**found, "rows_not_kept": wrote["not_kept"], "rows_unreadable": wrote["unreadable"],
                                   "rows_repaired": wrote["repaired"]})
            if wrote["unreadable"]:
                log.warning("%s: %d rows could not be read (%d with no address) and are in no gdelt_nfl part",
                            stamp, wrote["unreadable"], scan.rows_without_url)
        if NEWS in streams:
            manifests[NEWS] = land(sink, NEWS, stamp, published, scan.rows, scan.raw_bytes,
                                   {**found, "rows_unreadable": scan.rows_without_url})
        kept_rows = manifests[NFL]["events"] if NFL in manifests else None
        log.info("%s: %d rows read, %d articles, %d NFL articles %s, %s rows kept, %.1f MB stored, %.0f MB raw, "
                 "%.1f s, landed %s", stamp, scan.rows, len(scan.articles), len(kept), json.dumps(found["reasons"]),
                 "no new" if kept_rows is None else kept_rows, found["published_gz_bytes"] / 1e6,
                 scan.raw_bytes / 1e6, time.monotonic() - started, " and ".join(manifests))
        return manifests


def is_published(source: Gdelt, stamp: str) -> bool | None:
    """Does GDELT have a file for this minute? None when the question itself failed after its retries, so
    one unreachable minute cannot end a whole pass."""
    try:
        return source.size(stamp) is not None
    except Exception as error:
        log.warning("could not ask GDELT for %s: %s", stamp, error)
        return None


def collect_counted(sink, source: Gdelt, stamp: str, streams: tuple[str, ...], tmp_dir: str | None) -> Counter:
    """collect(), as counts for a pass's totals. A file that cannot be landed is logged and counted as failed:
    it has no manifest, so the next run tries it again."""
    try:
        manifests = collect(sink, source, stamp, streams, tmp_dir)
    except Exception:
        log.exception("could not land %s; it stays un-landed and is tried again next time", stamp)
        return Counter(failed=1)
    if manifests is None:  # gone between the question and the download
        return Counter(no_file=1)
    counts = Counter(files=1)
    for stream, manifest in manifests.items():
        counts.update({f"{stream}_files": 1, f"{stream}_events": manifest["events"],
                       f"{stream}_raw_bytes": manifest["raw_bytes"], f"{stream}_gz_bytes": manifest["gz_bytes"],
                       f"{stream}_rows_unreadable": manifest.get("rows_unreadable", 0)})
    return counts


def land_minutes(sink, source: Gdelt, moments: list[datetime], streams: tuple[str, ...],
                 tmp_dir: str | None = None, halted: threading.Event | None = None,
                 failures: Counter | None = None, max_failed: int | None = None) -> Counter:
    """Land, in the order given, every published file among these minutes that is not landed yet for every
    stream asked for. A minute already landed costs nothing: it is neither asked for nor fetched.

    `failures` (the live service passes one) counts, per file, the passes in which it could not be landed. A
    file that has failed LIVE_FILE_TRIES times is skipped and counted as given_up, so one broken file is not
    fetched again on every pass; whoever owns the counter decides when to forget it.

    `failed` counts every minute that is still owed; `unanswered` is the part of it where GDELT could not even
    be asked whether a file exists. Once more than `max_failed` files could not be landed, the rest are left
    for next time: many failures in a row mean something is wrong, and reading on would only repeat it."""
    now = utc_now()
    moments = [moment for moment in moments if moment <= now]
    done = {(stream, day): landed(sink, stream, day)
            for stream in streams for day in {moment.date() for moment in moments}}
    wanted, given_up = [], 0
    for moment in moments:
        stamp = stamp_of(moment)
        missing = tuple(stream for stream in streams if stamp not in done[(stream, moment.date())])
        if not missing:
            continue
        if failures is not None and failures[stamp] >= LIVE_FILE_TRIES:
            given_up += 1
            continue
        wanted.append((stamp, missing))
    totals = Counter(minutes=len(moments), already_landed=len(moments) - len(wanted) - given_up)
    if given_up:
        totals["given_up"] = given_up
    with ThreadPoolExecutor(PROBE_THREADS) as pool:
        published = list(pool.map(lambda want: is_published(source, want[0]), wanted))
    for (stamp, missing), there in zip(wanted, published):
        too_many_failed = max_failed is not None and totals["failed"] - totals["unanswered"] > max_failed
        if there is None:
            totals["failed"] += 1
            totals["unanswered"] += 1
        elif not there:
            totals["no_file"] += 1
        elif too_many_failed or (halted is not None and halted.is_set()):
            totals["left_for_next_time"] += 1
        else:
            counts = collect_counted(sink, source, stamp, missing, tmp_dir)
            if failures is not None and counts["failed"]:
                failures[stamp] += 1
                if failures[stamp] == LIVE_FILE_TRIES:
                    log.error("%s could not be landed in %d passes; it is left until the next long look back and "
                              "has no manifest, so nothing claims it landed", stamp, LIVE_FILE_TRIES)
            totals.update(counts)
    return totals


# ---------- history ----------
def parse_moment(text: str, end_of_day: bool = False) -> datetime:
    """A UTC date (2025-06-01) or date and time (2026-12-06T17:15). A bare date as an end means its last minute."""
    moment = datetime.fromisoformat(text)
    moment = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    if end_of_day and len(text.strip()) == len("2025-06-01"):
        moment += timedelta(hours=23, minutes=59)
    return moment


def task_days(start: datetime, end: datetime, task: int, tasks: int) -> list[date]:
    """The UTC days from start to end that one Cloud Run job task scans: newest first and interleaved, so
    every task begins on recent days and together the tasks cover each day exactly once."""
    days = [end.date() - timedelta(days=back) for back in range((end.date() - start.date()).days + 1)]
    # counted from the start, so tasks that read "now" a moment apart (or a task retried the next day) agree
    return [day for day in days if (day - start.date()).days % tasks == task]


def day_minutes(day: date, start: datetime, end: datetime) -> list[datetime]:
    """The minutes of one UTC day that lie between start and end, newest first."""
    first = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return minutes_between(max(first, start), min(first + timedelta(hours=23, minutes=59), end))[::-1]


def backfill(sink, source: Gdelt, start: datetime, end: datetime, tmp_dir: str | None = None,
             stream: str = NFL) -> Counter:
    """Land one stream for every published file from start to end that is not landed for it yet: gdelt_nfl
    (the rows of NFL articles) or gdelt_news (the file as published)."""
    if end < start:
        raise ValueError(f"the span ends ({end:%Y-%m-%d %H:%M}) before it starts ({start:%Y-%m-%d %H:%M})")
    task, tasks = int(os.environ.get("CLOUD_RUN_TASK_INDEX", 0)), int(os.environ.get("CLOUD_RUN_TASK_COUNT", 1))
    days = task_days(start, end, task, tasks)
    time.sleep(task * TASK_STAGGER_SECONDS)
    log.info("task %d of %d: %d days, %s back to %s, into %s", task + 1, tasks, len(days),
             days[0] if days else "-", days[-1] if days else "-", sink)
    totals = Counter()
    for number, day in enumerate(days, 1):
        started = time.monotonic()
        counts = land_minutes(sink, source, day_minutes(day, start, end), (stream,), tmp_dir,
                              max_failed=HISTORY_MAX_FAILED_FILES)
        totals.update(counts)
        could_not_land = totals["failed"] - totals["unanswered"]
        if could_not_land > HISTORY_MAX_FAILED_FILES:
            raise RuntimeError(f"{could_not_land} files could not be landed; this task stops so the cause can be "
                               "found. Files already landed are kept, and a rerun skips them.")
        log.info("%s done (%d of %d days) in %.0f s: %d files landed, %d landed before, %d failed, %d %s rows, "
                 "%.1f MB raw, %.1f MB stored", day, number, len(days), time.monotonic() - started, counts["files"],
                 counts["already_landed"], counts["failed"], counts[f"{stream}_events"], stream,
                 counts[f"{stream}_raw_bytes"] / 1e6, counts[f"{stream}_gz_bytes"] / 1e6)
    log.info("task %d done: %s", task + 1, json.dumps(totals))
    return totals


# ---------- the always-on service ----------
def look_back_start(now: datetime, deep: bool, covered_until: datetime | None) -> datetime:
    """Where a live pass starts: an hour back, or a day back on a long look back. Further when the last clean
    pass is older than that (a long pass must not leave a gap behind it), but never further than a long look
    back, so a file that fails on every pass cannot make the passes grow without end."""
    start = now - timedelta(minutes=LIVE_DEEP_MINUTES if deep else LIVE_RECENT_MINUTES)
    if covered_until is not None:
        start = min(start, covered_until - timedelta(minutes=LIVE_RECENT_MINUTES))
    return max(start, now - timedelta(minutes=LIVE_DEEP_MINUTES))


class Live:
    """Follows GDELT as it publishes: both streams, every few minutes, with a health page for Cloud Run."""

    def __init__(self, sink_uri: str, source: Gdelt | None = None, poll_seconds: float = LIVE_POLL_SECONDS,
                 tmp_dir: str | None = None):
        self.sink = open_sink(sink_uri)
        self.source = source or Gdelt()
        self.poll_seconds, self.tmp_dir = poll_seconds, tmp_dir
        self.stop = asyncio.Event()  # set by SIGTERM
        self.halted = threading.Event()  # tells the worker thread to finish the file in hand and stop
        self.started = time.time()
        self.totals: Counter = Counter()
        self.last_pass: dict | None = None

    def follow(self) -> None:
        """The worker thread: pass after pass until halted. A pass looks back an hour; the first, and one
        every few hours, looks back a day. A pass that failed is simply covered again by the next."""
        deep_due, covered_until = 0.0, None
        failures: Counter = Counter()  # file -> passes in which it could not be landed
        while not self.halted.is_set():
            now, deep = utc_now(), time.monotonic() >= deep_due
            if deep:
                failures.clear()  # every long look back gives a file that kept failing a fresh set of tries
            start = look_back_start(now, deep, covered_until)
            try:
                counts = land_minutes(self.sink, self.source, minutes_between(start, now)[::-1], (NEWS, NFL),
                                      self.tmp_dir, self.halted, failures)  # newest first: live means recent
            except Exception:
                log.exception("the pass failed; the next one covers the same minutes")
            else:
                self.totals.update(counts)
                self.last_pass = {"at": now.isoformat(), "from": start.isoformat(), **counts}
                log.info("pass from %s: %s", f"{start:%Y-%m-%d %H:%M}", json.dumps(counts))
                if deep and not counts["left_for_next_time"]:
                    deep_due = time.monotonic() + LIVE_DEEP_EVERY_SECONDS
                # a file that could not be landed keeps the look back open until it lands or is given up on; a
                # minute GDELT could not be asked about does not, since the next passes ask again anyway
                if counts["failed"] == counts["unanswered"] and not counts["left_for_next_time"]:
                    covered_until = now
            self.halted.wait(self.poll_seconds)

    def status(self) -> dict:
        return {"service": "market-vs-model news", "sink": str(self.sink),
                "uptime_seconds": round(time.time() - self.started), "landed": dict(self.totals),
                "last_pass": self.last_pass}

    async def health(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Answer any HTTP request with the service's status as JSON (Cloud Run needs a listening port)."""
        try:
            await asyncio.wait_for(reader.readline(), timeout=5)
            body = json.dumps(self.status()).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
        except Exception as error:
            log.warning("the health page could not answer: %s", error)
        finally:
            writer.close()

    async def run(self, port: int | None = None) -> None:
        """Run until a stop is asked for. The scan is in its own thread, so the health page always answers.
        A file in hand at the stop is not waited for: it has no manifest yet, so the next start redoes it."""
        worker = threading.Thread(target=self.follow, name="gdelt-follow", daemon=True)
        worker.start()
        server = await asyncio.start_server(self.health, "0.0.0.0", port) if port else None
        log.info("following GDELT's web news into %s", self.sink)
        try:
            while worker.is_alive() and not self.stop.is_set():
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.halted.set()
            if server:
                server.close()
            await asyncio.to_thread(worker.join, SHUTDOWN_WAIT_SECONDS)
            log.info("stopped; landed %s", json.dumps(self.totals))
        if not self.stop.is_set():  # the worker ended by itself: end with an error so Cloud Run restarts it
            raise RuntimeError("the worker thread stopped without being asked to")


def main() -> None:
    env = os.environ
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("live", help="follow GDELT as it publishes: gdelt_news and gdelt_nfl")
    live.add_argument("--sink", default=env.get("STREAM_SINK", "capture"), help="gs://bucket/prefix or a folder")
    live.add_argument("--poll-seconds", type=float, default=float(env.get("GDELT_POLL_SECONDS", LIVE_POLL_SECONDS)))
    live.add_argument("--port", type=int, default=int(env["PORT"]) if env.get("PORT") else None)
    history = commands.add_parser("backfill", help="one stream for a span of the past, newest day first")
    history.add_argument("--sink", default=env.get("STREAM_SINK", "capture"), help="gs://bucket/prefix or a folder")
    history.add_argument("--start", required=True, help="UTC date or date and time, included")
    history.add_argument("--end", help="UTC date or date and time, included (default: now)")
    history.add_argument("--stream", choices=[NFL, NEWS], default=NFL,
                         help="gdelt_nfl: the rows of NFL articles; gdelt_news: every file as published")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if args.command == "backfill":
        end = parse_moment(args.end, end_of_day=True) if args.end else utc_now()
        totals = backfill(open_sink(args.sink), Gdelt(), parse_moment(args.start), end, stream=args.stream)
        if totals["failed"]:
            raise SystemExit(f"{totals['failed']} files could not be landed; run again to retry them")
        return

    async def serve() -> None:
        service = Live(args.sink, poll_seconds=args.poll_seconds)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, service.stop.set)
            except NotImplementedError:  # Windows: Ctrl+C ends a laptop run instead
                pass
        await service.run(args.port)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
