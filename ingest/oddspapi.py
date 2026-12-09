"""Sharp-book prices (Pinnacle, Circa) for NFL rushing and receiving yards from OddsPapi's free plan.

Run (the refresh job runs it in board and close mode, before pipeline.ev):
    python -m ingest.oddspapi --hours 100     # every NFL game starting within 100 hours
    python -m ingest.oddspapi --probe         # what the plan returns, for one game, without saving prices

The free plan allows 250 counted requests a month, and the endpoint that returns prices,
/v4/historical-odds, is never counted. So prices cost nothing, and only three lookups are counted:
  - the game list (odds-by-tournaments, with FanDuel's odds for the player names), at most once in 20 hours;
  - team names (participants), only when a game has a team we have not seen;
  - the market list (markets), once, then kept in the lake.
Every counted call first reads the account (never counted) and is refused below RESERVE requests left.
At the monthly limit OddsPapi blocks calls; it never charges.

Lands raw JSON under landing/oddspapi/. pipeline.ev reads it through sharp_quotes(), which matches games by
teams and kickoff, players by name within the game, and markets by name, and drops a line the book has
stopped updating while it kept moving another line for the same player (OddsPapi never says a line was
pulled). The key comes from ODDSPAPI_KEY (Secret Manager in the cloud); with no key the step does nothing.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from ingest import LANDING

log = logging.getLogger("oddspapi")

BASE = "https://api.oddspapi.io/v4"
NFL_TOURNAMENT, NFL_SPORT = 31, 14
SHARP_BOOKS = ("pinnacle", "circasports")
NAMES_BOOK = "fanduel"  # the game list comes with one book's odds; FanDuel carries the most player names
RESERVE = 40  # counted requests always left untouched
FIXTURES_MAX_AGE = timedelta(hours=20)
FREE_COOLDOWN_S = 5.5  # the free endpoint wants 5 s between calls
COUNTED_COOLDOWN_S = 2.1
DEAD_LINE = timedelta(minutes=30)
ROOT = LANDING / "oddspapi"
FAMILY_WORDS = {"rec_yds": "receiving yards", "rush_yds": "rushing yards"}
NOT_FULL_GAME = ("1st", "2nd", "half", "quarter", "longest", "+", "&", " and ", "alt")
_last_call: dict[str, float] = {}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def utc(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


class Quota(Exception):
    """A counted call would go below the reserve, or the monthly limit is reached."""


def get(endpoint: str, cooldown: float, **params) -> dict | list | None:
    key = os.environ.get("ODDSPAPI_KEY")
    wait = cooldown - (time.monotonic() - _last_call.get(endpoint, -1e9))
    if wait > 0:
        time.sleep(wait)
    for attempt in range(3):
        try:
            r = requests.get(f"{BASE}/{endpoint}", params={**params, "apiKey": key}, timeout=60)
        except requests.RequestException as e:
            log.warning("%s: network error (%s), retrying", endpoint, type(e).__name__)
            time.sleep(5 * (attempt + 1))
            continue
        finally:
            _last_call[endpoint] = time.monotonic()
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429:
            if "REQUEST_LIMIT_EXCEEDED" in r.text:
                raise Quota("monthly request limit reached")
            time.sleep(max(float(r.headers.get("Retry-After") or 0), cooldown * 2))
            continue
        if r.status_code >= 500:
            time.sleep(5 * (attempt + 1))
            continue
        log.error("%s: HTTP %d %s", endpoint, r.status_code, r.text[:200])  # a 4xx is not retried
        return None
    return None


def quota() -> dict | None:
    acct = get("account", COUNTED_COOLDOWN_S) or {}
    sub = (acct.get("subscriptions") or [{}])[0] if isinstance(acct, dict) else {}
    limit, used = sub.get("request_limit"), sub.get("request_count")
    return None if limit is None or used is None else {"limit": limit, "used": used, "left": limit - used}


def counted(endpoint: str, **params) -> dict | list | None:
    q = quota()
    if q is None:
        raise Quota("could not read the quota, so no counted call")
    if q["left"] <= RESERVE:
        raise Quota(f"only {q['left']} counted requests left (reserve {RESERVE})")
    log.info("counted call %s (%d of %d used before it)", endpoint, q["used"], q["limit"])
    return get(endpoint, COUNTED_COOLDOWN_S, **params)


def save(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ---------- reference data, kept in the lake ----------

def markets() -> list[dict]:
    path = ROOT / "markets.json"
    if not path.exists():
        data = counted("markets")
        if not data:
            raise RuntimeError("could not load the market list")
        save(path, [m for m in data if m.get("sportId") == NFL_SPORT])
    return load(path)


def yards_markets(market_list: list[dict]) -> dict[str, dict]:
    """marketId -> {family, line, over, under} for full-game player rushing and receiving yards over/unders."""
    out = {}
    for m in market_list:
        name = (m.get("marketName") or "").lower()
        if not m.get("playerProp") or m.get("handicap") is None or any(w in name for w in NOT_FULL_GAME):
            continue
        family = next((f for f, words in FAMILY_WORDS.items() if words in name), None)
        sides = {(o.get("outcomeName") or "").lower(): str(o["outcomeId"]) for o in m.get("outcomes") or []}
        if family and {"over", "under"} <= set(sides):
            out[str(m["marketId"])] = {"family": family, "line": float(m["handicap"]),
                                       "over": sides["over"], "under": sides["under"]}
    return out


def fixtures() -> list[dict]:
    """The upcoming NFL games, with FanDuel's odds: at most one counted call in FIXTURES_MAX_AGE."""
    saved = sorted((ROOT / "fixtures").glob("fixtures_*.json"))
    if saved:
        taken = datetime.strptime(saved[-1].stem.removeprefix("fixtures_") + "+0000", "%Y%m%dT%H%M%SZ%z")
        if now_utc() - taken < FIXTURES_MAX_AGE:
            return load(saved[-1])
    data = counted("odds-by-tournaments", tournamentIds=str(NFL_TOURNAMENT), bookmaker=NAMES_BOOK)
    if data is None:
        raise RuntimeError("could not load the game list")
    save(ROOT / "fixtures" / f"fixtures_{stamp(now_utc())}.json", data)
    return data


