"""The GDELT news collector, run against a stand-in file server into a local folder. No network."""
import asyncio
import base64
import gzip
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

from stream import gdelt
from stream.profile import manifests, profile
from stream.sink import LocalSink, utc_now

STAMP = "20250907170200"  # a file GDELT would have written at 17:02 UTC on 7 September 2025
WORD = "https://news.example/sports/story-1"
ADDRESS = "https://news.example/sports/nfl/week-14-preview"
NAMED = "https://news.example/story-3"
CAPITALS = "https://news.example/story-4"
CLUB_SITE = "https://www.bengals.com/news/postgame-quotes"
BASEBALL = "https://news.example/conflict/giants-win-nflx"


def row(url, ngram, pre="", post="", lang="en", pos=10):
    """One row, laid out the way GDELT writes it: spaces inside the braces, the address last."""
    fields = {"date": "2025-09-07T17:02:00.000Z", "ngram": ngram, "lang": lang, "type": 1, "pos": pos, "pre": pre,
              "post": post, "url": url}
    return "{ " + ", ".join(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items()) + " }"


def published(rows) -> bytes:
    return gzip.compress(("\n".join(rows) + "\n").encode("utf-8"))


ROWS = [
    row(WORD, "league", "a fine handed down by the", "office on Sunday"),
    row(WORD, "office", "handed down by the NFL league", "on Sunday"),
    row(ADDRESS, "preview", "our weekly", "of every game"),
    row(ADDRESS, "game", "our weekly preview of every", ""),
    row(NAMED, "won", "and the Kansas City Chiefs", "again, a great win for the"),
    row(NAMED, "Chiefs", "and the Kansas City", "won again, a great win"),
    row(NAMED, "weather", "the", "was cold in December"),
    row(CAPITALS, "WIN", "KANSAS CITY CHIEFS", "IN OVERTIME"),
    row(CLUB_SITE, "Bengals", "what the", "said after the Browns game"),
    row(BASEBALL, "Giants", "the", "beat the Dodgers as inflation and NFLX fell"),
    row(BASEBALL, "Dodgers", "the Giants beat the", "as inflation and NFLX fell"),
]
KEPT = {WORD: ["nfl_word"], ADDRESS: ["nfl_url"], NAMED: ["team_name"], CAPITALS: ["team_name"],
        CLUB_SITE: ["team_site"]}


class FakeGdelt:
    """Stands in for GDELT's file server: a few published files, and a record of what was asked for."""

    def __init__(self, files):
        self.files, self.asked, self.downloaded = files, [], []

    def size(self, stamp):
        self.asked.append(stamp)
        return len(self.files[stamp]) if stamp in self.files else None

    def download(self, stamp, target):
        self.downloaded.append(stamp)
        if stamp not in self.files:
            return False
        target.write_bytes(self.files[stamp])
        return True


def write_published(tmp_path, rows):
    path = tmp_path / "published.json.gz"
    path.write_bytes(published(rows))
    return path


def landed_rows(root, stamp=STAMP):
    return [json.loads(line) for line in
            gzip.decompress((root / gdelt.part_key(gdelt.NFL, stamp)).read_bytes()).decode("utf-8").splitlines()]


def manifest_of(root, stream, stamp=STAMP):
    return json.loads((root / gdelt.manifest_key(stream, stamp)).read_text(encoding="utf-8"))


def minutes_of_quarter_hour(stamp=STAMP):
    start = gdelt.moment_of(stamp).replace(minute=0)
    return gdelt.minutes_between(start, start + timedelta(minutes=14))


# ---------- the rule ----------
def test_an_article_is_kept_for_the_word_the_address_a_full_team_name_or_a_club_site(tmp_path):
    scan = gdelt.find_nfl_articles(write_published(tmp_path, ROWS))
    assert scan.nfl_articles() == {url.encode(): why for url, why in KEPT.items()}
    assert scan.rows == len(ROWS) and len(scan.articles) == 6 and scan.rows_without_url == 0
    assert scan.reason_counts() == {"nfl_word": 1, "nfl_url": 1, "team_name": 2, "team_site": 1}


