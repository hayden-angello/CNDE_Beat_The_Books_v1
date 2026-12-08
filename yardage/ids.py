"""Match Kalshi titles and DraftKings names to the player-game table.

Unmatched rows are written under data/yardage/. A market price is never a feature; this module
only attaches an nflverse id to a name.
"""
from __future__ import annotations

import logging

import pandas as pd

from pipeline.odds import PROPS_DIR, load_props
from pipeline.silver import (
    KALSHI,
    build_dim_game,
    build_dim_market,
    build_dim_player,
    load_kalshi_markets,
    normalize_name,
)
from yardage import config as cfg

log = logging.getLogger("yardage.ids")


def match_book_names(props: pd.DataFrame, player_game: pd.DataFrame, schedule: pd.DataFrame) -> pd.DataFrame:
    """Attach game_id and player_id to sportsbook prop rows.

    A name is matched only when it is unique among the players in that game's table. Two
    players with the same normalized name are left unmatched and marked ambiguous.
    """
    props = props.copy()
    if "game_id" not in props.columns:
        props["game_id"] = pd.NA
    if props.empty:
        props["player_id"] = pd.Series(dtype=object)
        props["match_reason"] = pd.Series(dtype=object)
        return props

    props["name_key"] = props["player_name"].map(normalize_name)
    if props["game_id"].isna().any() and {"home_team", "away_team", "commence_time"}.issubset(props.columns):
        props = _attach_game_id(props, schedule)

    names = player_game[["game_id", "player_id", "player_name", "stat"]].copy()
    names["name_key"] = names["player_name"].map(normalize_name)
    dup = names.duplicated(["game_id", "name_key", "stat"], keep=False)
    ambiguous = set(zip(names.loc[dup, "game_id"], names.loc[dup, "name_key"], names.loc[dup, "stat"]))
    unique = names.loc[~dup, ["game_id", "name_key", "stat", "player_id"]]
    # Missing game ids must not join to each other.
    has_game = props["game_id"].notna()
    merged = props.loc[has_game].merge(unique, on=["game_id", "name_key", "stat"], how="left")
    merged = pd.concat([merged, props.loc[~has_game]], ignore_index=True)
    reasons = []
    for game_id, name_key, stat, player_id in zip(
            merged["game_id"], merged["name_key"], merged["stat"], merged["player_id"]):
        key = (game_id, name_key, stat)
        if pd.isna(game_id):
            reasons.append("no_game")
        elif pd.notna(player_id):
            reasons.append("matched")
        elif key in ambiguous:
            reasons.append("ambiguous")
        else:
            reasons.append("no_name_match")
    merged["match_reason"] = reasons
    return merged.drop(columns=["name_key"])


def _attach_game_id(props: pd.DataFrame, schedule: pd.DataFrame) -> pd.DataFrame:
    """Map home and away abbreviations to the game whose kickoff is within 36 hours of the listing."""
    home = (schedule[["game_id", "team", "opp", "kickoff_utc"]]
            .rename(columns={"team": "home_team", "opp": "away_team", "game_id": "sched_game_id"}))
    attached = props.merge(home, on=["home_team", "away_team"], how="left")
    gap = (attached["kickoff_utc"] - attached["commence_time"]).abs()
    attached = attached[gap.isna() | (gap <= pd.Timedelta(hours=36))].copy()
    attached["game_id"] = attached["game_id"].fillna(attached["sched_game_id"])
    identity = [c for c in props.columns if c != "game_id"]
    attached = attached.sort_values("kickoff_utc").drop_duplicates(identity, keep="first")
    return attached.drop(columns=["sched_game_id", "kickoff_utc"])


def _family_stat(family: pd.Series) -> pd.Series:
    return family.map(cfg.FAMILY_TO_STAT)


