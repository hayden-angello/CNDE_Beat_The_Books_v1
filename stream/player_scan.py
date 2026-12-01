"""Which Bluesky posts name an NFL player, and who writes them: step 1 of grading accounts on news timing.

The live capture keeps a small NFL slice (posts that name a team), but a post like "Puka over 74.5"
names a player, not a team, so it is only in the full stream. This scans the full stream as saved in
Cloud Storage (landing/bluesky/dt=YYYY-MM-DD/hr=HH/*.jsonl.gz) once, and keeps every new post that names
a 2026 skill player (QB, RB, WR, TE), plus every post deletion so deleted posts can be dropped, as
Bluesky's developer guidelines require.

  python -m stream.player_scan scan --source gs://BUCKET/landing/bluesky --start 2026-11-17 --end 2026-12-01 \\
      --rosters gs://BUCKET/lake/landing/nflverse/weekly_rosters/roster_weekly_2026.parquet \\
      --out gs://BUCKET/lake/data/bluesky_player_scan
  python -m stream.player_scan summarize --out gs://BUCKET/lake/data/bluesky_player_scan

`scan` splits the part files across Cloud Run job tasks (CLOUD_RUN_TASK_INDEX / CLOUD_RUN_TASK_COUNT) and
across the CPUs of each task; `cloud/deploy.sh scan` runs it. Run in the bucket's region it moves no data
between clouds. `summarize` reads what the tasks wrote and answers the go/no-go question in
reports/bluesky_player_scan.md: are there enough accounts that post about players often enough to grade?
That report holds totals only. The per-account table, which names accounts by their Bluesky ID, stays in
the bucket and data/bluesky/, out of the repository and the submission.

A post counts as naming a player when it has his full name ("Amon-Ra St. Brown", punctuation and Jr./III
ignored), or his last name together with his team's nickname ("St. Brown ... Lions"). A last name alone is
too ambiguous ("Brown", "Allen") and is not counted.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import gzip
import io
import json
import logging
import os
import re
from collections import Counter
from datetime import date
from multiprocessing import Pool
from pathlib import Path

from stream.nfl_terms import teams_in

log = logging.getLogger("stream.player_scan")

SKILL_POSITIONS = {"QB", "RB", "WR", "TE"}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
MIN_LAST_NAME = 4  # "Hill" counts with a team nickname beside it; two-letter fragments never do
TEXT_LIMIT = 1000  # characters of post text kept per mention
POST_MARK = '"app.bsky.feed.post"'
CREATE = re.compile(r'"operation":\s*"create"')
DELETE = re.compile(r'"operation":\s*"delete"')
WORD = re.compile(r"[a-z0-9]+")
# Tags for the summary, not filters: does the post read like a bet, or like news?
BET_TERMS = re.compile(r"\b(over|under|[ou]\d+(\.5)?|[+-]\d{3}|units?|props?|parlay|sgp|lock|fade|hammer|tail|"
                       r"odds|alt line|anytime td|yds|yards)\b")
NEWS_TERMS = re.compile(r"\b(ruled out|out for|inactive|questionable|doubtful|injur\w*|limited|dnp|"
                        r"did not practice|full practice|hamstring|ankle|knee|concussion|upgraded|downgraded|"
                        r"expected to (play|start)|will (play|start)|benched|activated|elevated|ir)\b")
REPO = Path(__file__).resolve().parent.parent


def norm(text: str) -> str:
    """Lowercase, drop periods and apostrophes ("A.J." -> "aj"), every other non-alphanumeric -> one space."""
    text = re.sub(r"[.'’]", "", text.lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


class PlayerIndex:
    """Find the players a post names, by full name or by last name beside his team's nickname."""

    def __init__(self, roster) -> None:
        """`roster`: rows with gsis_id, full_name, team, position (a DataFrame or a list of dicts)."""
        rows = roster.to_dict("records") if hasattr(roster, "to_dict") else list(roster)
        self.players: dict[str, dict] = {}
        for row in rows:
            if row.get("position") not in SKILL_POSITIONS or not row.get("gsis_id") or not row.get("full_name"):
                continue
            tokens = norm(str(row["full_name"])).split()
            while tokens and tokens[-1] in SUFFIXES:
                tokens.pop()
            if len(tokens) < 2:
                continue
            player = self.players.setdefault(row["gsis_id"], {"gsis_id": row["gsis_id"], "full_name": row["full_name"],
                                                              "key": " ".join(tokens), "last": tokens[-1],
                                                              "teams": set()})
            if row.get("team"):
                player["teams"].add(row["team"])
        self.by_last: dict[str, list[dict]] = {}
        for player in self.players.values():
            self.by_last.setdefault(player["last"], []).append(player)
        self.last_names = frozenset(self.by_last)

    def might_match(self, raw_line: str) -> bool:
        """The cheap test on a raw stream line, before any JSON parsing: does any player's last name appear?"""
        return not self.last_names.isdisjoint(WORD.findall(raw_line.lower()))

    def match(self, text: str) -> list[tuple[dict, str]]:
        """(player, "full_name" or "last_name_and_team") for every player the text names."""
        flat = f" {norm(text)} "
        words = set(flat.split())
        teams = None
        found = []
        for last in self.last_names & words:
            candidates = self.by_last[last]
            full = [p for p in candidates if f" {p['key']} " in flat]
            if full:
                found += [(p, "full_name") for p in full]
                continue
            if len(last) < MIN_LAST_NAME:
                continue
            if teams is None:
                teams = set(teams_in(text))
            on_team = [p for p in candidates if p["teams"] & teams]
            if len(on_team) == 1:  # two players with that name on the named team: too ambiguous to count
                found.append((on_team[0], "last_name_and_team"))
        return found


