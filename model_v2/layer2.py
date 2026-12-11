"""Consensus, then the layer-1-versus-consensus bet on the 2026 games already played.

Run: python -m model_v2.layer2                       (the local DuckDB warehouse)
     python -m model_v2.layer2 --target snowflake    (Snowflake, as the GCP refresh runs it)

Layer 1 is refit the same way as `python -m model_v2.layer1`. The bet is not tuned on 2026.
A line above 100.5 is outside the fitted ladder, so it is not bet.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from model_v2 import consensus, features, game_model, quotes, tables, yardage

REPORTS = Path(__file__).resolve().parents[1] / "reports"
SEASON = 2026
PROB_COLS = [f"p_ge_{threshold:g}" for threshold in yardage.THRESHOLDS]


def _moves(frame: pd.DataFrame) -> dict:
    out = {}
    for label, column in (("24h", "p_h24"), ("6h", "p_h6"), ("1h", "p_h1")):
        if column not in frame or "p_kalshi" not in frame:
            out[label] = None
            continue
        delta = (frame["p_kalshi"] - frame[column]).abs()
        out[label] = round(float(delta.median()), 3) if delta.notna().any() else None
        out[f"{label}_n"] = int(delta.notna().sum())
    return out


def _family_rows(bets: pd.DataFrame) -> list[dict]:
    rows = []
    order = ["rec_yds", "rush_yds", "game_winner"]
    pieces = [("all", bets)] + [(name, bets[bets["family"] == name]) for name in order]
    for name, part in pieces:
        rows.append({"family": name, **consensus.summarize(part)})
    return rows


def _weekly(bets: pd.DataFrame) -> list[dict]:
    if bets.empty:
        return []
    rows = []
    running = 0.0
    for week, part in bets.groupby(bets["week"].astype(int)):
        pnl = float(part["pnl"].sum())
        running += pnl
        rows.append({"week": int(week), "bets": int(len(part)),
                     "win_rate": round(float(part["won"].mean()), 3),
                     "pnl": round(pnl, 2), "cumulative_pnl": round(running, 2)})
    return rows


def _attach_books(frame: pd.DataFrame, books: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["line_key"] = frame["threshold"].round(1)
    if books.empty:
        for venue in consensus.VENUES:
            if f"p_{venue}" not in frame.columns:
                frame[f"p_{venue}"] = np.nan
        return frame
    books = books.copy()
    books["line_key"] = books["threshold"].round(1)
    books = books.groupby(["venue", "game_id", "gsis_id", "family", "line_key"], as_index=False)["p_fair"].mean()
    for venue, part in books.groupby("venue"):
        column = f"p_{venue}"
        part = part.rename(columns={"p_fair": column})
        frame = frame.merge(part[["game_id", "gsis_id", "family", "line_key", column]],
                            on=["game_id", "gsis_id", "family", "line_key"], how="left")
    for venue in consensus.VENUES:
        if f"p_{venue}" not in frame.columns:
            frame[f"p_{venue}"] = np.nan
    return frame


def _with_model(priced: pd.DataFrame, yards: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    yard_cols = ["gsis_id", "game_id", "family", "receiving_yards", "rushing_yards", *PROB_COLS]
    yards = yards[yard_cols].drop_duplicates(["gsis_id", "game_id", "family"])
    props = priced[priced["family"].isin(["rec_yds", "rush_yds"])].merge(yards, on=["gsis_id", "game_id", "family"], how="inner")
    curve = props[PROB_COLS].to_numpy(dtype=float)
    props["p_model"] = consensus.probability_at_line(props["threshold"].to_numpy(dtype=float), curve)
    props["actual_yards"] = np.where(props["family"] == "rec_yds", props["receiving_yards"], props["rushing_yards"])
    survival = np.column_stack([np.ones(len(props)), props[PROB_COLS].to_numpy(dtype=float), np.zeros(len(props))])
    grid = np.concatenate([[0.0], yardage.THRESHOLDS, [180.0]])
    props["expected_yards"] = np.trapezoid(survival, grid, axis=1)
    game_probs = games[["game_id", "proj_home_prob", "proj_margin"]].drop_duplicates("game_id")
    game_rows = priced[priced["family"] == "game_winner"].merge(game_probs, on="game_id", how="inner")
    home = game_rows["side_team"] == game_rows["home_team"]
    away = game_rows["side_team"] == game_rows["away_team"]
    game_rows["p_model"] = np.where(home, game_rows["proj_home_prob"],
                                    np.where(away, 1 - game_rows["proj_home_prob"], np.nan))
    game_rows["actual_yards"] = np.nan
    game_rows["expected_yards"] = np.nan
    shared = [c for c in props.columns if c in game_rows.columns]
    return pd.concat([props[shared], game_rows[shared]], ignore_index=True)


def _points(bets: pd.DataFrame) -> pd.DataFrame:
    if bets.empty or "home_margin" not in bets.columns:
        return bets
    home_needed = (((bets["side"] == "yes") & (bets["side_team"] == bets["home_team"]))
                   | ((bets["side"] == "no") & (bets["side_team"] == bets["away_team"])))
    signed = np.where(home_needed, bets["home_margin"], -bets["home_margin"])
    bets = bets.copy()
    bets["points_for_side"] = np.where(bets["family"] == "game_winner", signed, np.nan)
    return bets


def _money(summary: dict) -> str:
    if not summary.get("bets"):
        return "no bets."
    interval = summary["roi_ci95"]
    return (f"{summary['bets']} bets across {summary['games']} games, "
            f"settled our way {summary['win_rate']:.1%} of the time, "
            f"{summary['roi'] * 100:+.1f} cents per dollar "
            f"(games resampled: {interval[0] * 100:+.1f} to {interval[1] * 100:+.1f}).")


def _slice(bets: pd.DataFrame, early: bool) -> pd.DataFrame:
    if bets.empty or "week" not in bets.columns:
        return bets.iloc[0:0]
    week = pd.to_numeric(bets["week"], errors="coerce")
    return bets.loc[week <= 2] if early else bets.loc[week >= 3]


def _bundle(frame: pd.DataFrame) -> dict:
    """The frozen fee rule, the pre-set cutoffs, and the coverage curve. Nothing here is chosen from 2026."""
    sides = _points(consensus.priced_sides(frame))
    if sides.empty or "edge" not in sides.columns:
        sides = sides.iloc[0:0]
    bets = sides.loc[sides["edge"] > 0].reset_index(drop=True) if len(sides) else sides
    cutoffs = []
    for name, cutoff in consensus.EDGE_CUTOFFS:
        if sides.empty or "edge" not in sides.columns:
            part = sides
        elif cutoff <= 0:
            part = sides.loc[sides["edge"] > 0]
        else:
            part = sides.loc[sides["edge"] >= cutoff]
        cutoffs.append({"cutoff": name, "min_edge": cutoff, **consensus.summarize(part.reset_index(drop=True))})
    return {"families": _family_rows(bets), "weekly": _weekly(bets),
            "early": consensus.summarize(_slice(bets, True)),
            "later": consensus.summarize(_slice(bets, False)),
            "cutoffs": cutoffs, "coverage": consensus.coverage_curve(sides), "bets": bets}


def _block_lines(title: str, block: dict) -> list[str]:
    lines = [f"## {title}", "",
             "The frozen rule buys the ask when layer 1 is on that side of this price and the edge after "
             "the fee is above zero. The cutoffs below were named before this run. They are slices of the "
             "same one-line-per-player list. They were not used to change the fee or the model.",
             "",
             f"Weeks 1–2, the weeks with most Kalshi candles missing: {_money(block['early'])}",
             f"Weeks 3 onward: {_money(block['later'])}",
             "",
             "| Edge above the ask, after the fee | Bets | Games | Settled our way | Cents per dollar | 95% range |",
             "|---|---|---|---|---|---|"]
    for row in block["cutoffs"]:
        if not row["bets"]:
            lines.append(f"| {row['cutoff']} | 0 | 0 |  |  |  |")
            continue
        span = row["roi_ci95"]
        lines.append(f"| {row['cutoff']} | {row['bets']} | {row['games']} | {row['win_rate']:.1%} | "
                     f"{row['roi'] * 100:+.1f} | {span[0] * 100:+.1f} to {span[1] * 100:+.1f} |")
    lines += ["",
              "Hit rate against coverage. Eligible markets are one line per player and one side per game, "
              "ranked by edge after the fee, including edges that do not clear the fee. "
              "Coverage is the share of that list taken from the top.",
              "",
              "| Coverage | Bets | Settled our way | Cents per dollar | 95% range |",
              "|---|---|---|---|---|"]
    for row in block["coverage"]:
        if not row["bets"]:
            continue
        span = row["roi_ci95"]
        lines.append(f"| {row['coverage']:.0%} | {row['bets']} | {row['win_rate']:.1%} | "
                     f"{row['roi'] * 100:+.1f} | {span[0] * 100:+.1f} to {span[1] * 100:+.1f} |")
    lines.append("")
    for row in block["families"]:
        if row["bets"] == 0:
            lines.append(f"**{row['family']}**: no bet cleared the fee.")
            continue
        text = f"**{row['family']}**: {_money(row)}"
        if row["family"] in ("rec_yds", "rush_yds") and row["mean_actual_yards"] is not None:
            text += f" Those players averaged {row['mean_actual_yards']} yards. The lines averaged {row['mean_line']}."
        if row["family"] == "game_winner" and row["mean_points"] is not None:
            text += f" The score margin on the side the bet needed averaged {row['mean_points']} points."
        lines.append(text)
        lines.append("")
    if block["weekly"]:
        lines += ["| Week | Bets | Settled our way | Profit per contract, this week | Cumulative | Group |",
                  "|---|---|---|---|---|---|"]
        for row in block["weekly"]:
            note = "weeks 1–2" if row["week"] <= 2 else "week 3 on"
            lines.append(f"| {row['week']} | {row['bets']} | {row['win_rate']:.1%} | {row['pnl']:+.2f} | "
                         f"{row['cumulative_pnl']:+.2f} | {note} |")
    lines.append("")
    return lines


def _write(payload: dict) -> None:
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "model_v2_layer2.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    quotes_summary = payload["quotes"]
    lines = ["# model_v2 layer 2: consensus, then layer 1 against it", "",
             "Each 2026 week is priced with venue weights fit only on markets that kicked off earlier. "
             "The fee and the rule for betting were not chosen from 2026.",
             "",
             "The price of a yardage contract is the chance he clears the line if he plays. "
             "Layer 1 is scored the same way: the probability from the yardage ladder, not the chance he sits. "
             "A player who did not play, and a market Kalshi settled as neither yes nor no, is not in the bet count.",
             "",
             "## Gaps", ""]
    for gap in payload["gaps"]:
        lines.append(f"- {gap}")
    lines += ["", "## Prices used", "",
              f"{quotes_summary['markets']} Kalshi markets in the three families. "
              f"{quotes_summary['opened_after_kickoff']} opened after kickoff and were dropped. "
              f"{quotes_summary['with_candle']} have a quote at or before kickoff: an hourly candle, or a "
              f"15-second quote from the live stream when that is later "
              f"({quotes_summary.get('from_stream', 0)} came from the stream). "
              f"{quotes_summary['liquid']} of those are liquid: both sides, spread at most 10 cents, "
              f"and the quote is under two hours old.",
              "",
              f"Player names matched a roster on {quotes_summary['player_match_rate']} of yardage markets "
              f"that have a game. The consensus could be joined to a layer 1 probability on "
              f"{quotes_summary['matched_to_layer1']} liquid 2026 markets.",
              "",
              "Median move in Kalshi's fair price, among liquid markets that also had a liquid quote "
              "at that horizon: "
              + (", ".join(f"{label} {payload['moves'][label]}"
                           for label in ("24h", "6h", "1h") if payload["moves"].get(label) is not None)
                 or "none of the three horizons had a second quote")
              + ".",
              "",
              payload["weight_sentence"],
              "",
              "## The bet", "",
              "Buy at the ask when layer 1 is on that side of the consensus and the ask still leaves "
              "something after Kalshi's fee. The fee is the published schedule, rounded up to the next cent "
              "on a 100-contract order, then stated per contract. One line per player, the one with the "
              "largest edge. One side per game. Lines above 100.5 are outside the fitted ladder and are not bet. "
              f"{quotes_summary['above_ladder']} liquid yardage markets sat above that line.",
              ""]
    lines += _block_lines(payload["kalshi_title"], payload["vs_kalshi"])
    if payload["lists_match"]:
        lines += ["Layer 1 against the consensus is the same list on this run, because the consensus "
                  "is Kalshi's price. A run whose warehouse has the sportsbook tables will print a second list.",
                  ""]
    else:
        lines += _block_lines("Layer 1 against the consensus", payload["vs_consensus"])
    lines += ["Profit is per contract, in dollars. A winning contract pays 1.",
              "", "Flow, wallet scores, and the meta-model are not in this layer.", ""]
    (REPORTS / "model_v2_layer2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print((REPORTS / "model_v2_layer2.md").read_text())


def main(target: str | None = None, loaded: dict | None = None) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    """Returns the report payload, the bets, and the priced 2026 markets."""
    print("loading nflverse from the warehouse", flush=True)
    loaded = loaded or tables.load(target)
    print("game model", flush=True)
    games = game_model.walk_forward(features.game_frame(loaded))
    print("yardage model", flush=True)
    players = features.player_frame(loaded, games)
    yards = yardage.walk_forward(players, SEASON)
    print("kalshi markets", flush=True)
    wh = tables.open_warehouse(target)
    try:
        markets = quotes.load_markets(loaded["games"], loaded["rosters"], wh)
        print(f"reading quotes for {(~markets['opened_after_kickoff'].fillna(True)).sum()} markets", flush=True)
        candle = quotes.load_kalshi_quotes(markets, wh)
        print("books", flush=True)
        books = quotes.load_book_quotes(wh)
    finally:
        wh.close()
    priced = markets.merge(candle, on="ticker", how="left")
    priced = _attach_books(priced, books)
    history = priced[priced["kickoff_utc"].notna() & priced["p_kalshi"].notna()]
    week_weights = consensus.weights_by_week(history, SEASON)
    joined = _with_model(priced[priced["season"] == SEASON], yards, games)
    joined = consensus.add_consensus(joined, week_weights, SEASON)
    for label, column in (("24h", "p_h24"), ("6h", "p_h6"), ("1h", "p_h1")):
        if column in joined.columns:
            joined[f"move_{label}"] = joined["p_kalshi"] - joined[column]
    vs_kalshi = _bundle(joined.assign(consensus=joined["p_kalshi"]))
    vs_consensus = _bundle(joined)
    bets = vs_consensus["bets"]
    lists_match = vs_kalshi["cutoffs"] == vs_consensus["cutoffs"] and vs_kalshi["weekly"] == vs_consensus["weekly"]
    liquid = priced["liquid"].fillna(False)
    props = markets["family"].isin(["rec_yds", "rush_yds"]) & markets["game_id"].notna()
    matched = int(markets.loc[props, "gsis_id"].notna().sum())
    prop_n = int(props.sum())
    only_kalshi = all(set(weights) <= {"kalshi"} and abs(weights.get("kalshi", 0) - 1) < 1e-9
                      for weights in week_weights.values()) if week_weights else True
    if only_kalshi:
        weight_sentence = ("Every 2026 week puts weight 1 on Kalshi. No other venue had 30 settled "
                           "pre-kickoff prices before the week, so the consensus is Kalshi's de-vigged price.")
    else:
        weight_sentence = "Venue weights by week: " + json.dumps(week_weights)
    above = liquid & priced["family"].isin(["rec_yds", "rush_yds"]) & (priced["threshold"] > consensus.LADDER_MAX)
    gaps = quotes.venue_gaps(books)
    scored = markets[(markets["season"] == SEASON) & markets["home_margin"].notna()]
    if len(scored):
        gaps.append(f"The warehouse's last final is {scored['kickoff_utc'].max()}. Later 2026 games are not in the bet table.")
    thin = []
    if "snapshot_utc" in priced.columns:
        for week in (1, 2):
            part = priced[(priced["season"] == SEASON) & (priced["week"] == week)]
            if len(part) and part["snapshot_utc"].notna().mean() < 0.5:
                thin.append(f"{int(part['snapshot_utc'].notna().sum()):,} of {len(part):,} markets in week {week}")
        if thin:
            gaps.append("Weeks 1 and 2 are thin because most of their Kalshi candles are not in the warehouse: "
                        + ", and ".join(thin) + ".")
    payload = {
        "gaps": gaps,
        "quotes": {
            "markets": int(len(markets)),
            "opened_after_kickoff": int(markets["opened_after_kickoff"].fillna(False).sum()),
            "with_candle": int(priced["snapshot_utc"].notna().sum()) if "snapshot_utc" in priced else 0,
            "from_stream": int((priced["quote_source"] == "stream").sum()) if "quote_source" in priced else 0,
            "liquid": int(liquid.sum()),
            "player_match_rate": round(matched / prop_n, 3) if prop_n else None,
            "matched_to_layer1": int((joined["liquid"].fillna(False) & joined["p_model"].notna()
                                      & joined["consensus"].notna()).sum()),
            "above_ladder": int(above.sum()),
            "book_rows": int(len(books)),
        },
        "moves": _moves(priced[liquid]),
        "weights": {str(week): {venue: round(weight, 3) for venue, weight in weights.items()}
                    for week, weights in week_weights.items()},
        "weight_sentence": weight_sentence,
        "lists_match": lists_match,
        "kalshi_title": "Layer 1 against Kalshi",
        "vs_kalshi": {k: v for k, v in vs_kalshi.items() if k != "bets"},
        "vs_consensus": {k: v for k, v in vs_consensus.items() if k != "bets"},
    }
    out = Path(__file__).resolve().parents[1] / "data" / "model_v2"
    out.mkdir(parents=True, exist_ok=True)
    keep = [c for c in ("ticker", "family", "season", "game_id", "week", "gsis_id", "player_name", "threshold",
                        "side", "price", "fee", "edge", "won", "pnl", "p_model", "p_kalshi", "consensus",
                        "actual_yards", "expected_yards", "points_for_side", "snapshot_utc",
                        "yes_bid", "yes_ask", "outcome", "side_team", "home_team", "away_team", "home_margin",
                        "liquid", "quote_source") if c in bets.columns]
    if len(bets):
        bets[keep].to_parquet(out / "layer2_bets.parquet", index=False)
    market_keep = [c for c in ("ticker", "family", "season", "game_id", "week", "gsis_id", "player_name",
                               "threshold", "yes_bid", "yes_ask", "outcome", "p_model", "p_kalshi", "consensus",
                               "actual_yards", "expected_yards", "side_team", "home_team", "away_team",
                               "home_margin", "liquid", "snapshot_utc", "quote_source") if c in joined.columns]
    joined[market_keep].to_parquet(out / "layer2_markets.parquet", index=False)
    _write(payload)
    return payload, bets[keep] if len(bets) else bets, joined[market_keep]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["duckdb", "snowflake"], help="default: WAREHOUSE_TARGET")
    main(parser.parse_args().target)
