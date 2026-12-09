"""The edge board: where the model and the sportsbooks disagree most on upcoming games.

Run: python -m pipeline.board      (after ingest.nflverse, ingest.odds_api props and pipeline.odds)
Writes data/board/board.csv (every contract), data/board/board.md (the largest disagreements)
and a dated copy of the csv under data/board/history/ for grading once the games are played.

For every rushing and receiving yards contract a book is offering on a game not yet played, the
yards model gives its probability of the over, given that the player plays (a book voids the
bet if he does not). The board compares that with the price's break-even on each side:
edge = model probability of that side minus the break-even of its price, so a positive edge is
a bet the model thinks is underpriced.

The board is rebuilt in every refresh run: the morning board (refresh --mode board) and again in each
closing-price run shortly before kickoff (--mode close), so late injury news and late prices reach it.
When a book has stopped pricing a player it was offering earlier that day, the row says so: books
take a player's props down when he is ruled out or his role is in doubt, often before our injury data
knows. Each saved board is kept for grading; the scorecard counts each pick once, from the last board
made before kickoff.

Read it as a list of disagreements, not a list of bets. On two seasons of Kalshi prices the
model's rushing overs lost 12% to 16% and its unders landed within a few points of break-even
(reports/market_eval.md, "Overs and unders"), so board.md puts unders on established, healthy
players first and writes the reason for caution on every other row.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging

import numpy as np
import pandas as pd

from ingest import REPO_ROOT
from pipeline import features as ft
from pipeline import odds
from pipeline.yards import FAMILY_TARGETS, PROB_FLOOR, LadderModel, model_features, training_rows

log = logging.getLogger("board")

BOARD_DIR = REPO_ROOT / "data" / "board"
PRICE_FLOOR = -300  # a heavier favourite than this can hit often and still never pay
THIN_HISTORY_GAMES = 17  # fewer career games than this and the model trails the market badly
LONG_LAYOFF_DAYS = 16  # longer than this since his last game and the model's picture of his role is stale
FAMILY_LABEL = {"rec_yds": "receiving yards", "rush_yds": "rushing yards"}


def latest_contracts(props: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """The newest snapshot of each contract on a game that has not kicked off, matched to a player.

    A contract missing from its book's latest pull of that game and market is no longer on offer, so
    its old price is dropped: a bet can't be placed at a price the book has withdrawn. The exception is
    a player the book has taken down entirely: his rows stay, marked pulled_by_book, because a book
    removing a player is itself news (usually that he has been ruled out).
    """
    live = props[(props["commence_time"] > now) & props["gsis_id"].notna() & props["game_id"].notna()]
    pull = ["game_id", "book", "market"]
    live = live.assign(in_last_pull=live["fetched_at"].eq(live.groupby(pull)["fetched_at"].transform("max")))
    newest = live.sort_values("fetched_at").drop_duplicates(["game_id", "book", "market", "gsis_id", "line"],
                                                            keep="last")
    still_priced = newest.groupby(pull + ["gsis_id"])["in_last_pull"].transform("any")
    newest = newest.assign(pulled_by_book=~still_priced)
    newest = newest[newest["in_last_pull"] | newest["pulled_by_book"]]
    return newest.drop(columns="in_last_pull").reset_index(drop=True)


def inactives_known(rows: pd.DataFrame, now: pd.Timestamp) -> pd.Series:
    """Rows the pregame model may price: game-day inactives are in our data and the game kicked off before `now`.

    The features flag a whole week as known once any of its games has inactives, so on its own the flag marks a
    Sunday game known as soon as that week's Thursday game is played. A board made at `now` cannot know the
    inactives of a game that has not kicked off yet; board_replay.hide_hindsight applies the same rule.
    """
    return rows["inactive_known"].fillna(False).astype(bool) & (rows["kickoff_utc"] < now)


def score(contracts: pd.DataFrame, features: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Add the model's probability of the over and the edge on each side of every contract."""
    out = []
    for family, part in contracts.groupby("family"):
        rows = part.merge(features, on=["gsis_id", "game_id"], how="inner", suffixes=("", "_feat"))
        if rows.empty:
            continue
        season = int(rows["season"].max())
        # The pregame model was trained with game-day inactives known, so it is only used on rows whose
        # inactives are actually in our data. Being inside 90 minutes of kickoff is not enough: nflverse
        # publishes inactives after the games, so on a live board they are almost never known, and feeding
        # injury-report guesses to a model that expects known inactives would mislead it.
        known = inactives_known(rows, now)
        for mode, part_rows in (("pregame", rows[known]), ("friday", rows[~known])):
            if part_rows.empty:
                continue
            model = LadderModel(model_features(mode)).fit(training_rows(features, family, season),
                                                          FAMILY_TARGETS[family][0])
            # A sportsbook voids a player prop when the player does not play, so the price is a bet on
            # his yards given that he plays: P(active) is shown as a warning, not multiplied in.
            scored = part_rows.assign(
                information=mode, p_active=part_rows[f"p_active_{mode}"].fillna(1.0).to_numpy(),
                model_p_over=np.clip(model.prob_over(part_rows, part_rows["line"]), PROB_FLOOR, 1 - PROB_FLOOR),
                model_yards=model.mean(part_rows))
            out.append(scored)
    if not out:
        return pd.DataFrame()
    board = pd.concat(out, ignore_index=True).copy()
    over_edge = (board["model_p_over"] - board["over_breakeven"]).where(board["over_price"] >= PRICE_FLOOR)
    under_edge = ((1 - board["model_p_over"]) - board["under_breakeven"]).where(board["under_price"] >= PRICE_FLOOR)
    take_over = over_edge.fillna(-9) >= under_edge.fillna(-9)
    board = board.assign(
        side=np.where(take_over, "over", "under"), edge=np.where(take_over, over_edge, under_edge),
        price=np.where(take_over, board["over_price"], board["under_price"]),
        breakeven=np.where(take_over, board["over_breakeven"], board["under_breakeven"]),
        model_p_side=np.where(take_over, board["model_p_over"], 1 - board["model_p_over"]))
    board["flags"] = flags(board)
    keep = ["kickoff_utc", "game_id", "full_name", "team", "opponent", "position", "family", "book", "is_alt", "line",
            "side", "price", "breakeven", "model_p_side", "edge", "flags", "model_yards", "market_p_over",
            "model_p_over", "over_price", "under_price", "p_active", "information", "report_code", "depth_rank",
            "games_prior", "days_since_last", "pulled_by_book", "fetched_at", "gsis_id"]
    return board.dropna(subset=["edge"])[keep].sort_values("edge", ascending=False).reset_index(drop=True)