def scan_line(line: str, index: PlayerIndex):
    """("delete", row), ("mentions", [rows]) or None for one raw Jetstream event."""
    if POST_MARK not in line:
        return None
    if DELETE.search(line):
        try:
            event = json.loads(line)
            return "delete", {"did": event.get("did"), "rkey": event["commit"].get("rkey"),
                              "time_us": event.get("time_us")}
        except (ValueError, KeyError, TypeError, AttributeError):
            return None
    if not CREATE.search(line) or not index.might_match(line):
        return None
    try:
        event = json.loads(line)
        commit = event["commit"]
        record = commit.get("record") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    text = record.get("text") or ""
    matches = index.match(text) if text else []
    if not matches:
        return None
    lower = text.lower()
    base = {"did": event.get("did"), "rkey": commit.get("rkey"), "time_us": event.get("time_us"),
            "created_at": record.get("createdAt"), "is_reply": "reply" in record,
            "langs": ",".join(record.get("langs") or []), "text": text[:TEXT_LIMIT],
            "bet_terms": bool(BET_TERMS.search(lower)), "news_terms": bool(NEWS_TERMS.search(lower))}
    return "mentions", [{**base, "gsis_id": p["gsis_id"], "full_name": p["full_name"], "matched_by": how}
                        for p, how in matches]


def scan_lines(lines, index: PlayerIndex) -> tuple[list, list, Counter]:
    mentions, deletions, counts = [], [], Counter()
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        counts["events"] += 1
        if POST_MARK in line and CREATE.search(line):
            counts["new_posts"] += 1
        found = scan_line(line, index)
        if found is None:
            continue
        kind, payload = found
        if kind == "delete":
            deletions.append(payload)
        else:
            counts["posts_naming_players"] += 1
            mentions += payload
    return mentions, deletions, counts


# ---------- storage: gs://bucket/prefix or a local folder ----------

_CLIENT = None


def _gcs():
    global _CLIENT
    if _CLIENT is None:
        from google.cloud import storage
        _CLIENT = storage.Client()
    return _CLIENT


def _split(uri: str) -> tuple[str, str]:
    bucket, _, prefix = uri[5:].partition("/")
    return bucket, prefix.strip("/")


def list_files(uri: str, suffix: str = "") -> list[str]:
    if uri.startswith("gs://"):
        bucket, prefix = _split(uri)
        return sorted(f"gs://{bucket}/{b.name}" for b in _gcs().list_blobs(bucket, prefix=prefix + "/")
                      if b.name.endswith(suffix))
    return sorted(str(p) for p in Path(uri).rglob(f"*{suffix}") if p.is_file())


def read_bytes(uri: str) -> bytes:
    if uri.startswith("gs://"):
        bucket, name = _split(uri)
        return _gcs().bucket(bucket).blob(name).download_as_bytes()
    return Path(uri).read_bytes()


def write_bytes(uri: str, data: bytes) -> None:
    if uri.startswith("gs://"):
        bucket, name = _split(uri)
        _gcs().bucket(bucket).blob(name).upload_from_string(data)
        return
    Path(uri).parent.mkdir(parents=True, exist_ok=True)
    Path(uri).write_bytes(data)


def part_day(path: str) -> date | None:
    found = re.search(r"dt=(\d{4}-\d{2}-\d{2})", path)
    return date.fromisoformat(found.group(1)) if found else None


def parts_between(source: str, start: date, end: date) -> list[str]:
    return [p for p in list_files(source, ".jsonl.gz") if (d := part_day(p)) and start <= d <= end]


# ---------- scan ----------

_INDEX: PlayerIndex | None = None


def _init_worker(roster_rows: list[dict]) -> None:
    global _INDEX
    _INDEX = PlayerIndex(roster_rows)


