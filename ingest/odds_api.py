"""Sportsbook lines from The Odds API (v4) to landing/odds_api/, untouched.

Usage (needs ODDS_API_KEY in the environment or in a git-ignored .env file at the repo root):
  python -m ingest.odds_api status                 # credits used and left this month (costs nothing)
  python -m ingest.odds_api events                 # upcoming NFL games (costs nothing)
  python -m ingest.odds_api props                  # player props for games kicking off in the next 60 hours
  python -m ingest.odds_api props --hours 12 --markets player_reception_yds player_rush_yds
  python -m ingest.odds_api lines                  # spreads, totals and moneylines for every upcoming game

The free plan has 500 credits a month, so every paid call is planned before it is sent. One props
call costs one credit per market per game; `lines` costs one credit per market for the whole
slate. A run that would cost more than --max-credits, or leave fewer than --reserve, stops
before spending anything. Each response is written as one JSON file with the time it was fetched,
so several snapshots of the same game can be kept and compared (opening vs. closing price).
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from ingest import LANDING, REPO_ROOT

log = logging.getLogger("odds_api")

BASE = "https://api.the-odds-api.com/v4"
SPORT = "americanfootball_nfl"
OUT = LANDING / "odds_api"
PROP_MARKETS = ["player_reception_yds", "player_rush_yds"]
LINE_MARKETS = ["h2h", "spreads", "totals"]
DEFAULT_BOOKS = ["draftkings", "fanduel", "betmgm", "williamhill_us", "espnbet"]  # up to 10 books cost one region


def api_key() -> str:
    """ODDS_API_KEY from the environment, else from .env at the repo root. Never logged."""
    key = os.environ.get("ODDS_API_KEY")
    env_file = REPO_ROOT / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "ODDS_API_KEY":
                key = value.strip().strip("\"'")
    if not key:
        raise SystemExit("ODDS_API_KEY is not set. Put ODDS_API_KEY=... in a .env file at the repo root.")
    return key


def get(path: str, params: dict) -> tuple[object, dict]:
    """One GET. Returns the parsed body and the quota headers; the key never appears in an error."""
    response = requests.get(f"{BASE}{path}", params={**params, "apiKey": api_key()}, timeout=30)
    quota = {name: response.headers.get(f"x-requests-{name}") for name in ("remaining", "used", "last")}
    if response.status_code != 200:
        raise SystemExit(f"The Odds API returned {response.status_code} for {path}: {response.text[:200]}")
    return response.json(), quota


def save(folder: Path, name: str, record: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def credits_left() -> int | None:
    """Credits remaining this month. Listing sports is free, so asking costs nothing."""
    _, quota = get("/sports", {})
    return int(float(quota["remaining"])) if quota["remaining"] is not None else None


def upcoming_events() -> list[dict]:
    """Upcoming NFL games. The events endpoint is free."""
    events, _ = get(f"/sports/{SPORT}/events", {"dateFormat": "iso"})
    save(OUT / "events", f"{stamp()}.json", {"fetched_at": datetime.now(timezone.utc).isoformat(), "events": events})
    return events


def check_budget(cost: int, max_credits: int, reserve: int) -> None:
    left = credits_left()
    log.info("planned cost %d credits; %s left this month", cost, left)
    if cost > max_credits:
        raise SystemExit(f"This run would cost {cost} credits, above --max-credits {max_credits}. Nothing was spent.")
    if left is not None and left - cost < reserve:
        raise SystemExit(f"This run would leave {left - cost} credits, under --reserve {reserve}. Nothing was spent.")


def fetch_props(hours: float, markets: list[str], books: list[str], max_credits: int, reserve: int) -> None:
    now = datetime.now(timezone.utc)
    soon = [e for e in upcoming_events()
            if now < datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) <= now + timedelta(hours=hours)]
    if not soon:
        log.info("no games kick off in the next %.0f hours", hours)
        return
    check_budget(len(soon) * len(markets), max_credits, reserve)
    for event in soon:
        body, quota = get(f"/sports/{SPORT}/events/{event['id']}/odds",
                          {"markets": ",".join(markets), "bookmakers": ",".join(books), "oddsFormat": "american",
                           "dateFormat": "iso"})
        path = save(OUT / "props" / event["id"], f"{stamp()}.json",
                    {"fetched_at": datetime.now(timezone.utc).isoformat(), "markets": markets, "books": books,
                     "quota": quota, "event": body})
        offers = sum(len(m.get("outcomes", [])) for b in body.get("bookmakers", []) for m in b.get("markets", []))
        log.info("%s at %s: %d prices from %d books -> %s (credits left %s)", event["away_team"], event["home_team"],
                 offers, len(body.get("bookmakers", [])), path.relative_to(LANDING), quota["remaining"])


def fetch_lines(markets: list[str], books: list[str], max_credits: int, reserve: int) -> None:
    check_budget(len(markets), max_credits, reserve)
    body, quota = get(f"/sports/{SPORT}/odds", {"markets": ",".join(markets), "bookmakers": ",".join(books),
                                                "oddsFormat": "american", "dateFormat": "iso"})
    path = save(OUT / "lines", f"{stamp()}.json", {"fetched_at": datetime.now(timezone.utc).isoformat(),
                                                   "markets": markets, "books": books, "quota": quota, "events": body})
    log.info("%d games -> %s (credits left %s)", len(body), path.relative_to(LANDING), quota["remaining"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("events")
    for name, default_markets in (("props", PROP_MARKETS), ("lines", LINE_MARKETS)):
        cmd = sub.add_parser(name)
        cmd.add_argument("--markets", nargs="+", default=default_markets)
        cmd.add_argument("--books", nargs="+", default=DEFAULT_BOOKS)
        cmd.add_argument("--max-credits", type=int, default=40, help="refuse to spend more than this in one run")
        cmd.add_argument("--reserve", type=int, default=20, help="refuse to leave fewer credits than this")
        if name == "props":
            cmd.add_argument("--hours", type=float, default=60, help="only games kicking off within this many hours")
    args = parser.parse_args()
    if args.command == "status":
        log.info("credits left this month: %s", credits_left())
    elif args.command == "events":
        for game in upcoming_events():
            log.info("%s  %s at %s  (%s)", game["commence_time"], game["away_team"], game["home_team"], game["id"])
    elif args.command == "props":
        fetch_props(args.hours, args.markets, args.books, args.max_credits, args.reserve)
    else:
        fetch_lines(args.markets, args.books, args.max_credits, args.reserve)