def test_a_nickname_alone_or_nfl_inside_another_word_is_not_a_reason(tmp_path):
    scan = gdelt.find_nfl_articles(write_published(tmp_path, ROWS))
    assert scan.articles[BASEBALL.encode()] == set()  # "Giants", "inflation", "NFLX", /conflict/ and -nflx
    assert gdelt.url_reasons(b"https://www.NFL.com/news/a") == {"nfl_url"}
    assert gdelt.url_reasons(b"https://x.example/nfl2026-mock-draft") == {"nfl_url"}
    assert gdelt.url_reasons(b"https://x.example/inflation/nflpa") == set()
    assert gdelt.url_reasons(b"https://www.giants.com/news/a") == {"team_site"}
    assert gdelt.url_reasons(b"https://sfgiants.com/news/a") == set()
    assert gdelt.url_reasons(b"not an address") == set()


def test_an_article_with_two_reasons_lists_both_in_a_fixed_order(tmp_path):
    rows = [row(ADDRESS, "said", "the Kansas City Chiefs", "the NFL would decide")]
    scan = gdelt.find_nfl_articles(write_published(tmp_path, rows))
    assert scan.nfl_articles() == {ADDRESS.encode(): ["nfl_word", "nfl_url", "team_name"]}


def test_the_rule_does_not_depend_on_row_order_or_field_order(tmp_path):
    address_first = '{ "url": "%s", "date": "2025-09-07T17:02:00.000Z", "ngram": "league", "pre": "the NFL" }' % WORD
    rows = [row(WORD, "a"), row(BASEBALL, "Giants"), address_first, row(BASEBALL, "Dodgers"), row(WORD, "b")]
    path = write_published(tmp_path, rows)
    scan = gdelt.find_nfl_articles(path)
    assert scan.nfl_articles() == {WORD.encode(): ["nfl_word"]} and len(scan.articles) == 2
    counts = gdelt.write_nfl_rows(path, scan.nfl_articles(), STAMP, tmp_path / "part.jsonl.gz")
    assert counts["kept"] == 3 and counts["not_kept"] == 2  # all three rows of the article, wherever they sit


# ---------- one file, landed ----------
def test_every_row_is_kept_not_kept_or_counted_as_unreadable(tmp_path):
    no_address = '{ "date": "2025-09-07T17:02:00.000Z", "ngram": "lost" }'
    not_json = '{ "date": "2025-09-07T17:02:00.000Z", "ngram": oops, "url": "%s" }' % ADDRESS
    source = FakeGdelt({STAMP: published(ROWS + [no_address, not_json])})
    made = gdelt.collect(LocalSink(tmp_path), source, STAMP, (gdelt.NFL,))[gdelt.NFL]
    assert made["rows_read"] == len(ROWS) + 2 == made["events"] + made["rows_not_kept"] + made["rows_unreadable"]
    assert made["events"] == 9 and made["rows_not_kept"] == 2 and made["rows_unreadable"] == 2
    assert made["articles"] == 6 and made["nfl_articles"] == 5
    assert len(landed_rows(tmp_path)) == made["events"]


def test_teams_and_tone_only_where_a_team_is_named_and_the_row_is_otherwise_untouched(tmp_path):
    gdelt.collect(LocalSink(tmp_path), FakeGdelt({STAMP: published(ROWS)}), STAMP, (gdelt.NFL,))
    rows = landed_rows(tmp_path)
    by_word = {(r["url"], r["ngram"]): r for r in rows}
    chiefs = by_word[(NAMED, "Chiefs")]
    assert chiefs["teams"] == ["KC"] and isinstance(chiefs["sentiment"], float) and chiefs["sentiment"] > 0
    weather = by_word[(NAMED, "weather")]
    assert weather["teams"] == [] and weather["sentiment"] is None
    assert by_word[(CLUB_SITE, "Bengals")]["teams"] == ["CIN", "CLE"]
    assert all(r["file"] == STAMP and r["why"] == KEPT[r["url"]] for r in rows)
    assert {key: chiefs[key] for key in ("date", "lang", "type", "pos", "pre", "post")} == {
        "date": "2025-09-07T17:02:00.000Z", "lang": "en", "type": 1, "pos": 10, "pre": "and the Kansas City",
        "post": "won again, a great win"}
    assert all(r["url"] != BASEBALL for r in rows)