def scan_part(path: str) -> tuple[list, list, Counter]:
    with gzip.GzipFile(fileobj=io.BytesIO(read_bytes(path))) as lines:
        mentions, deletions, counts = scan_lines(lines, _INDEX)
    counts["parts"] += 1
    return mentions, deletions, counts


def load_roster(path: str):
    import pandas as pd
    roster = pd.read_parquet(io.BytesIO(read_bytes(path)), columns=["season", "week", "team", "gsis_id", "position",
                                                                    "full_name"])
    roster = roster[roster["position"].isin(SKILL_POSITIONS) & roster["gsis_id"].notna()]
    return roster[["gsis_id", "full_name", "team", "position"]].drop_duplicates()


def frame_bytes(rows: list[dict]) -> bytes:
    import pandas as pd
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_parquet(buffer, index=False)
    return buffer.getvalue()


def scan(source: str, rosters: str, start: date, end: date, out: str, workers: int | None = None) -> Counter:
    task, tasks = int(os.environ.get("CLOUD_RUN_TASK_INDEX", 0)), int(os.environ.get("CLOUD_RUN_TASK_COUNT", 1))
    roster = load_roster(rosters).to_dict("records")
    parts = parts_between(source, start, end)[task::tasks]
    log.info("task %d of %d: %d part files, %d roster rows", task + 1, tasks, len(parts), len(roster))
    mentions, deletions, totals = [], [], Counter()
    with Pool(workers or os.cpu_count(), initializer=_init_worker, initargs=(roster,)) as pool:
        for done, (m, d, c) in enumerate(pool.imap_unordered(scan_part, parts), 1):
            mentions += m
            deletions += d
            totals.update(c)
            if done % 100 == 0:
                log.info("%d of %d parts: %d posts naming players so far", done, len(parts),
                         totals["posts_naming_players"])
    name = f"task-{task:03d}-of-{tasks:03d}"
    write_bytes(f"{out}/mentions/{name}.parquet", frame_bytes(mentions))
    write_bytes(f"{out}/deletions/{name}.parquet", frame_bytes(deletions))
    stats = {**totals, "start": str(start), "end": str(end), "task": task, "tasks": tasks}
    write_bytes(f"{out}/stats/{name}.json", json.dumps(stats).encode())
    log.info("task %d done: %s", task + 1, dict(totals))
    return totals


# ---------- summarize ----------

def read_frames(out: str, folder: str):
    import pandas as pd
    frames = [pd.read_parquet(io.BytesIO(read_bytes(p))) for p in list_files(f"{out}/{folder}", ".parquet")]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def tidy_mentions(mentions, deletions):
    """Drop deleted posts and the duplicates a capture restart can leave; add the post time."""
    import pandas as pd
    if mentions.empty:
        return mentions
    mentions = mentions.drop_duplicates(["did", "rkey", "gsis_id"])
    if not deletions.empty:
        gone = set(zip(deletions["did"], deletions["rkey"]))
        mentions = mentions[[key not in gone for key in zip(mentions["did"], mentions["rkey"])]]
    return mentions.assign(posted_utc=pd.to_datetime(mentions["time_us"], unit="us", utc=True)).reset_index(drop=True)


def account_table(mentions):
    """One row per account: how many posts name players, how many distinct players, how bet- or news-like."""
    posts = mentions.drop_duplicates(["did", "rkey"])
    table = posts.groupby("did").agg(player_posts=("rkey", "size"), bet_share=("bet_terms", "mean"),
                                     news_share=("news_terms", "mean"), reply_share=("is_reply", "mean"),
                                     first_post=("posted_utc", "min"), last_post=("posted_utc", "max"))
    table["players"] = mentions.groupby("did")["gsis_id"].nunique()
    return table.sort_values("player_posts", ascending=False).reset_index()


VIABLE_ACCOUNTS = 30  # accounts with 20+ player posts that version B needs to say anything about accounts
ACTIVE_POSTS = 20


