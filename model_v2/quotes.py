"""Pre-kickoff prices for the consensus, read from the warehouse.

Kalshi's markets and hourly candles are the backfill the refresh loads; its 15-second quotes are the
live stream Snowflake loads every 30 minutes. Sportsbook quotes are mart.fact_prop_quote. A venue with
no table is absent. This module does not call Kalshi, Odds API, or Snowflake's loaders to fetch anything.
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

from model_v2.devig import book_fair_over, kalshi_fair
from warehouse.engine import Warehouse

SERIES_FAMILY = {"KXNFLGAME": "game_winner", "KXNFLRSHYDS": "rush_yds", "KXNFLRECYDS": "rec_yds"}
TEAM_ALIASES = {"JAC": "JAX", "LAR": "LA"}
MONTHS = {name: number for number, name in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
BOOK_VENUE = {"pinnacle": "pinnacle", "circasports": "circa", "draftkings": "draftkings", "fanduel": "fanduel"}
MAX_SPREAD = 0.10
MAX_AGE_MIN = 120.0
EVENT = re.compile(r"^[A-Z]+-(\d{2})([A-Z]{3})(\d{2})([A-Z]+)$")


def normalize_name(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    tokens = re.sub(r"[^a-z ]", "", ascii_name.lower().replace("-", " ")).split()
    return " ".join(token for token in tokens if token not in NAME_SUFFIXES)


def load_markets(games: pd.DataFrame, rosters: pd.DataFrame, wh: Warehouse) -> pd.DataFrame:
    """One row per Kalshi market, joined to an nflverse game and, for props, a player.

    The backfilled markets come from raw.kalshi_markets. A market only the live capture has seen yet comes from
    stg.kalshi_live_markets, when the stream is loaded.
    """
    series = ", ".join(f"'{name}'" for name in SERIES_FAMILY)
    sql = f"""
        SELECT ticker, event_ticker, series, tier, title, threshold AS floor_strike, open_time,
               result AS settlement
        FROM raw.kalshi_markets WHERE series IN ({series})"""
    if has_table(wh, "stg", "kalshi_live_markets"):
        sql += f"""
        UNION ALL
        SELECT l.ticker, l.event_ticker, l.series, 'live_capture', l.title, l.threshold, l.open_utc, l.result
        FROM stg.kalshi_live_markets l
        WHERE l.series IN ({series})
          AND NOT EXISTS (SELECT 1 FROM raw.kalshi_markets m WHERE m.ticker = l.ticker)"""
    markets = wh.query(sql)
    if markets.empty:
        return markets
    markets["tier_rank"] = markets["tier"].map({"historical": 0, "live": 1}).fillna(0)
    markets = (markets.sort_values("tier_rank")
               .drop_duplicates("ticker", keep="last")
               .drop(columns="tier_rank"))
    markets["family"] = markets["series"].map(SERIES_FAMILY)
    markets["outcome"] = markets["settlement"].map({"yes": 1.0, "no": 0.0})
    markets["threshold"] = pd.to_numeric(markets["floor_strike"], errors="coerce")
    parsed = markets["event_ticker"].map(_event)
    markets["event_date"] = [item[0] for item in parsed]
    markets["event_teams"] = [item[1] for item in parsed]
    lookup = _game_lookup(games)
    markets["game_id"] = [lookup.get((day, teams)) if day and teams else None
                          for day, teams in zip(markets["event_date"], markets["event_teams"])]
    game_cols = games[["game_id", "season", "week", "kickoff_utc", "home_team", "away_team", "result"]].drop_duplicates("game_id")
    game_cols = game_cols.rename(columns={"result": "home_margin"})
    markets = markets.merge(game_cols, on="game_id", how="left")
    markets["opened_after_kickoff"] = (pd.to_datetime(markets["open_time"], utc=True, errors="coerce")
                                       > markets["kickoff_utc"])
    markets = _attach_players(markets, rosters)
    side = markets["ticker"].str.split("-").str[-1]
    markets["side_team"] = side.where(markets["family"] == "game_winner").replace(TEAM_ALIASES)
    return markets.reset_index(drop=True)


def has_table(wh: Warehouse, schema: str, table: str) -> bool:
    found = wh.query("SELECT COUNT(*) AS n FROM information_schema.tables "
                     f"WHERE LOWER(table_schema) = '{schema}' AND LOWER(table_name) = '{table}'")
    return int(found["n"].iloc[0]) > 0


def _event(event_ticker: str) -> tuple[str | None, str | None]:
    match = EVENT.match(str(event_ticker))
    if not match:
        return None, None
    year, month, day, teams = match.groups()
    return f"{2000 + int(year):04d}-{MONTHS[month]:02d}-{int(day):02d}", teams


def _game_lookup(games: pd.DataFrame) -> dict[tuple[str, str], str]:
    reverse = {nfl: kalshi for kalshi, nfl in TEAM_ALIASES.items()}
    lookup = {}
    for row in games.itertuples(index=False):
        day = str(row.gameday)[:10]
        for away in {row.away_team, reverse.get(row.away_team, row.away_team)}:
            for home in {row.home_team, reverse.get(row.home_team, row.home_team)}:
                lookup[(day, away + home)] = row.game_id
    return lookup


def _attach_players(markets: pd.DataFrame, rosters: pd.DataFrame) -> pd.DataFrame:
    rosters = rosters.dropna(subset=["full_name", "gsis_id"]).copy()
    rosters["name_key"] = rosters["full_name"].map(normalize_name)
    names: dict[tuple, set] = {}
    for row in rosters.itertuples(index=False):
        names.setdefault((int(row.season), int(row.week), row.name_key, row.team), set()).add(row.gsis_id)
    player_name = markets["title"].str.extract(r"^(.*?)(?::| records )", expand=False)
    markets["player_name"] = player_name.where(markets["family"] != "game_winner")
    markets["name_key"] = markets["player_name"].map(lambda name: normalize_name(name) if isinstance(name, str) else "")
    gsis = []
    for row in markets.itertuples(index=False):
        if row.family == "game_winner" or not row.game_id or not row.name_key or pd.isna(row.season):
            gsis.append(None)
            continue
        found = set()
        for team in (row.home_team, row.away_team):
            found |= names.get((int(row.season), int(row.week), row.name_key, team), set())
        gsis.append(next(iter(found)) if len(found) == 1 else None)
    markets["gsis_id"] = gsis
    return markets


def load_kalshi_quotes(markets: pd.DataFrame, wh: Warehouse) -> pd.DataFrame:
    """Last Kalshi quote at or before kickoff, plus the quote 24, 6 and 1 hours earlier.

    A quote is an hourly candle (mart.fact_market_price) or, where the live capture was running, a 15-second
    poll from the stream (mart.fact_live_quote). Whichever is later wins, so a refresh after the stream loads
    prices a market from the stream.
    """
    if markets.empty:
        return pd.DataFrame()
    series = ", ".join(f"'{name}'" for name in SERIES_FAMILY)
    sources = [f"""
        SELECT m.ticker, p.period_end_utc AS quoted_utc, p.yes_bid, p.yes_ask, p.minutes_to_kickoff,
               'candle' AS quote_source
        FROM mart.fact_market_price p
        JOIN mart.dim_market m ON m.market_key = p.market_key
        WHERE m.series IN ({series}) AND m.opened_before_kickoff AND p.minutes_to_kickoff >= 0"""]
    if has_table(wh, "mart", "fact_live_quote"):
        sources.append(f"""
        SELECT l.ticker, l.received_utc, l.yes_bid, l.yes_ask, l.minutes_to_kickoff, 'stream'
        FROM mart.fact_live_quote l
        JOIN mart.dim_market m ON m.ticker = l.ticker
        WHERE l.series IN ({series}) AND m.opened_before_kickoff AND l.minutes_to_kickoff >= 0""")
    horizons = [("now", 0), ("h24", 24 * 60), ("h6", 6 * 60), ("h1", 60)]
    picks = [f"""
        SELECT '{name}' AS horizon, ticker, quoted_utc, yes_bid, yes_ask, minutes_to_kickoff, quote_source
        FROM quotes WHERE minutes_to_kickoff >= {minutes}
        QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY quoted_utc DESC, quote_source DESC) = 1"""
             for name, minutes in horizons]
    found = wh.query("WITH quotes AS (" + " UNION ALL ".join(sources) + ")" + " UNION ALL ".join(picks))
    found = found[found["ticker"].isin(set(markets["ticker"]))]
    if found.empty:
        return pd.DataFrame()
    found["mid"] = (found["yes_bid"] + found["yes_ask"]) / 2
    found["spread"] = found["yes_ask"] - found["yes_bid"]
    found["fair"] = [kalshi_fair(bid, ask) for bid, ask in zip(found["yes_bid"], found["yes_ask"])]
    two_sided = found["fair"].notna()
    found.loc[~two_sided, ["mid", "spread"]] = None
    now = found[found["horizon"] == "now"].set_index("ticker")
    frame = pd.DataFrame({
        "ticker": now.index,
        "snapshot_utc": pd.to_datetime(now["quoted_utc"]).dt.tz_localize("UTC").to_numpy(),
        "quote_source": now["quote_source"].to_numpy(),
        "yes_bid": now["yes_bid"].to_numpy(), "yes_ask": now["yes_ask"].to_numpy(),
        "kalshi_mid": now["mid"].to_numpy(), "spread": now["spread"].to_numpy(),
        "snapshot_age_min": now["minutes_to_kickoff"].astype(float).to_numpy()})
    frame["snapshot_ts"] = frame["snapshot_utc"].astype("int64") / 1e9
    frame["liquid"] = (frame["kalshi_mid"].notna() & (frame["spread"] <= MAX_SPREAD)
                       & (frame["snapshot_age_min"] <= MAX_AGE_MIN))
    frame["p_kalshi"] = now["fair"].reindex(frame["ticker"]).to_numpy()
    frame.loc[~frame["liquid"], "p_kalshi"] = None
    for name, _ in horizons[1:]:
        then = found[found["horizon"] == name].set_index("ticker")
        fresh = then["fair"].where(then["spread"] <= MAX_SPREAD)
        frame[f"p_{name}"] = fresh.reindex(frame["ticker"]).to_numpy()
    return frame.reset_index(drop=True)


def load_book_quotes(wh: Warehouse) -> pd.DataFrame:
    """Latest pre-kickoff sportsbook price from mart.fact_prop_quote.

    Columns: venue, game_id, gsis_id, family, threshold, p_fair. Empty when the warehouse has none yet.
    """
    empty = pd.DataFrame(columns=["venue", "game_id", "gsis_id", "family", "threshold", "p_fair"])
    if not has_table(wh, "mart", "fact_prop_quote"):
        return empty
    frame = wh.query(
        "SELECT book, game_id, gsis_id, family, line AS threshold, over_price, under_price "
        "FROM mart.fact_prop_quote WHERE is_latest AND minutes_to_kickoff >= 0 "
        "AND over_price IS NOT NULL AND under_price IS NOT NULL")
    frame["venue"] = frame["book"].map(BOOK_VENUE)
    frame = frame[frame["venue"].notna()].copy()
    if frame.empty:
        return empty
    frame["p_fair"] = [book_fair_over(over, under) for over, under in zip(frame["over_price"], frame["under_price"])]
    frame["threshold"] = pd.to_numeric(frame["threshold"], errors="coerce")
    return frame.dropna(subset=["p_fair"])[["venue", "game_id", "gsis_id", "family", "threshold", "p_fair"]]


def venue_gaps(books: pd.DataFrame) -> list[str]:
    present = set(books["venue"]) if len(books) else set()
    gaps = []
    if "pinnacle" not in present or "circa" not in present:
        gaps.append("Pinnacle and Circa have no pre-kickoff price in mart.fact_prop_quote on this run, so they "
                    "are not in the consensus.")
    if "draftkings" not in present or "fanduel" not in present:
        gaps.append("DraftKings and FanDuel have no pre-kickoff price in mart.fact_prop_quote on this run. The "
                    "Odds API pulls are recent snapshots, not a 2025 history, so a week uses them only when that "
                    "week's price is in the warehouse.")
    gaps.append("Polymarket has no pre-kickoff history in the warehouse. Its closed-market tape is not loaded, "
                "so it is not in the consensus.")
    return gaps