def test_parts_and_manifests_land_under_the_files_own_day_and_hour(tmp_path):
    body = published(ROWS)
    gdelt.collect(LocalSink(tmp_path), FakeGdelt({STAMP: body}), STAMP, (gdelt.NEWS, gdelt.NFL))
    news_part = tmp_path / "gdelt_news" / "dt=2025-09-07" / "hr=17" / f"{STAMP}.webngrams.json.gz"
    assert news_part.read_bytes() == body  # byte for byte as published
    assert (tmp_path / "gdelt_nfl" / "dt=2025-09-07" / "hr=17" / f"gdelt_nfl-{STAMP}.jsonl.gz").exists()
    manifest_folder = tmp_path / "_manifests"
    news = json.loads((manifest_folder / "gdelt_news" / "dt=2025-09-07" / f"gdelt_news-{STAMP}.json").read_text())
    nfl = json.loads((manifest_folder / "gdelt_nfl" / "dt=2025-09-07" / f"gdelt_nfl-{STAMP}.json").read_text())
    raw = gzip.decompress(body)
    assert news["events"] == len(ROWS) and news["raw_bytes"] == len(raw) and news["gz_bytes"] == len(body)
    assert news["key"] == f"gdelt_news/dt=2025-09-07/hr=17/{STAMP}.webngrams.json.gz" and news["source"] == "gdelt_news"
    assert nfl["key"] == f"gdelt_nfl/dt=2025-09-07/hr=17/gdelt_nfl-{STAMP}.jsonl.gz"
    assert nfl["part"] == f"gdelt_nfl-{STAMP}"
    stamp_us = int(datetime(2025, 9, 7, 17, 2, tzinfo=timezone.utc).timestamp()) * 1_000_000
    for manifest in (news, nfl):  # the fields stream/sink.py writes, in the file's own time
        assert {"source", "part", "events", "raw_bytes", "gz_bytes", "opened_at", "closed_at", "first_event_us",
                "last_event_us", "minutes", "key"} <= set(manifest)
        assert manifest["first_event_us"] == manifest["last_event_us"] == stamp_us
        assert manifest["opened_at"].startswith("2025-09-07T17:02") and manifest["reasons"]["team_name"] == 2
        assert sum(m["events"] for m in manifest["minutes"]) == manifest["events"]
        assert sum(m["raw_bytes"] for m in manifest["minutes"]) == manifest["raw_bytes"]
        assert all("2025-09-07T17:00" <= m["minute"] <= "2025-09-07T17:14" for m in manifest["minutes"])


def test_the_profile_reads_a_quarter_hour_file_as_fifteen_minutes_of_stream(tmp_path):
    body = published(ROWS * 3)  # 33 rows: more rows than minutes
    gdelt.collect(LocalSink(tmp_path), FakeGdelt({STAMP: body}), STAMP, (gdelt.NEWS,))
    result = profile(manifests(str(tmp_path)))["gdelt_news"]
    raw_bytes = len(gzip.decompress(body))
    assert result["events"] == 33 and result["minutes_covered"] == 15
    assert result["raw_gb_per_day_at_mean"] == pytest.approx(raw_bytes / 1e9 * 96)  # 96 quarter hours in a day


