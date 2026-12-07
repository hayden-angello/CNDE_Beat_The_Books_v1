"""Build Silver tables from landing/ (Bronze input) into data/silver/*.parquet.

Tables: dim_team, dim_game, dim_player (SCD2), fact_player_game, fact_kickoff_weather,
dim_market, fact_market_price.
Run: python -m pipeline.silver
This local pandas version is the reference implementation; the Databricks notebooks
port the same logic to PySpark over the Volume.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging
import re
import unicodedata
from pathlib import Path

import pandas as pd

from ingest import LANDING, REPO_ROOT
from ingest.stadiums import coordinates
from ingest import weather as weather_ingest

log = logging.getLogger("silver")

SILVER = REPO_ROOT / "data" / "silver"
NFLVERSE = LANDING / "nflverse"
KALSHI = LANDING / "kalshi"
FIRST_SEASON = 2015
# Kalshi team code -> nflverse team_abbr; every other code is identical
KALSHI_TEAM_ALIASES = {"JAC": "JAX", "LAR": "LA"}
SERIES_FAMILY = {"KXNFLGAME": "game_winner", "KXNFLRSHYDS": "rush_yds", "KXNFLRECYDS": "rec_yds"}
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def log_shape(name: str, df: pd.DataFrame) -> pd.DataFrame:
    log.info("%-20s %s", name, df.shape)
    return df


def save(name: str, df: pd.DataFrame) -> None:
    SILVER.mkdir(parents=True, exist_ok=True)
    df.to_parquet(SILVER / f"{name}.parquet", index=False)
    log_shape(name, df)


def read_seasons(release: str) -> pd.DataFrame:
    paths = sorted((NFLVERSE / release).glob("*.parquet"))
    frames = [pd.read_parquet(p) for p in paths]
    return pd.concat(frames, ignore_index=True)


def normalize_name(name: str) -> str:
    """Lowercase ASCII name without punctuation or generational suffixes: 'A.J. Brown Jr.' -> 'aj brown'."""
    ascii_name = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    tokens = re.sub(r"[^a-z ]", "", ascii_name.lower().replace("-", " ")).split()
    return " ".join(t for t in tokens if t not in NAME_SUFFIXES)


# ---------- nflverse side ----------

def build_dim_game() -> pd.DataFrame:
    """One row per game with kickoff in UTC and de-vigged closing moneyline probability.

    Coach, weekday, kickoff time, location, and stadium stay on the row for the schedule flags.
    They are not model inputs.
    """
    games = pd.read_csv(NFLVERSE / "games" / "games.csv")
    games = games[games["season"] >= FIRST_SEASON].copy()
    kickoff_local = pd.to_datetime(games["gameday"] + " " + games["gametime"])
    games["kickoff_utc"] = (kickoff_local.dt.tz_localize("America/New_York", ambiguous="NaT",
                                                         nonexistent="shift_forward")
                            .dt.tz_convert("UTC"))
    games["home_win"] = (games["result"] > 0).astype(float).where(games["result"].notna())
    games.loc[games["result"] == 0, "home_win"] = 0.5
    home_raw = moneyline_to_prob(games["home_moneyline"])
    away_raw = moneyline_to_prob(games["away_moneyline"])
    games["vegas_home_prob"] = home_raw / (home_raw + away_raw)  # remove the vig proportionally
    keep = ["game_id", "season", "game_type", "week", "gameday", "kickoff_utc", "away_team",
            "home_team", "away_score", "home_score", "result", "total", "home_win", "spread_line",
            "total_line", "home_moneyline", "away_moneyline", "vegas_home_prob", "away_rest",
            "home_rest", "div_game", "roof", "home_coach", "away_coach", "weekday", "gametime",
            "location", "stadium"]
    return games[keep].reset_index(drop=True)


def build_fact_kickoff_weather(games: pd.DataFrame | None = None, responses: Path | None = None,
                               now: pd.Timestamp | None = None) -> pd.DataFrame:
    """One row per game the forecast files actually cover. The dome rule is not applied here.

    wind_mph is the max sustained wind over the kickoff hour and the next two, gust_mph the max
    gust, and precip_mm the sum. A gust the file does not have stays missing. hours_returned is
    how many of those three hours were in the file. Seasons before the archive has wind are absent.
    """
    games = weather_ingest.load_games() if games is None else games
    responses = weather_ingest.RESPONSES if responses is None else responses
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    horizon = now + pd.Timedelta(days=weather_ingest.LIVE_DAYS)
    cached: dict[str, dict] = {}
    rows = []
    for game in games.itertuples(index=False):
        if int(game.season) < weather_ingest.FIRST_SEASON:
            continue
        point = coordinates(game.home_team, int(game.season), getattr(game, "stadium", None))
        if point is None:
            continue
        kickoff = pd.Timestamp(game.kickoff_utc).tz_convert("UTC")
        window_end = kickoff.floor("h") + pd.Timedelta(hours=weather_ingest.WINDOW_HOURS)
        live = kickoff > now and window_end <= horizon
        if kickoff > now and not live:
            continue
        name = weather_ingest.response_name(point[0], point[1], None if live else int(game.season), live)
        if name not in cached:
            path = responses / name
            cached[name] = json.loads(path.read_text()) if path.exists() else {}
        summary = _window(cached[name], kickoff)
        if summary is None:
            continue
        rows.append({"game_id": game.game_id, **summary})
    columns = ["game_id", "wind_mph", "gust_mph", "precip_mm", "hours_returned"]
    frame = pd.DataFrame(rows, columns=columns)
    frame["hours_returned"] = frame["hours_returned"].astype("int64")
    return frame


def _window(payload: dict, kickoff: pd.Timestamp) -> dict | None:
    """Max wind, max gust, and total precipitation across the three kickoff hours."""
    hourly = payload.get("hourly") or {}
    times = [str(t)[:16] for t in hourly.get("time") or []]
    index = {t: i for i, t in enumerate(times)}
    start = kickoff.tz_convert("UTC").floor("h")
    found = [index[label] for h in range(3)
             if (label := (start + pd.Timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M")) in index]
    if not found:
        return None

    def present(name: str) -> list[float]:
        series = hourly.get(name) or []
        return [float(series[i]) for i in found if i < len(series) and series[i] is not None]

    wind, gust, precip = present("wind_speed_10m"), present("wind_gusts_10m"), present("precipitation")
    return {"wind_mph": max(wind) if wind else None,
            "gust_mph": max(gust) if gust else None,
            "precip_mm": sum(precip) if precip else None,
            "hours_returned": len(found)}


def moneyline_to_prob(moneyline: pd.Series) -> pd.Series:
    """American odds -> implied probability including vig (-150 -> 0.6, +130 -> 0.435)."""
    underdog = 100 / (moneyline + 100)
    favorite = -moneyline / (-moneyline + 100)
    return underdog.where(moneyline > 0, favorite)


def build_dim_team(dim_game: pd.DataFrame) -> pd.DataFrame:
    teams = sorted(set(dim_game["home_team"]) | set(dim_game["away_team"]))
    reverse = {v: k for k, v in KALSHI_TEAM_ALIASES.items()}
    return pd.DataFrame({"team_abbr": teams, "kalshi_code": [reverse.get(t, t) for t in teams]})


def build_dim_player() -> pd.DataFrame:
    """SCD Type 2: a new version whenever a player's team, jersey or position changes week to week."""
    rosters = read_seasons("weekly_rosters")
    rosters = rosters[rosters["gsis_id"].notna() & (rosters["season"] >= FIRST_SEASON)].copy()
    # jersey_number arrives as str in some seasons and float in others
    rosters["jersey_number"] = pd.to_numeric(rosters["jersey_number"], errors="coerce")
    rosters = rosters.sort_values(["gsis_id", "season", "week"])
    rosters["season_week"] = rosters["season"] * 100 + rosters["week"]
    tracked = ["team", "jersey_number", "position"]
    current = rosters[tracked].fillna(-1)  # so a missing jersey does not count as a change every week
    changed = current.ne(current.groupby(rosters["gsis_id"]).shift()).any(axis=1)
    rosters["version"] = changed.groupby(rosters["gsis_id"]).cumsum()
    versions = (rosters.groupby(["gsis_id", "version"])
                .agg(full_name=("full_name", "last"), team=("team", "first"),
                     jersey_number=("jersey_number", "first"), position=("position", "first"),
                     valid_from=("season_week", "min"), valid_to=("season_week", "max"))
                .reset_index())
    last_version = versions.groupby("gsis_id")["version"].transform("max")
    versions["is_current"] = versions["version"] == last_version
    versions["name_key"] = versions["full_name"].map(normalize_name)
    versions.insert(0, "player_sk", range(1, len(versions) + 1))
    return versions


