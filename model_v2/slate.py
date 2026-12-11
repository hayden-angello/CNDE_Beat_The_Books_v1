"""Pregame lines for games that do not have a final yet.

The dashboard reads these two tables from the warehouse (raw.model_v2_slate_games and
raw.model_v2_slate_players, loaded by model_v2.publish) and does not refit on a page load. Book prices
are read from the warehouse at view time, so a new board moves the lines without
another fit. Same coefficients as layer 1: one fit per week, on kickoffs before
that week.

Run: python -m model_v2.slate                       (the local DuckDB warehouse)
     python -m model_v2.slate --target snowflake    (Snowflake, as the GCP refresh runs it)
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from model_v2 import availability, consensus, features, game_model, tables, yardage
from model_v2.layer1 import _expected_yards

DATA = Path(__file__).resolve().parents[1] / "data" / "model_v2"
SEASON = 2026


def _score_family(history: pd.DataFrame, roster: pd.DataFrame, kickoff, family: str) -> pd.DataFrame:
    """P(yards >= k | plays) for one week of rostered players. Training rows have already played."""
    yards_col, positions = yardage.FAMILIES[family]
    pool = history[(history["played"] == 1) & history["position"].isin(positions)]
    train = pool[(pool["kickoff_utc"] < kickoff) & (pool["season"] >= 2016)]
    test = roster[roster["position"].isin(positions)].copy()
    empty = test[["gsis_id", "game_id"]].copy()
    empty["expected_yards"] = np.nan
    for threshold in yardage.THRESHOLDS:
        empty[f"p_ge_{threshold:g}"] = np.nan
    if test.empty or len(train) < 500:
        return empty
    usable = [c for c in yardage.FEATURES if c in train.columns and train[c].notna().any()]
    raw = []
    for threshold in yardage.THRESHOLDS:
        label = (train[yards_col] >= threshold).astype(int)
        if label.nunique() < 2:
            raw.append(np.full(len(test), np.nan))
            continue
        model = make_pipeline(SimpleImputer(), StandardScaler(), LogisticRegression(C=1.0, max_iter=400))
        model.fit(train[usable], label)
        raw.append(model.predict_proba(test[usable])[:, 1])
    ordered = pd.DataFrame(np.column_stack(raw)).ffill(axis=1).bfill(axis=1).to_numpy()
    clamped = yardage._enforce(ordered)
    for i, threshold in enumerate(yardage.THRESHOLDS):
        test[f"p_ge_{threshold:g}"] = clamped[:, i]
    test["expected_yards"] = _expected_yards(test)
    keep = ["gsis_id", "game_id", "expected_yards", *[f"p_ge_{t:g}" for t in yardage.THRESHOLDS]]
    return test[keep]


def _over_probability(players: pd.DataFrame, family: str, lines: np.ndarray) -> np.ndarray:
    prefix = "rec" if family == "rec_yds" else "rush"
    cols = [f"{prefix}_p_ge_{t:g}" for t in yardage.THRESHOLDS]
    curve = players[cols].to_numpy(dtype=float)
    return consensus.probability_at_line(lines, curve)


def annotate_contracts(contracts: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    """Add this model's probability of the side already on a contract, plus the edge over its break-even."""
    out = contracts.copy()
    out["second_p"] = np.nan
    out["second_edge"] = np.nan
    out["second_yards"] = np.nan
    if out.empty or players.empty or "gsis_id" not in out.columns:
        return out
    keyed = players.drop_duplicates("gsis_id")
    for family, yards_col in (("rec_yds", "rec_if_plays"), ("rush_yds", "rush_if_plays")):
        mask = out["family"].eq(family) & out["gsis_id"].isin(set(keyed["gsis_id"]))
        if not mask.any():
            continue
        part = keyed.set_index("gsis_id").loc[out.loc[mask, "gsis_id"]].reset_index()
        p_over = _over_probability(part, family, out.loc[mask, "line"].to_numpy(dtype=float))
        side = out.loc[mask, "side"].to_numpy()
        p_side = np.where(side == "over", p_over, 1 - p_over)
        out.loc[mask, "second_p"] = p_side
        out.loc[mask, "second_edge"] = p_side - out.loc[mask, "breakeven"].to_numpy(dtype=float)
        out.loc[mask, "second_yards"] = part[yards_col].to_numpy()
    return out