def test_a_file_with_no_nfl_article_still_gets_an_empty_part_and_a_manifest(tmp_path):
    source = FakeGdelt({STAMP: published([row(BASEBALL, "Giants"), row(BASEBALL, "Dodgers")])})
    made = gdelt.collect(LocalSink(tmp_path), source, STAMP, (gdelt.NFL,))[gdelt.NFL]
    assert made["events"] == 0 and made["rows_not_kept"] == 2 and made["minutes"] == []
    assert landed_rows(tmp_path) == [] and gdelt.landed(LocalSink(tmp_path), gdelt.NFL, date(2025, 9, 7)) == {STAMP}


# ---------- many minutes ----------
def test_a_second_run_fetches_nothing(tmp_path):
    first_file, second_file = "20250907170100", STAMP
    source = FakeGdelt({first_file: published(ROWS), second_file: published(ROWS[:4])})
    sink, moments = LocalSink(tmp_path), minutes_of_quarter_hour()
    first = gdelt.land_minutes(sink, source, moments, (gdelt.NFL,))
    assert first["files"] == 2 and first["no_file"] == 13 and first["already_landed"] == 0 and not first["failed"]
    assert source.downloaded == [first_file, second_file]  # in the order given
    asked_before = len(source.asked)
    second = gdelt.land_minutes(sink, source, moments, (gdelt.NFL,))
    assert second["files"] == 0 and second["already_landed"] == 2 and second["no_file"] == 13
    assert source.downloaded == [first_file, second_file]  # nothing fetched again
    assert not {first_file, second_file} & set(source.asked[asked_before:])  # landed minutes are not even asked for


def test_live_lands_the_whole_file_for_a_minute_the_history_scan_already_did(tmp_path):
    source, sink = FakeGdelt({STAMP: published(ROWS)}), LocalSink(tmp_path)
    gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,))
    before = manifest_of(tmp_path, gdelt.NFL)
    counts = gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NEWS, gdelt.NFL))
    assert counts["gdelt_news_files"] == 1 and counts["gdelt_nfl_files"] == 0
    assert manifest_of(tmp_path, gdelt.NFL) == before  # the NFL part was not written a second time
    assert manifest_of(tmp_path, gdelt.NEWS)["events"] == len(ROWS)


def test_a_file_that_cannot_be_landed_is_counted_and_tried_again(tmp_path):
    source, sink = FakeGdelt({STAMP: b"not a gzip file"}), LocalSink(tmp_path)
    counts = gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,))
    assert counts["failed"] == 1 and counts["files"] == 0 and gdelt.landed(sink, gdelt.NFL, date(2025, 9, 7)) == set()
    source.files[STAMP] = published(ROWS)
    assert gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,))["files"] == 1


def test_minutes_still_to_come_are_not_asked_for(tmp_path):
    source, now = FakeGdelt({}), utc_now()
    moments = gdelt.minutes_between(now - timedelta(minutes=2), now + timedelta(minutes=30))
    counts = gdelt.land_minutes(LocalSink(tmp_path), source, moments, (gdelt.NFL,))
    assert counts["minutes"] <= 3 and len(source.asked) == counts["minutes"]


# ---------- history ----------
def test_the_tasks_cover_every_day_exactly_once_newest_first():
    start, end = gdelt.parse_moment("2025-06-01"), gdelt.parse_moment("2026-12-08", end_of_day=True)
    every_day = [date(2025, 6, 1) + timedelta(days=n) for n in range((date(2026, 12, 8) - date(2025, 6, 1)).days + 1)]
    per_task = [gdelt.task_days(start, end, task, 16) for task in range(16)]
    assert sorted(day for days in per_task for day in days) == every_day  # each day once, none missing
    assert all(days == sorted(days, reverse=True) for days in per_task)
    assert sorted(days[0] for days in per_task) == every_day[-16:]  # every task starts on one of the newest days