OVER_FLAG = "model overs lost in the backtest"


def flags(board: pd.DataFrame) -> pd.Series:
    """Reasons to distrust a disagreement, from where the model has trailed the market in backtests.

    Each one marks a case where the price probably reflects something the model cannot see. A row
    with no flag is an under on an established, healthy player: the model's least-bad spot so far.
    """
    pulled = (board["pulled_by_book"].fillna(False).astype(bool) if "pulled_by_book" in board
              else pd.Series(False, index=board.index))
    reasons = [
        (pulled, "a book stopped pricing him today: likely ruled out"),
        (board["p_active"] < 0.5, "our data says he is out, but a book is pricing him"),
        (board["side"] == "over", OVER_FLAG),
        (board["report_code"] > 0, "on the injury report"),
        (board["games_prior"].fillna(0) < THIN_HISTORY_GAMES, "few career games"),
        (board["days_since_last"].fillna(999) > LONG_LAYOFF_DAYS, "long layoff"),
    ]
    out = pd.Series("", index=board.index)
    for mask, text in reasons:
        out = out.where(~mask, out + np.where(out == "", "", "; ") + text)
    return out


def write(board: pd.DataFrame, top: int) -> None:
    BOARD_DIR.mkdir(parents=True, exist_ok=True)
    board.to_csv(BOARD_DIR / "board.csv", index=False)
    # keep every board as it stood, so its rows can be graded against results and closing prices later
    history = BOARD_DIR / "history"
    history.mkdir(exist_ok=True)
    board.to_csv(history / f"board_{board['fetched_at'].max():%Y%m%dT%H%MZ}.csv", index=False)
    # one line per player, market and side: the book whose price gives the model's side the most edge
    best = board.sort_values("edge", ascending=False).drop_duplicates(["gsis_id", "family", "side"])
    best = best[best["edge"] > 0]
    header = ["| Player | Game | Market | Bet | Price | Book | Break-even | Model | Edge | Model yards | Caution |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]

    def table(rows: pd.DataFrame) -> list[str]:
        return header + [
            f"| {r.full_name} ({r.position}) | {r.team} vs {r.opponent} | {FAMILY_LABEL[r.family]} | "
            f"{r.side} {r.line:g}{' (alt)' if r.is_alt else ''} | {r.price:+.0f} | {r.book} | {r.breakeven:.1%} | "
            f"{r.model_p_side:.1%} | {r.edge:+.1%} | {r.model_yards:.0f} | {r.flags} |" for r in rows.itertuples()]

    clean, flagged = best[best["flags"] == ""], best[best["flags"] != ""]
    lines = ["# Edge board", "",
             f"{len(board):,} contracts on {board['game_id'].nunique()} game(s), prices as of "
             f"{board['fetched_at'].max():%Y-%m-%d %H:%M} UTC. Edge is the model's probability of that side, given the "
             "player plays, minus the price's break-even. These are disagreements to look into and track on paper, "
             "not bets: no rule here has beaten its price in a backtest.", "",
             "## Unders on established, healthy players", "",
             "The model's least-bad spot so far: no injury designation, a real track record, playing recently.", ""]
    lines += table(clean.head(top)) if len(clean) else ["None on this slate."]
    lines += ["", "## Everything else", "",
              "Each of these has a known reason the price may be right and the model wrong.", ""]
    lines += table(flagged.head(top)) if len(flagged) else ["None on this slate."]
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