def score_book_lines(quotes: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    """The side this model takes on each current book price, and the edge over that price's break-even.

    A sportsbook voids the prop when the player sits, so the probability is P(yards >= line | he plays).
    """
    if quotes.empty or players.empty:
        return quotes.iloc[0:0].copy()
    out = quotes.merge(players, on=["game_id", "gsis_id"], how="inner", suffixes=("", "_model"))
    if out.empty:
        return out
    over = np.full(len(out), np.nan)
    yards = np.full(len(out), np.nan)
    for family, yards_col in (("rec_yds", "rec_if_plays"), ("rush_yds", "rush_if_plays")):
        mask = out["family"].eq(family).to_numpy()
        if not mask.any():
            continue
        over[mask] = _over_probability(out.loc[mask], family, out.loc[mask, "line"].to_numpy(dtype=float))
        yards[mask] = out.loc[mask, yards_col].to_numpy(dtype=float)
    over_be = out["over_breakeven"].to_numpy(dtype=float)
    under_be = out["under_breakeven"].to_numpy(dtype=float)
    over_edge = over - over_be
    under_edge = (1 - over) - under_be
    take_over = np.nan_to_num(over_edge, nan=-9) >= np.nan_to_num(under_edge, nan=-9)
    out["side"] = np.where(take_over, "over", "under")
    out["price"] = np.where(take_over, out["over_price"], out["under_price"])
    out["breakeven"] = np.where(take_over, over_be, under_be)
    out["model_p_side"] = np.where(take_over, over, 1 - over)
    out["edge"] = np.where(take_over, over_edge, under_edge)
    out["model_yards"] = yards
    return out.dropna(subset=["edge"])


def build(target: str | None = None, loaded: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    loaded = loaded or tables.load(target)
    games = game_model.walk_forward(features.game_frame(loaded))
    open_games = games[(games["season"] == SEASON) & games["result"].isna() & games["proj_margin"].notna()].copy()
    open_games["game"] = open_games["away_team"] + " at " + open_games["home_team"]
    game_rows = open_games[["game_id", "game", "season", "week", "kickoff_utc", "away_team", "home_team",
                            "away_qb_name", "home_qb_name", "proj_margin", "proj_total", "proj_home_prob",
                            "spread_line", "total_line"]].copy()
    players = features.player_frame(loaded, games)
    avail = availability.walk_forward(players, SEASON)
    roster = avail[avail["game_id"].isin(set(open_games["game_id"]))].copy()
    roster["game"] = roster["away_team"] + " at " + roster["home_team"]
    weeks = (open_games.groupby("week")["kickoff_utc"].min())
    by_prefix: dict[str, list[pd.DataFrame]] = {"rec": [], "rush": []}
    for week, kickoff in weeks.items():
        week_rows = roster[roster["week"] == week]
        for family, prefix in (("rec_yds", "rec"), ("rush_yds", "rush")):
            scored = _score_family(players, week_rows, kickoff, family)
            rename = {"expected_yards": f"{prefix}_if_plays",
                      **{f"p_ge_{t:g}": f"{prefix}_p_ge_{t:g}" for t in yardage.THRESHOLDS}}
            by_prefix[prefix].append(scored.rename(columns=rename))
    scored = roster[["gsis_id", "game_id"]].drop_duplicates()
    for parts in by_prefix.values():
        part = pd.concat(parts, ignore_index=True).drop_duplicates(["gsis_id", "game_id"])
        scored = scored.merge(part, on=["gsis_id", "game_id"], how="left")
    keep = ["game_id", "game", "season", "week", "kickoff_utc", "team", "gsis_id", "full_name", "position",
            "p_plays", "is_qb1", "depth_rank", "report_status"]
    player_rows = roster[keep].merge(scored, on=["gsis_id", "game_id"], how="left")
    return game_rows.sort_values("kickoff_utc"), player_rows


def main(target: str | None = None, loaded: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    print("scoring games that have no final", flush=True)
    game_rows, player_rows = build(target, loaded)
    DATA.mkdir(parents=True, exist_ok=True)
    game_rows.to_parquet(DATA / "slate_games.parquet", index=False)
    player_rows.to_parquet(DATA / "slate_players.parquet", index=False)
    print(f"{len(game_rows)} games, {len(player_rows)} players -> {DATA}", flush=True)
    for row in game_rows.head(4).itertuples(index=False):
        print(f"{row.game}  margin {row.proj_margin:+.1f}  total {row.proj_total:.1f}  "
              f"home {row.proj_home_prob:.0%}", flush=True)
    return game_rows, player_rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["duckdb", "snowflake"], help="default: WAREHOUSE_TARGET")
    main(parser.parse_args().target)