def test_a_span_can_be_dates_or_times_of_day():
    assert gdelt.parse_moment("2025-06-01") == datetime(2025, 6, 1, tzinfo=timezone.utc)
    assert gdelt.parse_moment("2026-12-08", end_of_day=True) == datetime(2026, 12, 8, 23, 59, tzinfo=timezone.utc)
    start, end = gdelt.parse_moment("2026-12-06T17:00"), gdelt.parse_moment("2026-12-06T17:15", end_of_day=True)
    minutes = gdelt.day_minutes(date(2026, 12, 6), start, end)
    assert len(minutes) == 16 and minutes[0] == end and minutes[-1] == start  # both ends included, newest first
    whole_day = gdelt.day_minutes(date(2026, 12, 6), gdelt.parse_moment("2026-12-01"), gdelt.parse_moment("2026-12-08"))
    assert len(whole_day) == 1440


def test_backfill_lands_only_the_nfl_rows_of_the_files_in_its_span(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUD_RUN_TASK_INDEX", raising=False)
    monkeypatch.delenv("CLOUD_RUN_TASK_COUNT", raising=False)
    inside, after = "20250907170100", "20250907171600"
    source = FakeGdelt({inside: published(ROWS), after: published(ROWS)})
    totals = gdelt.backfill(LocalSink(tmp_path), source, gdelt.parse_moment("2025-09-07T17:00"),
                            gdelt.parse_moment("2025-09-07T17:15"))
    assert totals["files"] == 1 and totals["gdelt_nfl_events"] == 9 and source.downloaded == [inside]
    assert not (tmp_path / "gdelt_news").exists()  # the history scan never keeps the whole file


def test_a_backfill_of_the_whole_feed_lands_each_file_as_published_and_no_nfl_rows(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUD_RUN_TASK_INDEX", raising=False)
    monkeypatch.delenv("CLOUD_RUN_TASK_COUNT", raising=False)
    stamp = "20260907170100"
    source = FakeGdelt({stamp: published(ROWS)})
    span = gdelt.parse_moment("2026-09-07T17:00"), gdelt.parse_moment("2026-09-07T17:15")
    totals = gdelt.backfill(LocalSink(tmp_path), source, *span, stream=gdelt.NEWS)
    landed_file = tmp_path / "gdelt_news" / "dt=2026-09-07" / "hr=17" / f"{stamp}.webngrams.json.gz"
    assert totals["files"] == 1 and landed_file.read_bytes() == published(ROWS)
    assert not (tmp_path / "gdelt_nfl").exists()
    again = gdelt.backfill(LocalSink(tmp_path), source, *span, stream=gdelt.NEWS)
    assert again["files"] == 0 and again["already_landed"] == 1 and source.downloaded == [stamp]


def test_each_task_of_the_job_scans_its_own_days(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", "1")
    monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "2")
    monkeypatch.setattr(gdelt, "TASK_STAGGER_SECONDS", 0)
    newest, older = "20250908120100", "20250907120100"
    source = FakeGdelt({newest: published(ROWS), older: published(ROWS)})
    gdelt.backfill(LocalSink(tmp_path), source, gdelt.parse_moment("2025-09-07"),
                   gdelt.parse_moment("2025-09-08", end_of_day=True))
    assert source.downloaded == [newest]  # days are dealt out counting from the start: task 2 of 2 has day two


# ---------- GDELT's file server ----------
class FakeResponse:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.body, self.headers, self.url = status, body, headers or {}, "https://gdelt.example/file"

    def iter_content(self, size):
        yield from (self.body[at:at + 5] for at in range(0, len(self.body), 5))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), 0

    def get(self, url, **kwargs):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    head = get


def good(body=b"0123456789ab", **headers):
    md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
    return FakeResponse(200, body, {"Content-Length": str(len(body)), "x-goog-hash": f"crc32c=AAAA, md5={md5}",
                                    **headers})


def client(answers):
    waits = []
    return gdelt.Gdelt(session=FakeSession(answers), sleep=waits.append, jitter=lambda low, high: 0.0), waits


def test_a_download_is_tried_again_after_a_server_error_a_dropped_line_or_wrong_bytes(tmp_path):
    cut_off = FakeResponse(200, b"0123", {"Content-Length": "12"})
    wrong = FakeResponse(200, b"0123456789ab", {"Content-Length": "12", "x-goog-hash": "md5=AAAAAAAAAAAAAAAAAAAAAA=="})
    source, waits = client([FakeResponse(503), requests.ConnectionError("reset"), cut_off, good()])
    assert source.download(STAMP, tmp_path / "a.gz") is True and (tmp_path / "a.gz").read_bytes() == b"0123456789ab"
    assert waits == [2.0, 4.0, 8.0]
    source, waits = client([wrong, good()])
    assert source.download(STAMP, tmp_path / "b.gz") is True and waits == [2.0]


def test_no_file_is_an_answer_and_a_refusal_is_not_retried(tmp_path):
    source, waits = client([FakeResponse(404), FakeResponse(404)])
    assert source.download(STAMP, tmp_path / "a.gz") is False and source.size(STAMP) is None and waits == []
    source, waits = client([FakeResponse(403)])
    with pytest.raises(RuntimeError):
        source.size(STAMP)
    assert waits == [] and source.session.calls == 1
    source, waits = client([FakeResponse(503)] * 4)
    with pytest.raises(gdelt.Unavailable):
        source.size(STAMP)
    assert waits == [2.0, 4.0, 8.0]
    source, _ = client([FakeResponse(200, headers={"Content-Length": "18151291"})])
    assert source.size(STAMP) == 18151291


def test_a_file_sent_recompressed_is_not_taken_as_the_published_file(tmp_path):
    source, _ = client([good(**{"Content-Encoding": "gzip"})] * 4)
    with pytest.raises(gdelt.Unavailable):
        source.download(STAMP, tmp_path / "a.gz")


# ---------- the sink's listing ----------
def test_a_local_sink_lists_the_keys_under_a_prefix(tmp_path):
    sink = LocalSink(tmp_path)
    assert sink.keys("") == [] and sink.keys("_manifests/demo/") == []
    for key in ("_manifests/demo/dt=2025-09-07/demo-1.json", "_manifests/demo/dt=2025-09-07/demo-2.json",
                "_manifests/demo/dt=2025-09-08/demo-3.json", "_manifests/demolition/dt=2025-09-07/x.json"):
        sink.put_text(key, "{}")
    assert sink.keys("_manifests/demo/dt=2025-09-07/") == ["_manifests/demo/dt=2025-09-07/demo-1.json",
                                                           "_manifests/demo/dt=2025-09-07/demo-2.json"]
    assert len(sink.keys("_manifests/demo/")) == 3 and len(sink.keys("_manifests/demo")) == 4  # a prefix, not a folder
    assert sink.keys("_manifests/demo/dt=2025-09-07/demo-2") == ["_manifests/demo/dt=2025-09-07/demo-2.json"]
    assert len(sink.keys("")) == 4


# ---------- the always-on service ----------
class FakeWriter:
    def __init__(self):
        self.sent = b""

    def write(self, data):
        self.sent += data

    async def drain(self):
        pass

    def close(self):
        pass


def test_the_service_lands_both_streams_for_the_last_day_and_answers_its_health_page(tmp_path):
    now = utc_now()
    recent, yesterday, too_old = (gdelt.stamp_of(now - timedelta(minutes=5)), gdelt.stamp_of(now - timedelta(hours=20)),
                                  gdelt.stamp_of(now - timedelta(hours=30)))
    source = FakeGdelt({stamp: published(ROWS) for stamp in (recent, yesterday, too_old)})

    async def scenario():
        service = gdelt.Live(str(tmp_path), source=source, poll_seconds=0.05)
        running = asyncio.ensure_future(service.run())
        for _ in range(400):
            if service.last_pass or running.done():
                break
            await asyncio.sleep(0.05)
        reader, writer = asyncio.StreamReader(), FakeWriter()
        reader.feed_data(b"GET / HTTP/1.1\r\n")
        await service.health(reader, writer)
        service.stop.set()
        await running
        return service, writer.sent

    service, answer = asyncio.run(scenario())
    assert sorted(source.downloaded) == sorted([recent, yesterday])  # the first pass reaches back a day, no further
    assert service.totals["gdelt_news_files"] == 2 and service.totals["gdelt_nfl_files"] == 2
    for stamp in (recent, yesterday):
        assert manifest_of(tmp_path, gdelt.NEWS, stamp)["events"] == len(ROWS)
        assert len(landed_rows(tmp_path, stamp)) == 9
    assert answer.startswith(b"HTTP/1.1 200 OK") and json.loads(answer.split(b"\r\n\r\n", 1)[1])["landed"]["files"] == 2


# ---------- what a blind review found before the first night's run ----------
def test_the_split_does_not_move_when_the_end_does():
    start = gdelt.parse_moment("2025-06-01")
    before_midnight, after_midnight = gdelt.parse_moment("2026-12-08T23:59"), gdelt.parse_moment("2026-12-09T00:01")
    for task in range(16):  # two tasks that read "now" either side of midnight still agree on every shared day
        late = gdelt.task_days(start, after_midnight, task, 16)
        assert gdelt.task_days(start, before_midnight, task, 16) == [day for day in late if day <= date(2026, 12, 8)]


def test_a_span_that_ends_before_it_starts_is_an_error(tmp_path):
    with pytest.raises(ValueError):
        gdelt.backfill(LocalSink(tmp_path), FakeGdelt({}), gdelt.parse_moment("2025-09-08"),
                       gdelt.parse_moment("2025-09-07"))


def test_a_row_with_half_of_a_two_part_character_is_kept_and_counted(tmp_path):
    broken = row(WORD, "win", "the NFL", "HALF").replace("HALF", "great \\ud83d")  # half an emoji, as JSON allows
    source = FakeGdelt({STAMP: published([broken, row(WORD, "office", "the NFL league", "said")])})
    counts = gdelt.land_minutes(LocalSink(tmp_path), source, minutes_of_quarter_hour(), (gdelt.NFL,))
    manifest = manifest_of(tmp_path, gdelt.NFL)
    assert counts["files"] == 1 and not counts["failed"]
    assert manifest["events"] == 2 and manifest["rows_repaired"] == 1 and manifest["rows_unreadable"] == 0
    assert landed_rows(tmp_path)[0]["post"] == "great ?"


def test_an_endless_line_is_read_in_pieces_and_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(gdelt, "MAX_ROW_BYTES", 400)
    source = FakeGdelt({STAMP: published(ROWS[:2] + ["x" * 5000] + ROWS[2:4])})
    counts = gdelt.land_minutes(LocalSink(tmp_path), source, minutes_of_quarter_hour(), (gdelt.NFL,))
    manifest = manifest_of(tmp_path, gdelt.NFL)
    assert counts["files"] == 1 and manifest["events"] == 4
    assert manifest["rows_unreadable"] == 13  # 5,001 bytes arrive as 13 pieces of at most 400
    assert manifest["rows_read"] == manifest["events"] + manifest["rows_not_kept"] + manifest["rows_unreadable"]


def test_a_file_whose_kept_rows_mostly_cannot_be_written_is_not_marked_landed(tmp_path, monkeypatch):
    def refuse(row_bytes, stamp, why):
        raise KeyError("a bug in the tagging")

    monkeypatch.setattr(gdelt, "nfl_row", refuse)
    many = [row(WORD, f"word{number}", "the NFL", "said") for number in range(40)]
    sink = LocalSink(tmp_path)
    counts = gdelt.land_minutes(sink, FakeGdelt({STAMP: published(many)}), minutes_of_quarter_hour(), (gdelt.NFL,))
    assert counts["failed"] == 1 and gdelt.landed(sink, gdelt.NFL, date(2025, 9, 7)) == set()


def test_a_refusal_that_names_a_wait_is_given_at_least_that_wait():
    source, waits = client([FakeResponse(429, headers={"Retry-After": "30"}),
                            FakeResponse(503, headers={"Retry-After": "9999"}), good()])
    assert source.size(STAMP) == 12 and waits == [30.0, 60.0]  # the second is capped


def test_a_file_that_keeps_failing_is_left_alone_after_a_few_passes(tmp_path):
    source, sink, failures = FakeGdelt({STAMP: b"not a gzip file"}), LocalSink(tmp_path), Counter()
    for _ in range(gdelt.LIVE_FILE_TRIES):
        counts = gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,), failures=failures)
        assert counts["failed"] == 1
    counts = gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,), failures=failures)
    assert counts["failed"] == 0 and counts["given_up"] == 1 and len(source.downloaded) == gdelt.LIVE_FILE_TRIES
    failures.clear()  # what the service does at each long look back
    source.files[STAMP] = published(ROWS)
    assert gdelt.land_minutes(sink, source, minutes_of_quarter_hour(), (gdelt.NFL,), failures=failures)["files"] == 1


