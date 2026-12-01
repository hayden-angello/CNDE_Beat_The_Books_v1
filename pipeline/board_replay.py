"""Replay the edge board for a slate that has been played: the morning board vs. the last board before kickoff.

Run: python -m pipeline.board_replay       (needs landing/nflverse and landing/odds_api from the lake;
                                            no Snowflake, no API calls, no credits)
     python -m pipeline.board_replay --day 2026-11-29 --slate 12:00 --morning-cutoff 10:00 --close-cutoff 11:59

Times are Chicago time. The defaults are last Sunday's noon slate (Nov 29, 2026): the 9:00 board run
(its prices are the pulls saved by 10:00) against the 11:00 closing run (every pull saved before the
noon kickoffs).

For each cutoff the board is rebuilt exactly as pipeline.board builds it, from only the sportsbook pulls
saved by then, and every pick is graded by the books' rules against what happened. Nothing here touches
data/board/: the saved boards and the real scorecard are unchanged.

What the replay hides, so it can't use hindsight:
  - Prices pulled after each cutoff.
  - Who was inactive. nflverse records game-day inactives after the games, so the features for these
    games now know them; a live board never does. Every slate row is set back to "inactives unknown",
    so both boards use the injury report only, as they would have that morning.
The model itself is fitted on earlier seasons only (pipeline.yards.training_rows), and every rolling
input uses games before the one predicted (tests/test_features_leakage.py), so the slate is unseen data.
One thing it can't hide: which players are on the slate's weekly roster comes from the roster published
after the games, which can differ slightly from what was known that morning.

One slate is a few dozen picks, so luck swamps any difference in hit rate between the two boards. Read
the report for whether the changes behave as intended (stale prices gone, players a book took down
flagged, which picks moved and why), not as proof that one board wins more.

Writes reports/replay_<day>_<slate>.md and data/replay/replay_<day>_<slate>.csv.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging

import numpy as np
import pandas as pd

from ingest import REPO_ROOT
from pipeline import board, odds
from pipeline import features as ft

log = logging.getLogger("board_replay")

TZ = "America/Chicago"
OUT_DIR = REPO_ROOT / "data" / "replay"
REPORTS = REPO_ROOT / "reports"
SLATE_WINDOW = pd.Timedelta(minutes=59)  # games kicking off within this long of --slate make the slate
YARDS = {"rec_yds": "receiving_yards", "rush_yds": "rushing_yards"}


def local(day: str, clock: str) -> pd.Timestamp:
    return pd.Timestamp(f"{day} {clock}", tz=TZ).tz_convert("UTC")


def hide_hindsight(features: pd.DataFrame, slate_start: pd.Timestamp) -> pd.DataFrame:
    """Set every game from the slate on back to "inactives unknown", as a live board sees it."""
    later = features["kickoff_utc"] >= slate_start
    out = features.copy()
    out.loc[later, "inactive_known"] = False
    return out


def board_at(props: pd.DataFrame, features: pd.DataFrame, cutoff: pd.Timestamp, games: set) -> pd.DataFrame:
    """The board pipeline.board would have built at `cutoff`, for the slate's games only."""
    seen = props[(props["fetched_at"] <= cutoff) & props["game_id"].isin(games)]
    contracts = board.latest_contracts(seen, cutoff)
    if contracts.empty:
        return pd.DataFrame()
    return board.score(contracts, features, cutoff)


def picks(scored: pd.DataFrame) -> pd.DataFrame:
    """As the scorecard counts them: the best-priced contract per player, market and side, if its edge is positive."""
    if scored.empty:
        return scored
    best = scored[scored["edge"] > 0].sort_values("edge", ascending=False)
    return best.drop_duplicates(["gsis_id", "family", "side"]).reset_index(drop=True)