def score_kalshi(markets: pd.DataFrame, player_game: pd.DataFrame) -> pd.DataFrame:
    """Add stat, in_scope, and match_reason to a dim_market-shaped frame."""
    out = markets.copy()
    out["stat"] = _family_stat(out["family"])
    player = out["stat"].notna()
    keys = player_game[["game_id", "player_id", "stat"]].drop_duplicates()
    keys = keys.rename(columns={"player_id": "gsis_id"}).assign(_in=1)
    # Null ids must not join to each other.
    named = out["gsis_id"].notna() & out["game_id"].notna() & out["stat"].notna()
    tagged = out.loc[named].merge(keys, on=["game_id", "gsis_id", "stat"], how="left")
    tagged = pd.concat([tagged, out.loc[~named]], ignore_index=True)
    tagged["in_scope"] = tagged["_in"].eq(1) if "_in" in tagged.columns else False
    tagged = tagged.drop(columns=["_in"], errors="ignore")
    # Reasons are computed from this frame's own columns. The pre-concat index is not reused.
    is_yard = tagged["stat"].notna()
    reasons = pd.Series("matched", index=tagged.index)
    reasons.loc[~is_yard] = "not_a_yardage_market"
    reasons.loc[is_yard & tagged["game_id"].isna()] = "no_game"
    reasons.loc[is_yard & tagged["game_id"].notna() & tagged["gsis_id"].isna()] = "no_name_match"
    reasons.loc[is_yard & tagged["gsis_id"].notna() & ~tagged["in_scope"]] = "out_of_scope"
    tagged["match_reason"] = reasons
    return tagged


def load_and_score_kalshi(player_game: pd.DataFrame) -> pd.DataFrame | None:
    """Score every saved Kalshi market. None when the market files have not been downloaded."""
    folder = KALSHI / "markets"
    if not folder.exists() or not any(folder.glob("*.jsonl")):
        log.info("no Kalshi market files in %s", folder)
        return None
    markets = load_kalshi_markets()
    dim = build_dim_market(markets, build_dim_game(), build_dim_player())
    return score_kalshi(dim, player_game)


def load_and_score_draftkings(player_game: pd.DataFrame, schedule: pd.DataFrame) -> pd.DataFrame | None:
    """Score DraftKings prop rows. None when no Odds API snapshots are on disk."""
    if not PROPS_DIR.exists() or not any(PROPS_DIR.glob("*/*.json")):
        log.info("no DraftKings snapshots in %s", PROPS_DIR)
        return None
    props = load_props()
    props = props[props["book"] == "draftkings"].copy()
    if props.empty:
        log.info("odds snapshots exist but none are DraftKings")
        return props
    props["stat"] = props["market"].map({
        "player_rush_yds": cfg.STAT_RUSH, "player_rush_yds_alternate": cfg.STAT_RUSH,
        "player_reception_yds": cfg.STAT_REC, "player_reception_yds_alternate": cfg.STAT_REC,
    })
    props = props[props["stat"].notna()]
    return match_book_names(props, player_game, schedule)


def _rate_table(frame: pd.DataFrame, group: str) -> list[str]:
    lines = ["| Group | Rows | Matched id | In the player-game table |", "|---|---:|---:|---:|"]
    for key, part in frame.groupby(group):
        identified = part["match_reason"].isin(["matched", "out_of_scope"])
        in_model = part["match_reason"].eq("matched")
        lines.append(f"| {key} | {len(part)} | {identified.mean():.1%} | {in_model.mean():.1%} |")
    return lines