def participants(fixture_list: list[dict]) -> dict[str, str]:
    path = ROOT / f"participants_{NFL_SPORT}.json"
    names = load(path) or {}
    ids = {str(f.get(k)) for f in fixture_list for k in ("participant1Id", "participant2Id")}
    if ids - set(names):
        fresh = counted("participants", sportId=NFL_SPORT)
        if fresh:
            names = {str(k): v for k, v in fresh.items()}
            save(path, names)
    return names


def player_names(fixture_list: list[dict]) -> dict[str, str]:
    """Player id -> name, from the game list's odds (the free price endpoint carries ids only)."""
    names = {}
    for f in fixture_list:
        for book in (f.get("bookmakerOdds") or {}).values():
            for m in (book.get("markets") or {}).values():
                for o in (m.get("outcomes") or {}).values():
                    for pid, v in (o.get("players") or {}).items():
                        if isinstance(v, dict) and v.get("playerName") and pid != "0":
                            names[str(pid)] = v["playerName"]
    return names


# ---------- prices (free) ----------

def pull(hours: float, max_games: int) -> int:
    if not os.environ.get("ODDSPAPI_KEY"):
        log.info("no ODDSPAPI_KEY set: sharp prices skipped, +EV uses our books' consensus only")
        return 0
    fixture_list = fixtures()
    participants(fixture_list)
    markets()
    now, until = now_utc(), now_utc() + timedelta(hours=hours)
    due = sorted((f for f in fixture_list if now < pd.Timestamp(f["startTime"]).to_pydatetime() <= until),
                 key=lambda f: f["startTime"])[:max_games]
    saved = 0
    for f in due:
        data = get("historical-odds", FREE_COOLDOWN_S, fixtureId=f["fixtureId"], bookmakers=",".join(SHARP_BOOKS))
        if not data:
            continue
        taken = now_utc()
        save(ROOT / "odds" / f"dt={taken:%Y-%m-%d}" / f"{f['fixtureId']}_{stamp(taken)}.json",
             {"fixtureId": f["fixtureId"], "fetched_at": taken.isoformat(), "data": data})
        saved += 1
    log.info("sharp prices saved for %d of %d games starting within %.0f hours", saved, len(due), hours)
    return saved


# ---------- matching to our board (used by pipeline.ev) ----------

def _nickname(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower().split()[-1]) if name else ""


def latest_quotes(data: dict, books=SHARP_BOOKS) -> list[dict]:
    """One row per book, market, outcome and player: its newest active price, and when the book set it."""
    rows = []
    for book, bdata in ((data or {}).get("bookmakers") or {}).items():
        if book not in books:
            continue
        for mid, m in (bdata.get("markets") or {}).items():
            for oid, oc in (m.get("outcomes") or {}).items():
                for pid, val in (oc.get("players") or {}).items():
                    entries = val if isinstance(val, list) else [val]
                    entries = [e for e in entries if isinstance(e, dict) and e.get("price")]
                    if not entries:
                        continue
                    e = max(entries, key=lambda x: str(x.get("createdAt") or x.get("changedAt") or ""))
                    if not e.get("active", True):
                        continue
                    rows.append({"book": book, "market_id": str(mid), "outcome_id": str(oid), "player_id": str(pid),
                                 "price_dec": float(e["price"]),
                                 "changed_at": pd.Timestamp(e.get("createdAt") or e.get("changedAt"), tz="UTC")
                                 if (e.get("createdAt") or e.get("changedAt")) else pd.NaT})
    return rows


def drop_dead_lines(frame: pd.DataFrame) -> pd.DataFrame:
    """A book reprices all of a player's lines together, so a line left untouched DEAD_LINE longer than another
    line of the same player and stat was taken down when the book moved its number."""
    if frame.empty:
        return frame
    group = ["book", "player_id", "family"]
    newest = frame.groupby(group)["changed_at"].transform("max")
    lines = frame.groupby(group)["line"].transform("nunique")
    line_newest = frame.groupby(group + ["line"])["changed_at"].transform("max")
    return frame[(lines == 1) | (newest - line_newest <= DEAD_LINE) | line_newest.isna()]