def test_a_live_pass_never_looks_back_more_than_a_day():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    assert gdelt.look_back_start(now, False, None) == now - timedelta(hours=1)
    assert gdelt.look_back_start(now, True, None) == now - timedelta(hours=24)
    assert gdelt.look_back_start(now, False, now - timedelta(hours=3)) == now - timedelta(hours=4)  # no gap behind
    assert gdelt.look_back_start(now, False, now - timedelta(days=9)) == now - timedelta(hours=24)  # but bounded


# ---------- what the second review found ----------
class Unreachable(FakeGdelt):
    """A file server that cannot be asked about some minutes at all."""

    def __init__(self, files, broken):
        super().__init__(files)
        self.broken = broken

    def size(self, stamp):
        if stamp in self.broken:
            raise RuntimeError("GDELT answered HTTP 403")
        return super().size(stamp)


def test_a_minute_gdelt_cannot_be_asked_about_is_owed_but_told_apart_from_a_file_that_failed(tmp_path):
    unasked = "20250907170500"
    source = Unreachable({STAMP: published(ROWS)}, {unasked})
    counts = gdelt.land_minutes(LocalSink(tmp_path), source, minutes_of_quarter_hour(), (gdelt.NFL,))
    assert counts["files"] == 1 and counts["failed"] == 1 and counts["unanswered"] == 1  # still owed: history retries