def build_fact_player_game() -> pd.DataFrame:
    stats = read_seasons("stats_player")
    stats = stats[stats["season"] >= FIRST_SEASON]
    keep = ["player_id", "player_display_name", "position", "season", "week", "season_type",
            "game_id", "team", "opponent_team", "carries", "rushing_yards", "rushing_epa",
            "receptions", "targets", "receiving_yards", "receiving_epa", "attempts", "passing_yards"]
    out = stats[keep].rename(columns={"player_id": "gsis_id"})
    before = len(out)
    out = out[out["game_id"].notna() & out["gsis_id"].notna()]
    if before != len(out):
        log.info("fact_player_game: dropped %d rows with no game_id or no gsis_id (unidentified players)",
                 before - len(out))
    return out.reset_index(drop=True)


# ---------- Kalshi side ----------

def load_kalshi_markets() -> pd.DataFrame:
    rows = []
    for path in sorted((KALSHI / "markets").glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            for line in f:
                record = json.loads(line)
                rows.append({**record["market"], "tier": record["tier"], "series": record["series"]})
    return pd.DataFrame(rows)


def parse_event_code(event_ticker: str) -> tuple[pd.Timestamp | None, str | None]:
    """'KXNFLGAME-26SEP09NESEA' -> (2026-09-09, 'NESEA')."""
    match = re.match(r"^[A-Z]+-(\d{2})([A-Z]{3})(\d{2})([A-Z]+)$", event_ticker)
    if not match:
        return None, None
    year, month, day, teams = match.groups()
    return pd.Timestamp(2000 + int(year), MONTHS[month], int(day)), teams


def build_game_lookup(dim_game: pd.DataFrame) -> dict[tuple[str, str], str]:
    """(gameday, away+home in every Kalshi spelling) -> game_id."""
    reverse = {v: k for k, v in KALSHI_TEAM_ALIASES.items()}
    lookup = {}
    for row in dim_game.itertuples():
        for away in {row.away_team, reverse.get(row.away_team, row.away_team)}:
            for home in {row.home_team, reverse.get(row.home_team, row.home_team)}:
                lookup[(row.gameday, away + home)] = row.game_id
    return lookup


def build_dim_market(markets: pd.DataFrame, dim_game: pd.DataFrame,
                     dim_player: pd.DataFrame) -> pd.DataFrame:
    """One row per market: family, game_id, threshold, side team or matched player, result."""
    lookup = build_game_lookup(dim_game)
    games = dim_game.set_index("game_id")
    # markets settled near the tier cutoff are served by both tiers; keep one, preferring live
    before = len(markets)
    markets = (markets.assign(tier_rank=markets["tier"].map({"historical": 0, "live": 1}))
               .sort_values("tier_rank").drop_duplicates("ticker", keep="last").drop(columns="tier_rank"))
    log.info("dim_market: dropped %d duplicate tickers present in both tiers", before - len(markets))
    parsed = markets["event_ticker"].map(parse_event_code)
    markets = markets.assign(event_date=[p[0] for p in parsed], event_teams=[p[1] for p in parsed])
    markets["game_id"] = [lookup.get((d.strftime("%Y-%m-%d"), t)) if d is not None else None
                          for d, t in zip(markets["event_date"], markets["event_teams"])]
    markets["family"] = markets["series"].map(SERIES_FAMILY)
    markets["outcome"] = markets["result"].map({"yes": 1.0, "no": 0.0})
    markets["suffix"] = markets["ticker"].str.split("-").str[-1]

    is_game = markets["family"] == "game_winner"
    markets.loc[is_game, "side_team"] = markets.loc[is_game, "suffix"].replace(KALSHI_TEAM_ALIASES)
    # player markets: ticker 'KXNFLRSHYDS-26NOV15SFDAL-SFCMCCAFFREY23-30', title 'Christian McCaffrey: 30+ ...'
    player_part = markets["ticker"].str.split("-").str[-2]
    # 2026 titles read 'Name: 30+ rushing yards'; 2025 titles read 'Name records 30+ rushing yards'
    markets.loc[~is_game, "player_name"] = markets.loc[~is_game, "title"].str.extract(r"^(.*?)(?::| records )")[0]
    markets.loc[~is_game, "jersey_number"] = pd.to_numeric(
        player_part[~is_game].str.extract(r"(\d+)$")[0], errors="coerce")
    markets["threshold"] = pd.to_numeric(markets.get("floor_strike"), errors="coerce")

    markets["kickoff_utc"] = markets["game_id"].map(games["kickoff_utc"])
    markets["season"] = markets["game_id"].map(games["season"])
    markets["week"] = markets["game_id"].map(games["week"])
    markets = match_players(markets, games, dim_player)

    unmatched_games = markets["game_id"].isna()
    log.info("dim_market: %d of %d markets have no nflverse game (preseason or unparsed); kept with null game_id",
             unmatched_games.sum(), len(markets))
    for family, group in markets[~is_game & markets["game_id"].notna()].groupby("family"):
        rate = group["gsis_id"].notna().mean()
        log.info("player match rate %-9s %.1f%% of %d markets", family, 100 * rate, len(group))
    keep = ["ticker", "event_ticker", "series", "family", "tier", "game_id", "season", "week",
            "kickoff_utc", "side_team", "player_name", "jersey_number", "player_team", "gsis_id",
            "match_method", "threshold", "strike_type", "open_time", "close_time", "result",
            "outcome", "volume_fp", "volume", "title"]
    return markets[[c for c in keep if c in markets.columns]].reset_index(drop=True)


def match_players(markets: pd.DataFrame, games: pd.DataFrame, dim_player: pd.DataFrame) -> pd.DataFrame:
    """Match player markets to gsis_id: name within the two teams playing, then team + jersey."""
    markets = markets.copy()
    markets["gsis_id"] = None
    markets["match_method"] = None
    markets["player_team"] = None
    is_player = markets["family"].isin(["rush_yds", "rec_yds"]) & markets["game_id"].notna()
    season_week = (markets["season"] * 100 + markets["week"])
    by_name: dict[tuple[str, str], list] = {}
    for row in dim_player.itertuples():
        by_name.setdefault((row.name_key, row.team), []).append(row)
    by_jersey: dict[tuple[str, float], list] = {}
    for row in dim_player.itertuples():
        by_jersey.setdefault((row.team, row.jersey_number), []).append(row)

    def active(candidates: list, when: float) -> list:
        return [c for c in candidates if c.valid_from <= when <= c.valid_to]

    for idx in markets.index[is_player]:
        game = games.loc[markets.at[idx, "game_id"]]
        name_key = normalize_name(markets.at[idx, "player_name"])
        when = season_week[idx]
        found, method = None, None
        teams = (game["home_team"], game["away_team"])
        # first: a roster version active that week; only then any past version (e.g. a late signing)
        for pick, label in ((lambda c: active(c, when), "name_team"), (lambda c: c, "name_team_any_week")):
            for team in teams:
                hits = pick(by_name.get((name_key, team), []))
                if len({h.gsis_id for h in hits}) == 1:
                    found, method = hits[-1], label
                    break
            if found is not None:
                break
        if found is None and pd.notna(markets.at[idx, "jersey_number"]):
            for team in (game["home_team"], game["away_team"]):
                hits = [h for h in by_jersey.get((team, markets.at[idx, "jersey_number"]), [])
                        if h.valid_from <= when <= h.valid_to]
                if len({h.gsis_id for h in hits}) == 1 and hits[0].name_key.split()[-1:] == name_key.split()[-1:]:
                    found, method = hits[0], "team_jersey_lastname"
                    break
        if found is not None:
            markets.at[idx, "gsis_id"] = found.gsis_id
            markets.at[idx, "player_team"] = found.team
            markets.at[idx, "match_method"] = method
    return markets


def build_fact_market_price(markets: pd.DataFrame) -> pd.DataFrame:
    """One row per market per hourly candle: bid, ask, mid, last price, volume, open interest."""
    rows = []
    for series in SERIES_FAMILY:
        for path in (KALSHI / "candles" / series).glob("*.json"):
            body = json.loads(path.read_text(encoding="utf-8"))
            ticker = body.get("ticker", path.stem)
            for candle in body.get("candlesticks", []):
                rows.append({"ticker": ticker, "period_end_ts": candle["end_period_ts"],
                             "yes_bid": dollars(candle.get("yes_bid", {}), "close"),
                             "yes_ask": dollars(candle.get("yes_ask", {}), "close"),
                             "price_close": dollars(candle.get("price", {}), "close"),
                             "volume": float(candle.get("volume_fp") or candle.get("volume") or 0),
                             "open_interest": float(candle.get("open_interest_fp")
                                                    or candle.get("open_interest") or 0)})
    prices = pd.DataFrame(rows)
    before = len(prices)
    prices = prices.drop_duplicates(["ticker", "period_end_ts"])
    log.info("fact_market_price: dropped %d duplicate candles", before - len(prices))
    prices["period_end_utc"] = pd.to_datetime(prices["period_end_ts"], unit="s", utc=True)
    prices["mid"] = (prices["yes_bid"] + prices["yes_ask"]) / 2
    prices["spread"] = prices["yes_ask"] - prices["yes_bid"]
    return prices


def dollars(block: dict, field: str) -> float | None:
    """Candles use 'close_dollars' in the live tier and 'close' in the historical tier."""
    value = block.get(f"{field}_dollars", block.get(field))
    return float(value) if value is not None else None


def main() -> None:
    save("fact_kickoff_weather", build_fact_kickoff_weather())
    dim_game = build_dim_game()
    save("dim_game", dim_game)
    save("dim_team", build_dim_team(dim_game))
    dim_player = build_dim_player()
    save("dim_player", dim_player)
    save("fact_player_game", build_fact_player_game())
    markets = log_shape("kalshi markets raw", load_kalshi_markets())
    save("dim_market", build_dim_market(markets, dim_game, dim_player))
    save("fact_market_price", build_fact_market_price(markets))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