def sharp_quotes(board: pd.DataFrame, max_age: timedelta = timedelta(hours=12)) -> pd.DataFrame | None:
    """Sharp over/under prices for the board's games and players, from the newest saved pull of each game."""
    from pipeline.silver import normalize_name

    market_list, fixture_files = load(ROOT / "markets.json"), sorted((ROOT / "fixtures").glob("fixtures_*.json"))
    if not market_list or not fixture_files or board.empty:
        return None
    yards = yards_markets(market_list)
    fixture_list = load(fixture_files[-1])
    teams = load(ROOT / f"participants_{NFL_SPORT}.json") or {}
    names = {}
    for path in fixture_files[-3:]:  # names from the last few game lists, in case a player dropped off one
        names.update(player_names(load(path)))
    games = board.drop_duplicates("game_id")[["game_id", "team", "opponent", "kickoff_utc"]]
    from pipeline.odds import TEAM_CODES

    nick_to_code = {_nickname(full): code for full, code in TEAM_CODES.items()}
    roster = board.drop_duplicates(["game_id", "gsis_id"]).assign(norm=lambda d: d["full_name"].map(normalize_name))
    cutoff = pd.Timestamp(now_utc() - max_age)
    rows = []
    for f in fixture_list:
        codes = {nick_to_code.get(_nickname(teams.get(str(f.get(k)), "")))
                 for k in ("participant1Id", "participant2Id")}
        start = utc(f["startTime"])
        match = games[[{g.team, g.opponent} == codes and abs(utc(g.kickoff_utc) - start) <= pd.Timedelta(hours=3)
                       for g in games.itertuples()]]
        pulls = sorted((ROOT / "odds").glob(f"dt=*/{f['fixtureId']}_*.json"))
        if match.empty or not pulls:
            continue
        saved = load(pulls[-1])
        if pd.Timestamp(saved["fetched_at"]) < cutoff:
            continue
        game_id = match.iloc[0]["game_id"]
        players = roster[roster["game_id"] == game_id].set_index("norm")["gsis_id"].to_dict()
        for q in latest_quotes(saved["data"]):
            m = yards.get(q["market_id"])
            gsis = players.get(normalize_name(names.get(q["player_id"], "")))
            if m is None or gsis is None or q["outcome_id"] not in (m["over"], m["under"]):
                continue
            rows.append({**q, "game_id": game_id, "gsis_id": gsis, "family": m["family"], "line": m["line"],
                         "side": "over" if q["outcome_id"] == m["over"] else "under",
                         "fetched_at": pd.Timestamp(saved["fetched_at"])})
    if not rows:
        return None
    quotes = drop_dead_lines(pd.DataFrame(rows))
    wide = quotes.pivot_table(index=["game_id", "gsis_id", "family", "book", "line"], columns="side",
                              values="price_dec", aggfunc="last").reset_index()
    wide = wide.rename(columns={"over": "over_dec", "under": "under_dec"})
    log.info("sharp prices matched: %d lines for %d players", len(wide), wide["gsis_id"].nunique())
    return wide


def probe() -> None:
    """What the plan returns for one upcoming game: books, the yards markets found, and how many players."""
    q = quota()
    print("quota:", q)
    fixture_list = fixtures()
    teams = participants(fixture_list)
    yards = yards_markets(markets())
    print(f"NFL games in the list: {len(fixture_list)}; yards markets known: {len(yards)}; "
          f"player names from {NAMES_BOOK}: {len(player_names(fixture_list))}")
    upcoming = sorted((f for f in fixture_list if pd.Timestamp(f["startTime"]) > pd.Timestamp(now_utc())),
                      key=lambda f: f["startTime"])
    if not upcoming:
        print("no upcoming game")
        return
    f = upcoming[0]
    print("game:", teams.get(str(f["participant1Id"])), "vs", teams.get(str(f["participant2Id"])), f["startTime"])
    data = get("historical-odds", FREE_COOLDOWN_S, fixtureId=f["fixtureId"], bookmakers=",".join(SHARP_BOOKS)) or {}
    for book, bdata in (data.get("bookmakers") or {}).items():
        mids = set(bdata.get("markets") or {})
        props = [m for m in mids if m in yards]
        print(f"  {book}: {len(mids)} markets, {len(props)} of them rushing/receiving yards")
    rows = latest_quotes(data)
    print("  priced yards rows:", sum(1 for r in rows if r["market_id"] in yards))
    print("quota after:", quota())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hours", type=float, default=100, help="games starting within this many hours")
    parser.add_argument("--max-games", type=int, default=20)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    try:
        probe() if args.probe else pull(args.hours, args.max_games)
    except Quota as e:
        log.warning("skipped: %s", e)  # never fails the run: +EV falls back to our books' consensus