def write_report(player_game: pd.DataFrame, kalshi: pd.DataFrame | None,
                 draftkings: pd.DataFrame | None) -> None:
    """Write the step-1 match report and the full unmatched logs."""
    cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
    counts = player_game.groupby("stat").size()
    qbs = int((player_game["scope_reason"] == "qb_designed").sum())
    lines = [
        "# Yardage model step 1: player-game table and identity match",
        "",
        f"Built from local nflverse files, seasons {int(player_game['season'].min())}"
        f"–{int(player_game['season'].max())}.",
        "",
        "## Player-game table",
        "",
        f"- Rows: {len(player_game):,}",
        f"- Receiving: {int(counts.get(cfg.STAT_REC, 0)):,}",
        f"- Rushing: {int(counts.get(cfg.STAT_RUSH, 0)):,}",
        f"- Quarterback rushing rows (previous four games averaged at least "
        f"{cfg.DESIGNED_RUSH_MIN:.0f} designed rushes): {qbs:,}",
        f"- File: `{cfg.PLAYER_GAME_PATH.relative_to(cfg.REPORT_PATH.parents[1])}`",
        "",
    ]
    if kalshi is None:
        lines += ["## Kalshi", "", "Market files are not on this machine, so the match rate was not computed.", ""]
    else:
        yards = kalshi[kalshi["stat"].notna()].copy()
        missed = yards[yards["match_reason"] != "matched"]
        missed.to_csv(cfg.UNMATCHED_KALSHI_PATH, index=False)
        lines += ["## Kalshi", ""] + _rate_table(yards, "stat") + [
            "",
            "A matched id can still be outside the table. Rushing scope is running backs, plus "
            "quarterbacks whose previous four games averaged at least "
            f"{cfg.DESIGNED_RUSH_MIN:.0f} designed rushes. Receiving scope is wide receivers, "
            "tight ends, and running backs.",
            "",
            f"Unmatched yardage rows: {len(missed):,} written to `data/yardage/{cfg.UNMATCHED_KALSHI_PATH.name}`.",
            "",
        ]
        outside = missed[missed["match_reason"] == "out_of_scope"]
        if not outside.empty and "gsis_id" in outside:
            players = pd.read_parquet(cfg.NFLVERSE / "players" / "players.parquet",
                                     columns=["gsis_id", "position"])
            outside = outside.assign(position=outside["gsis_id"].map(
                players.drop_duplicates("gsis_id").set_index("gsis_id")["position"]))
            lines += ["Out of scope by position and stat:", ""]
            lines.append("| Position | Stat | Markets |")
            lines.append("|---|---|---:|")
            counts = (outside.assign(position=outside["position"].fillna("unknown"))
                      .groupby(["position", "stat"]).size().sort_values(ascending=False))
            for (pos, stat), n in counts.items():
                lines.append(f"| {pos} | {stat} | {int(n)} |")
            lines.append("")
        lines += ["Top unmatched names:", ""]
        if missed.empty:
            lines.append("None.")
        else:
            top = (missed.groupby(["player_name", "stat", "match_reason"]).size()
                   .sort_values(ascending=False).head(25))
            lines.append("| Name | Stat | Reason | Markets |")
            lines.append("|---|---|---|---:|")
            for (name, stat, reason), n in top.items():
                lines.append(f"| {name} | {stat} | {reason} | {int(n)} |")
        lines.append("")
    if draftkings is None:
        lines += ["## DraftKings", "",
                  f"No Odds API snapshots under `{PROPS_DIR}`. The name matcher is covered by a unit test. "
                  "The live match rate waits on a props pull.", ""]
    else:
        missed = draftkings[draftkings["match_reason"] != "matched"]
        missed.to_csv(cfg.UNMATCHED_DK_PATH, index=False)
        lines += ["## DraftKings", ""] + _rate_table(draftkings, "stat") + [
            "", f"Unmatched rows: {len(missed):,} written to `{cfg.UNMATCHED_DK_PATH.name}`.", ""]
    cfg.REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    cfg.REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("wrote %s", cfg.REPORT_PATH)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from yardage.player_game import build, team_schedule

    table = build()
    kalshi = load_and_score_kalshi(table)
    games = build_dim_game()
    schedule = team_schedule(games)
    draftkings = load_and_score_draftkings(table, schedule)
    write_report(table, kalshi, draftkings)