def grade(chosen: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """Won, lost, push or void at the price on the board, by the books' rules, with profit on one unit."""
    if chosen.empty:
        return chosen.assign(actual_yards=[], result=[], profit_units=[])
    outcome = features[["gsis_id", "game_id", "played"] + list(YARDS.values())]
    out = chosen.merge(outcome, on=["gsis_id", "game_id"], how="left")
    yards = np.where(out["family"] == "rec_yds", out["receiving_yards"], out["rushing_yards"])
    played = out["played"].fillna(False).astype(bool)
    out["actual_yards"] = np.where(played, np.nan_to_num(yards.astype(float)), np.nan)
    over = out["actual_yards"] > out["line"]
    under = out["actual_yards"] < out["line"]
    won = np.where(out["side"] == "over", over, under)
    out["result"] = np.select([~played, out["actual_yards"] == out["line"], won], ["void", "push", "won"], "lost")
    win_units = odds.profit_per_dollar(out["price"])
    out["profit_units"] = np.select([out["result"] == "won", out["result"] == "lost"], [win_units, -1.0], 0.0)
    return out.drop(columns=["played"] + list(YARDS.values()))


def summarize(graded: pd.DataFrame) -> dict:
    decided = graded[graded["result"].isin(["won", "lost"])]
    return {"picks": len(graded), "won": int((graded["result"] == "won").sum()),
            "lost": int((graded["result"] == "lost").sum()),
            "push_or_void": int(graded["result"].isin(["push", "void"]).sum()),
            "hit_rate": decided["result"].eq("won").mean() if len(decided) else np.nan,
            "breakeven_needed": decided["breakeven"].mean() if len(decided) else np.nan,
            "units": float(graded["profit_units"].sum()),
            "roi": graded["profit_units"].sum() / len(decided) if len(decided) else np.nan}


def compare(morning: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
    """One row per player, market and side picked by either board, with what changed between them."""
    key = ["gsis_id", "family", "side"]
    cols = ["full_name", "team", "line", "price", "book", "edge", "flags", "result", "profit_units", "actual_yards"]
    both = morning[key + cols].merge(close[key + cols], on=key, how="outer", suffixes=("_morning", "_close"),
                                     indicator=True)
    both["full_name"] = both["full_name_morning"].fillna(both["full_name_close"])
    both["actual_yards"] = both["actual_yards_morning"].fillna(both["actual_yards_close"])
    same_bet = (both["line_morning"] == both["line_close"]) & (both["price_morning"] == both["price_close"])
    both["change"] = np.select(
        [both["_merge"] == "left_only", both["_merge"] == "right_only", same_bet],
        ["dropped by the closing board", "new on the closing board", "same bet"], "same side, new line or price")
    return both.drop(columns=["_merge", "full_name_morning", "full_name_close", "actual_yards_morning",
                              "actual_yards_close"]).sort_values(["change", "full_name"]).reset_index(drop=True)


def write_report(name: str, settings: dict, morning: pd.DataFrame, close: pd.DataFrame, changes: pd.DataFrame,
                 pulled: pd.DataFrame) -> str:
    def row(label: str, s: dict) -> str:
        pct = lambda v: "" if pd.isna(v) else f"{v:.1%}"
        return (f"| {label} | {s['picks']} | {s['won']} | {s['lost']} | {s['push_or_void']} | {pct(s['hit_rate'])} | "
                f"{pct(s['breakeven_needed'])} | {s['units']:+.2f} | {pct(s['roi'])} |")

    lines = [f"# Board replay: {settings['slate']}", "",
             f"Games: {settings['games']}. Morning board: pulls saved by {settings['morning']}. Closing board: pulls "
             f"saved by {settings['close']}. Both built with today's `pipeline.board`, inactives hidden, graded by "
             "the books' rules at the price on the board.", "",
             f"Sportsbook pulls found for these games (Chicago time): {settings['pulls']}.", "",
             "One slate is too few picks to say which board wins more: with 30 picks, luck alone moves the hit rate "
             "by about 9 points either way. Read this for what changed and why.", "",
             "## Record", "",
             "| Board | Picks | Won | Lost | Push/void | Hit rate | Break-even needed | Units | ROI |",
             "|---|---|---|---|---|---|---|---|---|"]
    for label, part in (("Morning, all picks", morning), ("Closing, all picks", close),
                        ("Morning, unflagged unders", morning[morning["flags"] == ""]),
                        ("Closing, unflagged unders", close[close["flags"] == ""])):
        lines.append(row(label, summarize(part)))
    lines += ["", "## What changed between the two boards", ""]
    counts = changes["change"].value_counts()
    lines += [f"- {kind}: {int(counts.get(kind, 0))}" for kind in
              ("same bet", "same side, new line or price", "dropped by the closing board", "new on the closing board")]
    moved = changes[changes["change"] != "same bet"]
    if len(moved):
        lines += ["", "| Player | Market | Side | Change | Morning bet | Closing bet | Yards | Result (morning / closing) | "
                  "Closing flags |", "|---|---|---|---|---|---|---|---|---|"]
        bet = lambda line, price, book: "" if pd.isna(line) else f"{line:g} at {price:+.0f} ({book})"
        for r in moved.itertuples():
            yards = "did not play" if pd.isna(r.actual_yards) else f"{r.actual_yards:.0f}"
            results = f"{r.result_morning if isinstance(r.result_morning, str) else '-'} / " \
                      f"{r.result_close if isinstance(r.result_close, str) else '-'}"
            lines.append(f"| {r.full_name} | {board.FAMILY_LABEL[r.family]} | {r.side} | {r.change} | "
                         f"{bet(r.line_morning, r.price_morning, r.book_morning)} | "
                         f"{bet(r.line_close, r.price_close, r.book_close)} | {yards} | {results} | "
                         f"{r.flags_close if isinstance(r.flags_close, str) else ''} |")
    lines += ["", "## Players a book stopped pricing before kickoff", ""]
    if pulled.empty:
        lines.append("None: every player priced in the morning was still priced by the same books at the close.")
    else:
        lines += ["| Player | Book | Played? |", "|---|---|---|"]
        lines += [f"| {r.full_name} | {r.book} | {'yes' if r.played else 'no'} |" for r in pulled.itertuples()]
        caught = int((~pulled.drop_duplicates("gsis_id")["played"]).sum())
        lines += ["", f"{caught} of {pulled['gsis_id'].nunique()} players flagged this way did not play."]
    text = "\n".join(lines) + "\n"
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"{name}.md").write_text(text, encoding="utf-8")
    return text


def main(day: str, slate: str, morning_cutoff: str, close_cutoff: str) -> None:
    slate_start = local(day, slate)
    morning_at, close_at = local(day, morning_cutoff), local(day, close_cutoff)
    if not morning_at < close_at < slate_start:
        raise SystemExit("Need morning cutoff < closing cutoff < slate kickoff.")
    features = ft.build_features(ft.load_tables())
    kickoffs = features.drop_duplicates("game_id").set_index("game_id")["kickoff_utc"]
    games = set(kickoffs[kickoffs.between(slate_start, slate_start + SLATE_WINDOW)].index)
    if not games:
        raise SystemExit(f"No games kick off at {slate} on {day} (Chicago time).")
    played_games = features[features["game_id"].isin(games)].groupby("game_id")["game_played"].any()
    if not played_games.all():
        raise SystemExit("These games aren't in the results yet; rerun after ingest.nflverse picks them up.")
    masked = hide_hindsight(features, slate_start)
    props = odds.attach_games_and_players(odds.load_props(), features)
    slate_props = props[props["game_id"].isin(games)]
    pulls = sorted(slate_props["fetched_at"].dt.tz_convert(TZ).dt.strftime("%a %H:%M").unique())
    log.info("pulls for the slate: %s", pulls)
    if slate_props[slate_props["fetched_at"] > morning_at].empty:
        log.warning("no pull after the morning cutoff: the closing board will equal the morning board")

    boards = {label: board_at(props, masked, cutoff, games) for label, cutoff in
              (("morning", morning_at), ("close", close_at))}
    if boards["morning"].empty or boards["close"].empty:
        missing = "morning" if boards["morning"].empty else "closing"
        raise SystemExit(f"No sportsbook prices for these games by the {missing} cutoff, so there is no {missing} "
                         f"board to replay. Pulls found (Chicago time): {', '.join(pulls) or 'none'}.")
    graded = {label: grade(picks(b), features) for label, b in boards.items()}
    changes = compare(graded["morning"], graded["close"])
    close_board = boards["close"]
    pulled = pd.DataFrame(columns=["gsis_id", "full_name", "book", "played"])
    if not close_board.empty and close_board["pulled_by_book"].any():
        pulled = (close_board[close_board["pulled_by_book"]].drop_duplicates(["gsis_id", "book"])
                  [["gsis_id", "full_name", "book", "game_id"]]
                  .merge(features[["gsis_id", "game_id", "played"]], on=["gsis_id", "game_id"], how="left"))
        pulled["played"] = pulled["played"].fillna(False).astype(bool)

    name = f"replay_{day.replace('-', '')}_{slate.replace(':', '')}"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pd.concat([g.assign(board=label) for label, g in graded.items()], ignore_index=True).to_csv(
        OUT_DIR / f"{name}.csv", index=False)
    fmt = lambda t: t.tz_convert(TZ).strftime("%a %b %d %H:%M")
    settings = {"slate": f"{fmt(slate_start)} Chicago", "games": ", ".join(sorted(games)), "morning": fmt(morning_at),
                "close": fmt(close_at), "pulls": ", ".join(pulls) or "none"}
    print(write_report(name, settings, graded["morning"], graded["close"], changes, pulled))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--day", default="2026-11-29", help="game day, Chicago time")
    parser.add_argument("--slate", default="12:00", help="kickoff time of the slate, Chicago time")
    parser.add_argument("--morning-cutoff", default="10:00", help="the morning board uses pulls saved by then")
    parser.add_argument("--close-cutoff", default="11:59", help="the closing board uses pulls saved by then")
    options = parser.parse_args()
    main(options.day, options.slate, options.morning_cutoff, options.close_cutoff)