def test_a_history_task_stops_once_many_files_could_not_be_landed(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUD_RUN_TASK_INDEX", raising=False)
    monkeypatch.delenv("CLOUD_RUN_TASK_COUNT", raising=False)
    monkeypatch.setattr(gdelt, "HISTORY_MAX_FAILED_FILES", 2)
    stamps = [f"202509071{hour}0100" for hour in range(10)] + [f"202509061{hour}0100" for hour in range(10)]
    source = FakeGdelt({stamp: b"not a gzip file" for stamp in stamps})
    with pytest.raises(RuntimeError):
        gdelt.backfill(LocalSink(tmp_path), source, gdelt.parse_moment("2025-09-06"),
                       gdelt.parse_moment("2025-09-07", end_of_day=True))
    assert len(source.downloaded) == 3  # it stopped at the third failure of the first day and never read the second


def test_a_broken_piece_ending_in_a_zero_byte_does_not_stop_the_read(tmp_path):
    path = tmp_path / "published.json.gz"
    path.write_bytes(gzip.compress(b'the NFL in a piece with no address\x00\n' + (ROWS[0] + "\n" + ROWS[1] + "\n").encode()))
    scan = gdelt.find_nfl_articles(path)
    counts = gdelt.write_nfl_rows(path, scan.nfl_articles(), STAMP, tmp_path / "part.jsonl.gz")
    assert scan.rows == 3 and scan.rows_without_url == 1 and counts["unreadable"] == 1 and counts["kept"] == 2