def summary_markdown(mentions, accounts, stats: list[dict]) -> str:
    import pandas as pd
    total = Counter()
    for s in stats:
        total.update({k: v for k, v in s.items() if isinstance(v, int) and k not in ("task", "tasks")})
    posts = mentions.drop_duplicates(["did", "rkey"]) if len(mentions) else mentions
    span = f"{stats[0]['start']} to {stats[0]['end']}" if stats else "?"
    lines = ["# Bluesky posts that name NFL players", "",
             f"The full Bluesky stream, {span} (UTC days), scanned once by `stream.player_scan` "
             f"({total['parts']:,} five-minute part files, {total['events']:,} events, {total['new_posts']:,} new posts). "
             "A post counts when it has a 2026 skill player's full name, or his last name beside his team's nickname. "
             "Deleted posts are dropped. Totals only: the per-account table stays out of the repository.", ""]
    if posts.empty:
        return "\n".join(lines + ["No posts named a player. Version B (grading accounts on news timing) "
                                  "has nothing to work with on Bluesky.", ""])
    active = accounts[accounts["player_posts"] >= ACTIVE_POSTS]
    lines += ["| Measure | Value |", "|---|---|",
              f"| Posts naming a player | {len(posts):,} |",
              f"| Player mentions (a post can name several) | {len(mentions):,} |",
              f"| Distinct players named | {mentions['gsis_id'].nunique():,} |",
              f"| Distinct accounts | {len(accounts):,} |",
              f"| Accounts with {ACTIVE_POSTS}+ posts naming players | {len(active):,} |",
              f"| ... of which mostly bet talk (half their posts or more) | {int((active['bet_share'] >= 0.5).sum()):,} |",
              f"| ... of which often news (a quarter of their posts or more) | {int((active['news_share'] >= 0.25).sum()):,} |",
              f"| Matched by full name / by last name and team | "
              f"{int((mentions['matched_by'] == 'full_name').sum()):,} / "
              f"{int((mentions['matched_by'] == 'last_name_and_team').sum()):,} |", ""]
    verdict = ("enough to try version B" if len(active) >= VIABLE_ACCOUNTS else
               "probably too few to grade accounts; consider presenting the volume itself as the finding")
    lines += [f"**Go / no-go:** {len(active):,} accounts posted about players {ACTIVE_POSTS}+ times "
              f"(the bar set beforehand: {VIABLE_ACCOUNTS}). That is {verdict}.", "",
              "## How often accounts post about players", "", "| Posts naming players | Accounts |", "|---|---|"]
    buckets = pd.cut(accounts["player_posts"], [0, 1, 4, 19, 49, 10 ** 9], labels=["1", "2-4", "5-19", "20-49", "50+"])
    lines += [f"| {label} | {count:,} |" for label, count in buckets.value_counts(sort=False).items()]
    by_day = posts.assign(day=posts["posted_utc"].dt.tz_convert("America/Chicago").dt.strftime("%a %b %d"),
                          order=posts["posted_utc"].dt.tz_convert("America/Chicago").dt.date)
    days = by_day.groupby(["order", "day"]).size().reset_index(name="posts")
    lines += ["", "## Posts naming a player, by day (Chicago time)", "", "| Day | Posts |", "|---|---|"]
    lines += [f"| {r.day} | {r.posts:,} |" for r in days.itertuples()]
    top = mentions.groupby("full_name").size().sort_values(ascending=False).head(15)
    lines += ["", "## Players named most", "", "| Player | Mentions |", "|---|---|"]
    lines += [f"| {name} | {count:,} |" for name, count in top.items()]
    lines += ["", "Next (step 2): line these posts up against moves in each player's Kalshi price, both ways: "
              "accounts whose posts come before a move, and accounts that post after one (reacting to the market).", ""]
    return "\n".join(lines)


def summarize(out: str) -> str:
    mentions = tidy_mentions(read_frames(out, "mentions"), read_frames(out, "deletions"))
    stats = [json.loads(read_bytes(p)) for p in list_files(f"{out}/stats", ".json")]
    accounts = account_table(mentions) if len(mentions) else mentions
    text = summary_markdown(mentions, accounts, stats)
    (REPO / "reports").mkdir(exist_ok=True)
    (REPO / "reports" / "bluesky_player_scan.md").write_text(text, encoding="utf-8")
    write_bytes(f"{out}/summary/bluesky_player_scan.md", text.encode())
    if len(mentions):
        local = REPO / "data" / "bluesky"
        local.mkdir(parents=True, exist_ok=True)
        mentions.to_parquet(local / "player_mentions.parquet", index=False)
        accounts.to_csv(local / "player_mention_accounts.csv", index=False)
        write_bytes(f"{out}/summary/player_mentions.parquet", frame_bytes(mentions.to_dict("records")))
        write_bytes(f"{out}/summary/player_mention_accounts.csv", accounts.to_csv(index=False).encode())
    return text


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="scan the full stream for posts naming players")
    s.add_argument("--source", required=True, help="gs://BUCKET/landing/bluesky, or a local folder")
    s.add_argument("--rosters", required=True, help="nflverse roster_weekly_2026.parquet (gs:// or local)")
    s.add_argument("--start", type=date.fromisoformat, default=date(2026, 11, 17))
    s.add_argument("--end", type=date.fromisoformat, required=True, help="last UTC day to scan")
    s.add_argument("--out", required=True)
    s.add_argument("--workers", type=int, default=None)
    m = sub.add_parser("summarize", help="combine the tasks' output into reports/bluesky_player_scan.md")
    m.add_argument("--out", required=True)
    options = parser.parse_args()
    if options.command == "scan":
        scan(options.source, options.rosters, options.start, options.end, options.out, options.workers)
    else:
        print(summarize(options.out))
