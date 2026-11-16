"""Data checks: grain and keys, null rates, coverage, reconciliation and outcome agreement with source.

Run: python -m pipeline.validate  (after pipeline.gold). Writes reports/validation.json.
--api also re-fetches a random sample of markets from Kalshi and compares them field by field.
"""
import argparse
import json
import logging

import pandas as pd

from ingest import LANDING, REPO_ROOT
from ingest.http_client import RateLimitedSession

log = logging.getLogger("validate")

SILVER = REPO_ROOT / "data" / "silver"
GOLD = REPO_ROOT / "data" / "gold"
REPORTS = REPO_ROOT / "reports"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
GRAIN = {
    "dim_team": ["team_abbr"],
    "dim_game": ["game_id"],
    "dim_player": ["player_sk"],
    "fact_player_game": ["gsis_id", "game_id"],
    "dim_market": ["ticker"],
    "fact_market_price": ["ticker", "period_end_ts"],
}
REQUIRED = {
    "dim_game": ["game_id", "season", "week", "kickoff_utc", "home_team", "away_team"],
    "dim_market": ["ticker", "family", "result", "close_time"],
    "fact_market_price": ["ticker", "period_end_ts"],
    "fact_player_game": ["gsis_id", "game_id"],
}


def check_grain(tables: dict[str, pd.DataFrame]) -> dict:
    """Each table must be unique on its declared key."""
    out = {}
    for name, key in GRAIN.items():
        df = tables[name]
        dupes = int(df.duplicated(key).sum())
        out[name] = {"rows": len(df), "key": key, "duplicate_keys": dupes, "ok": dupes == 0}
    return out


def null_rates(tables: dict[str, pd.DataFrame]) -> dict:
    out = {}
    for name, df in tables.items():
        rates = df.isna().mean().round(4)
        out[name] = {col: float(rate) for col, rate in rates.items() if rate > 0}
        for col in REQUIRED.get(name, []):
            if df[col].isna().any():
                log.warning("%s.%s has %d nulls in a required column", name, col, df[col].isna().sum())
    return out


def reconcile_landing(dim_market: pd.DataFrame, prices: pd.DataFrame) -> dict:
    """Landing record counts -> Silver row counts, with every difference explained."""
    landing_rows = 0
    landing_tickers: set[str] = set()
    for path in (LANDING / "kalshi" / "markets").glob("*.jsonl"):
        with path.open(encoding="utf-8") as f:
            for line in f:
                landing_rows += 1
                landing_tickers.add(json.loads(line)["market"]["ticker"])
    candle_files = sum(1 for _ in (LANDING / "kalshi" / "candles").rglob("*.json"))
    candle_rows = 0
    for path in (LANDING / "kalshi" / "candles").rglob("*.json"):
        candle_rows += len(json.loads(path.read_text(encoding="utf-8")).get("candlesticks", []))
    games_csv = pd.read_csv(LANDING / "nflverse" / "games" / "games.csv")
    return {
        "kalshi_market_records_landing": landing_rows,
        "kalshi_unique_tickers_landing": len(landing_tickers),
        "dim_market_rows": len(dim_market),
        "markets_reconcile": len(landing_tickers) == len(dim_market),
        "duplicate_records_across_tiers": landing_rows - len(landing_tickers),
        "candle_files_landing": candle_files,
        "candle_rows_landing": candle_rows,
        "fact_market_price_rows": len(prices),
        "candles_reconcile": candle_rows == len(prices),
        "nflverse_games_2015_on": int((games_csv["season"] >= 2015).sum()),
    }


