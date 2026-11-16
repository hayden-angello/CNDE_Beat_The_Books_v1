"""The edge board: where the model and the sportsbooks disagree most on upcoming games.

Run: python -m pipeline.board      (after ingest.nflverse, ingest.odds_api props and pipeline.odds)
Writes data/board/board.csv (every contract) and data/board/board.md (the largest disagreements).

For every rushing and receiving yards contract a book is offering on a game not yet played, the
yards model gives its probability of the over; the board compares that with the price's
break-even on each side. edge = model probability of that side minus the break-even of its
price, so a positive edge is a bet the model thinks is underpriced.

Read it as a list of disagreements, not a list of bets. On two seasons of Kalshi prices the
model's disagreements lost money on overs and roughly broke even on unders
(reports/market_eval.md), so the board is for paper tracking until that changes.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging

import numpy as np
import pandas as pd

from ingest import REPO_ROOT
from pipeline import features as ft
from pipeline import odds
from pipeline.yards import FAMILY_TARGETS, LadderModel, apply_availability, model_features, training_rows

log = logging.getLogger("board")

BOARD_DIR = REPO_ROOT / "data" / "board"
INACTIVES_KNOWN_MINUTES = 90  # teams name their inactive players this long before kickoff
PRICE_FLOOR = -300  # a heavier favourite than this can hit often and still never pay
FAMILY_LABEL = {"rec_yds": "receiving yards", "rush_yds": "rushing yards"}


def latest_contracts(props: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """The newest snapshot of each contract on a game that has not kicked off, matched to a player."""
    live = props[(props["commence_time"] > now) & props["gsis_id"].notna() & props["game_id"].notna()]
    newest = live.sort_values("fetched_at").drop_duplicates(["game_id", "book", "market", "gsis_id", "line"],
                                                            keep="last")
    return newest.reset_index(drop=True)


def score(contracts: pd.DataFrame, features: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Add the model's probability of the over and the edge on each side of every contract."""
    out = []
    for family, part in contracts.groupby("family"):
        rows = part.merge(features, on=["gsis_id", "game_id"], how="inner", suffixes=("", "_feat"))
        if rows.empty:
            continue
        season = int(rows["season"].max())
        # inactives are public from 90 minutes before kickoff; before that only the injury report is
        minutes_out = (rows["commence_time"] - now).dt.total_seconds() / 60
        for mode, part_rows in ((("pregame", rows[minutes_out <= INACTIVES_KNOWN_MINUTES])),
                                ("friday", rows[minutes_out > INACTIVES_KNOWN_MINUTES])):
            if part_rows.empty:
                continue
            model = LadderModel(model_features(mode)).fit(training_rows(features, family, season),
                                                          FAMILY_TARGETS[family][0])
            p_active = part_rows[f"p_active_{mode}"].fillna(1.0).to_numpy()
            scored = part_rows.assign(
                information=mode, p_active=p_active,
                model_p_over=apply_availability(model.prob_over(part_rows, part_rows["line"]), p_active),
                model_yards=model.mean(part_rows) * p_active)
            out.append(scored)
    if not out:
        return pd.DataFrame()
    board = pd.concat(out, ignore_index=True)
    board["over_edge"] = board["model_p_over"] - board["over_breakeven"]
    board["under_edge"] = (1 - board["model_p_over"]) - board["under_breakeven"]
    over_ok = board["over_price"] >= PRICE_FLOOR
    under_ok = board["under_price"] >= PRICE_FLOOR
    board["over_edge"], board["under_edge"] = board["over_edge"].where(over_ok), board["under_edge"].where(under_ok)
    take_over = board["over_edge"].fillna(-9) >= board["under_edge"].fillna(-9)
    board["side"] = np.where(take_over, "over", "under")
    board["edge"] = np.where(take_over, board["over_edge"], board["under_edge"])
    board["price"] = np.where(take_over, board["over_price"], board["under_price"])
    board["breakeven"] = np.where(take_over, board["over_breakeven"], board["under_breakeven"])
    board["model_p_side"] = np.where(take_over, board["model_p_over"], 1 - board["model_p_over"])
    keep = ["kickoff_utc", "game_id", "full_name", "team", "opponent", "position", "family", "book", "is_alt", "line",
            "side", "price", "breakeven", "model_p_side", "edge", "model_yards", "market_p_over", "model_p_over",
            "over_price", "under_price", "p_active", "information", "report_code", "depth_rank", "fetched_at",
            "gsis_id"]
    return board.dropna(subset=["edge"])[keep].sort_values("edge", ascending=False).reset_index(drop=True)


def write(board: pd.DataFrame, top: int) -> None:
    BOARD_DIR.mkdir(parents=True, exist_ok=True)
    board.to_csv(BOARD_DIR / "board.csv", index=False)
    # one line per player and market: the best-priced book for the side the model prefers
    best = board.sort_values("edge", ascending=False).drop_duplicates(["gsis_id", "family", "side"]).head(top)
    lines = ["# Edge board", "",
             f"{len(board):,} contracts on {board['game_id'].nunique()} games, prices as of "
             f"{board['fetched_at'].max():%Y-%m-%d %H:%M} UTC. Edge is the model's probability of that side minus "
             "the price's break-even. These are disagreements to track on paper, not bets: in the backtest the "
             "model's overs lost money and its unders roughly broke even.", "",
             "| Player | Game | Market | Bet | Price | Book | Break-even | Model | Edge | Model yards |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for row in best.itertuples():
        lines.append(f"| {row.full_name} ({row.position}) | {row.team} vs {row.opponent} | {FAMILY_LABEL[row.family]} | "
                     f"{row.side} {row.line:g} | {row.price:+.0f} | {row.book} | {row.breakeven:.1%} | "
                     f"{row.model_p_side:.1%} | {row.edge:+.1%} | {row.model_yards:.0f} |")
    (BOARD_DIR / "board.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(top: int) -> None:
    features = ft.build_features(ft.load_tables())
    props = odds.attach_games_and_players(odds.load_props(), features)
    now = pd.Timestamp.now(tz="UTC")
    board = score(latest_contracts(props, now), features, now)
    if board.empty:
        raise SystemExit("No open contracts matched to an upcoming game. Run `python -m ingest.odds_api props` first.")
    write(board, top)
    print((BOARD_DIR / "board.md").read_text())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=25, help="rows in board.md")
    main(parser.parse_args().top)