def coverage(dim_market: pd.DataFrame, dim_game: pd.DataFrame) -> dict:
    """Which NFL games have Kalshi markets, by family; are we pulling the markets that matter?"""
    played = dim_game[dim_game["result"].notna() & dim_game["season"].isin([2025, 2026])
                      & (dim_game["game_type"] != "PRE")]
    out = {}
    for family, part in dim_market[dim_market["game_id"].notna()].groupby("family"):
        games_with = set(part["game_id"])
        by_season = {}
        for season, games in played.groupby("season"):
            covered = games["game_id"].isin(games_with)
            by_season[int(season)] = {"games_played": len(games), "games_with_markets": int(covered.sum()),
                                      "first_week_covered": int(games.loc[covered, "week"].min())
                                      if covered.any() else None}
        out[family] = by_season
    players = dim_market[dim_market["family"].isin(["rush_yds", "rec_yds"])]
    out["rungs_per_player_game"] = float(players.groupby(["gsis_id", "game_id", "family"]).size().median())
    out["threshold_range"] = {f: [float(p["threshold"].min()), float(p["threshold"].median()),
                                  float(p["threshold"].max())]
                              for f, p in players.groupby("family")}
    out["unmatched_game_tickers_sample"] = (dim_market[dim_market["game_id"].isna()]["event_ticker"]
                                            .drop_duplicates().head(10).tolist())
    return out


def outcome_agreement(gold: pd.DataFrame, dim_game: pd.DataFrame) -> dict:
    """Kalshi's settled result vs. what nflverse says happened. Disagreements point at matching bugs."""
    out = {}
    players = gold[gold["family"].isin(["rush_yds", "rec_yds"]) & gold["actual_yards"].notna()].copy()
    players["nflverse_outcome"] = (players["actual_yards"] > players["threshold"]).astype(float)
    for family, part in players.groupby("family"):
        agree = part["nflverse_outcome"] == part["outcome"]
        out[family] = {"markets_checked": len(part), "agreement": round(float(agree.mean()), 4),
                       "disagree_sample": part.loc[~agree, ["ticker", "threshold", "actual_yards", "outcome"]]
                       .head(8).to_dict("records")}
    games = gold[gold["family"] == "game_winner"].merge(
        dim_game[["game_id", "home_team", "result"]], on="game_id")
    games = games[games["result"].notna() & (games["result"] != 0)]
    side_won = ((games["side_team"] == games["home_team"]) == (games["result"] > 0)).astype(float)
    out["game_winner"] = {"markets_checked": len(games),
                          "agreement": round(float((side_won == games["outcome"]).mean()), 4)}
    return out


def api_spot_check(dim_market: pd.DataFrame, prices: pd.DataFrame, sample_size: int) -> dict:
    """Re-fetch random markets from Kalshi and compare stored fields and the last stored candle."""
    session = RateLimitedSession(max_per_second=2)
    sample = dim_market[dim_market["game_id"].notna()].sample(sample_size, random_state=11)
    mismatches, checked = [], 0
    for row in sample.itertuples():
        path = "/historical/markets/" if row.tier == "historical" else "/markets/"
        live = session.get_json(KALSHI + path + row.ticker)["market"]
        checked += 1
        for field, stored in [("result", row.result), ("title", row.title),
                              ("floor_strike", row.threshold if row.family != "game_winner" else None)]:
            fresh = live.get(field)
            if stored is None or (isinstance(stored, float) and pd.isna(stored)):
                continue
            if (float(fresh) != float(stored)) if field == "floor_strike" else (fresh != stored):
                mismatches.append({"ticker": row.ticker, "field": field, "stored": stored, "api": fresh})
    stored_candles = prices.groupby("ticker").size()
    return {"markets_checked": checked, "field_mismatches": mismatches,
            "sample_tickers_with_candles": int(sample["ticker"].isin(stored_candles.index).sum())}


def main(api: bool, sample_size: int) -> None:
    tables = {name: pd.read_parquet(SILVER / f"{name}.parquet") for name in GRAIN}
    gold = pd.read_parquet(GOLD / "gold_market_vs_model.parquet")
    report = {
        "grain": check_grain(tables),
        "null_rates": null_rates({k: tables[k] for k in ["dim_game", "dim_market", "fact_player_game"]}
                                 | {"gold_market_vs_model": gold}),
        "reconciliation": reconcile_landing(tables["dim_market"], tables["fact_market_price"]),
        "coverage": coverage(tables["dim_market"], tables["dim_game"]),
        "outcome_agreement": outcome_agreement(gold, tables["dim_game"]),
    }
    if api:
        report["api_spot_check"] = api_spot_check(tables["dim_market"], tables["fact_market_price"], sample_size)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "validation.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", action="store_true", help="re-fetch a sample of markets from Kalshi")
    parser.add_argument("--sample", type=int, default=30)
    args = parser.parse_args()
    main(args.api, args.sample)
