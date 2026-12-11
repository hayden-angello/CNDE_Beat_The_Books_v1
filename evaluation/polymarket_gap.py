"""Test 8, the Polymarket gap: Polymarket's last trade on a game-winner market's team minus Kalshi's price, as a
signal file.

Run:
    python -m evaluation.polymarket_gap --target snowflake      (after python -m evaluation.polymarket_history)

It reads the game-winner markets from the warehouse (sql/signals/polymarket_markets.sql), Kalshi's price at each
snapshot from the Gold file the combiner reads (`market_prob`), and Polymarket's events and trades from
data/polymarket_history/. Each game is matched to the Polymarket event whose two outcomes are its two teams (by
nickname) and whose game start, or end time when it has none, is within 36 hours of our kickoff. A game with no
such event, or with more than one, gets no row.

The leak rule, fixed before any result was seen: a market's Polymarket price is the price of the last trade of
its side team's token strictly before snapshot_utc. When there is no such trade, or it is more than 6 hours
older than the snapshot, the value is empty (the combiner fills it with the training mean).

Writes data/signals/polymarket.parquet (`ticker`, `polymarket_gap`) and reports/polymarket_gap.md and .json. The
Brier scores in the report are a reported result only; no rule here was changed after seeing them.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import numpy as np
import pandas as pd

from evaluation import combiner, metrics
from evaluation.polymarket_history import HISTORY
from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from pipeline.odds import TEAM_CODES
from warehouse import REPORTS, SQL_DIR

log = logging.getLogger("evaluation.polymarket_gap")

SIGNALS = REPO_ROOT / "data" / "signals"
QUERY_PATH = SQL_DIR / "signals" / "polymarket_markets.sql"
NICKNAMES = {full_name.split()[-1]: code for full_name, code in TEAM_CODES.items()}  # "Vikings" -> "MIN"
NICKNAMES["LAR"] = "LA"  # two 2025 Rams events name the outcome "LAR" (nfl-la-car-2025-11-30, nfl-la-ari-2025-12-07)
MATCH_WINDOW = pd.Timedelta(hours=36)
MAX_TRADE_AGE = pd.Timedelta(hours=6)


def season_of(when: pd.Series) -> pd.Series:
    """The NFL season a UTC time falls in: a season's games run from September to February."""
    return when.dt.year.where(when.dt.month >= 6, when.dt.year - 1)


def event_teams(events: pd.DataFrame) -> pd.DataFrame:
    """Events whose two outcomes are both team nicknames, with `team_0`, `team_1`, `pair` and `event_time`.
    Events with any other outcome name are logged and left out."""
    teams = events.assign(team_0=events["outcome_0_name"].map(NICKNAMES), team_1=events["outcome_1_name"].map(NICKNAMES))
    named = teams.dropna(subset=["team_0", "team_1"]).copy()
    for row in teams[teams[["team_0", "team_1"]].isna().any(axis=1)].itertuples():
        log.info("event %s %s left out: outcomes %r and %r are not both team nicknames", row.event_id, row.slug,
                 row.outcome_0_name, row.outcome_1_name)
    named["pair"] = [" ".join(sorted(pair)) for pair in zip(named["team_0"], named["team_1"])]
    named["event_time"] = named["game_start_utc"].fillna(named["end_utc"])
    log.info("events with two team outcomes: %d of %d", len(named), len(events))
    return named


def match_games(games: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """One row per game: `match` is 'matched', 'no event' or 'more than one event', and `event_id` is the event
    of a matched game. An event that fits more than one game makes each of those games 'more than one event'."""
    keyed = games.assign(pair=[" ".join(sorted(pair)) for pair in zip(games["home_team"], games["away_team"])])
    pairs = keyed.merge(events[["event_id", "pair", "event_time"]], on="pair", how="inner")
    pairs = pairs[(pairs["event_time"] - pairs["kickoff_utc"]).abs() <= MATCH_WINDOW]
    games_per_event = pairs.groupby("event_id")["game_key"].transform("nunique")
    events_per_game = pairs.groupby("game_key")["event_id"].transform("nunique")
    pairs = pairs.assign(clean=(games_per_event == 1) & (events_per_game == 1))
    status = pairs.groupby("game_key").agg(clean=("clean", "all"), event_id=("event_id", "first"))
    out = games.merge(status, left_on="game_key", right_index=True, how="left")
    out["match"] = np.where(out["event_id"].isna(), "no event",
                            np.where(out["clean"].eq(True), "matched", "more than one event"))
    out.loc[out["match"] != "matched", "event_id"] = None
    for row in out[out["match"] == "more than one event"].itertuples():
        candidates = pairs.loc[pairs["game_key"] == row.game_key, "event_id"].tolist()
        log.warning("game %s (%s at %s, %s) fits more than one event %s, or its event fits another game: no value",
                    row.game_key, row.away_team, row.home_team, row.kickoff_utc, candidates)
    for row in out[out["match"] == "no event"].itertuples():
        log.info("game %s (%s at %s, %s): no Polymarket event", row.game_key, row.away_team, row.home_team,
                 row.kickoff_utc)
    return out.drop(columns="clean")


def side_tokens(markets: pd.DataFrame, events: pd.DataFrame) -> pd.Series:
    """The Polymarket token of each market's side team in its matched event (None for an unmatched market)."""
    joined = markets[["event_id", "side_team"]].merge(events, on="event_id", how="left")
    token = np.where(joined["team_0"] == joined["side_team"], joined["outcome_0_token_id"],
                     np.where(joined["team_1"] == joined["side_team"], joined["outcome_1_token_id"], None))
    return pd.Series(token, index=markets.index, name="token_id")


def last_trade_before(markets: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """`trade_utc` and `polymarket_price` of the last trade of each market's `token_id` strictly before its
    `snapshot_utc` (empty when there is none). Trades are oldest first; among trades in the same second the one
    later in the tape counts as the last."""
    with_token = markets[markets["token_id"].notna()].reset_index()
    with_token["snapshot_utc"] = with_token["snapshot_utc"].astype("datetime64[ns, UTC]")
    ordered_trades = (trades[["token_id", "trade_utc", "price"]].reset_index(drop=True)
                      .astype({"trade_utc": "datetime64[ns, UTC]"}).sort_values("trade_utc", kind="stable"))
    found = pd.merge_asof(with_token.sort_values("snapshot_utc"), ordered_trades, left_on="snapshot_utc",
                          right_on="trade_utc", by="token_id", direction="backward", allow_exact_matches=False)
    found = found.set_index("index").rename(columns={"price": "polymarket_price"})
    return markets.assign(trade_utc=found["trade_utc"], polymarket_price=found["polymarket_price"])


def apply_age_rule(markets: pd.DataFrame) -> pd.DataFrame:
    """`trade_age`, `polymarket_gap` and `reason`: the gap is empty when the game has no single event, there is no
    trade before the snapshot, or the trade is more than MAX_TRADE_AGE older than the snapshot."""
    age = markets["snapshot_utc"] - markets["trade_utc"]
    reason = np.select([markets["match"] != "matched", markets["trade_utc"].isna(), age > MAX_TRADE_AGE],
                       [markets["match"], "no trade before the snapshot", "last trade over 6 h old"], "value")
    gap = (markets["polymarket_price"] - markets["market_prob"]).where(reason == "value")
    return markets.assign(trade_age=age, polymarket_gap=gap, reason=reason)


def signal_frame(markets: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: one row per market of a matched game, its gap empty when the age rule says so."""
    matched = markets[markets["match"] == "matched"]
    if not matched["ticker"].is_unique:
        raise ValueError(f"{matched['ticker'].duplicated().sum()} repeated tickers")
    log.info("signal rows: %d markets of matched games (%d with a value); %d markets of unmatched games get no row",
             len(matched), matched["polymarket_gap"].notna().sum(), len(markets) - len(matched))
    return matched[["ticker", "polymarket_gap"]].astype({"polymarket_gap": float}).reset_index(drop=True)


def load_warehouse_markets(target: str) -> pd.DataFrame:
    from warehouse.engine import Warehouse

    wh = Warehouse(target, read_only=True)
    try:
        markets = wh.query(QUERY_PATH.read_text(encoding="utf-8"))
    finally:
        wh.close()
    for column in ("snapshot_utc", "kickoff_utc"):  # stored without a zone, in UTC
        markets[column] = pd.to_datetime(markets[column], utc=True)
    log.info("polymarket_markets: %d rows x %d columns", *markets.shape)
    return markets


def with_kalshi_price(markets: pd.DataFrame, gold: pd.DataFrame) -> pd.DataFrame:
    """Add Kalshi's `market_prob` and the `outcome` from the combiner's markets; markets it does not score are
    logged and left out."""
    priced = markets.merge(gold[["ticker", "market_prob", "outcome"]], on="ticker", how="inner")
    log.info("left out %d of %d game-winner markets the combiner does not score (no Kalshi price in Gold); %d "
             "remain; %d combiner game-winner markets are not in the warehouse query", len(markets) - len(priced),
             len(markets), len(priced), (~gold["ticker"].isin(markets["ticker"])).sum())
    return priced


def scored_counts(all_markets: pd.DataFrame) -> dict:
    """Game-winner markets and games the combiner scores, after its burn-in weeks."""
    week_index = all_markets.groupby(["season", "week"]).ngroup()
    scored = all_markets[week_index >= combiner.BURN_IN_WEEKS]
    winners = scored[scored["family"] == "game_winner"]
    return {"game_winner_markets": int(len(winners)), "game_winner_games": int(winners["game_id"].nunique()),
            "games_all_families": int(scored["game_id"].nunique()),
            "game_winner_markets_before_burn_in": int((all_markets["family"] == "game_winner").sum())}


def download_summary(events: pd.DataFrame, trades: pd.DataFrame, run: dict) -> dict:
    """What polymarket_history downloaded: events, markets, trades per season and before kickoff, the run."""
    kickoff = events.set_index("condition_id")["game_start_utc"].fillna(events.set_index("condition_id")["end_utc"])
    trade_kickoff = trades["condition_id"].map(kickoff)
    by_season = (trades.assign(season=season_of(trade_kickoff), before=trades["trade_utc"] < trade_kickoff)
                 .groupby("season").agg(trades=("price", "size"), before_kickoff=("before", "sum")).reset_index())
    events_by_season = season_of(events["end_utc"]).value_counts().sort_index()
    by_season["game_events"] = by_season["season"].map(events_by_season)
    return {"game_events": int(len(events)), "tokens": int(2 * len(events)), "trades": int(len(trades)),
            "trades_before_kickoff": int((trades["trade_utc"] < trade_kickoff).sum()),
            "first_trade_utc": str(trades["trade_utc"].min()), "last_trade_utc": str(trades["trade_utc"].max()),
            "events_end_from": str(events["end_utc"].min()), "events_end_to": str(events["end_utc"].max()),
            "by_season": by_season.to_dict("records"), "run": run}


def coverage(markets: pd.DataFrame) -> pd.DataFrame:
    """Games and markets by season, with a value and empty by reason."""
    table = markets.groupby("season").agg(games=("game_key", "nunique"), markets=("ticker", "size")).reset_index()
    reasons = pd.crosstab(markets["season"], markets["reason"]).reset_index()
    table = table.merge(reasons, on="season", how="left")
    for column in ["value", "no event", "more than one event", "no trade before the snapshot",
                   "last trade over 6 h old"]:
        if column not in table:
            table[column] = 0
    return table


def results(markets: pd.DataFrame) -> dict:
    """Trade age, gap distribution, the two prices' correlation and their Brier scores on markets with a value."""
    valued = markets[markets["reason"] == "value"]
    age_minutes = valued["trade_age"].dt.total_seconds() / 60
    gap = valued["polymarket_gap"]
    with_outcome = valued.dropna(subset=["outcome"])
    return {"markets_with_value": int(len(valued)),
            "trade_age_minutes": {name: float(age_minutes.quantile(q)) for name, q in
                                  (("p25", 0.25), ("median", 0.5), ("p75", 0.75), ("max", 1.0))},
            "gap": {"mean": float(gap.mean()), "p25": float(gap.quantile(0.25)), "median": float(gap.median()),
                    "p75": float(gap.quantile(0.75)), "share_abs_over_2_points": float((gap.abs() > 0.02).mean()),
                    "share_abs_over_5_points": float((gap.abs() > 0.05).mean())},
            "price_correlation": float(valued["polymarket_price"].corr(valued["market_prob"])),
            "brier": {"markets": int(len(with_outcome)),
                      "polymarket": float(metrics.brier(with_outcome["polymarket_price"], with_outcome["outcome"]).mean()),
                      "kalshi": float(metrics.brier(with_outcome["market_prob"], with_outcome["outcome"]).mean())}}


def unmatched_events(events: pd.DataFrame, games: pd.DataFrame) -> dict:
    """Events matched to no game: how many, how many are August (preseason) games, and the other slugs."""
    unused = events[~events["event_id"].isin(games["event_id"].dropna())]
    preseason = unused["event_time"].dt.month == 8
    for row in unused.itertuples():
        log.info("event %s %s (%s) matches no game", row.event_id, row.slug, row.event_time)
    return {"events_without_game": int(len(unused)), "preseason": int(preseason.sum()),
            "other_slugs": unused.loc[~preseason, "slug"].tolist()}


def games_without_event(games: pd.DataFrame) -> list[str]:
    """'AWAY at HOME, kickoff (reason)' for each game that has no single event."""
    missing = games[games["match"] != "matched"].sort_values("kickoff_utc")
    return [f"{row.away_team} at {row.home_team}, {row.kickoff_utc:%Y-%m-%d %H:%M} UTC ({row.match})"
            for row in missing.itertuples()]


def write_report(download: dict, scored: dict, cover: pd.DataFrame, missing_games: list[str], unused: dict,
                 outcome: dict) -> str:
    run = download["run"]
    lines = ["# Test 8: the Polymarket gap", "",
             "Does Polymarket's price for an NFL game add anything to Kalshi's? Made by `python -m "
             "evaluation.polymarket_history` (download) and `python -m evaluation.polymarket_gap` (this report and "
             "`data/signals/polymarket.parquet`). Whether the gap adds anything is tested by "
             "`evaluation/combiner.py`, not here.", "",
             "## Rules (fixed before any result was seen)", "",
             "- Feature `polymarket_gap`: Polymarket's price for the market's side team minus Kalshi's price "
             "(`market_prob` in Gold) at the snapshot.",
             "- Polymarket's price is the price of the last trade of the side team's token strictly before "
             "`snapshot_utc`. No trade before the snapshot, or a last trade more than 6 hours older than it, "
             "leaves the value empty.",
             "- A game matches a Polymarket event when the event's two outcomes are its two teams (by nickname) and "
             "the event's game start (its end time when it has none) is within 36 hours of our kickoff. A game "
             "with no such event, or more than one, gets no row.",
             "- Polymarket has no player-yardage markets, so only game-winner markets can have a value.", "",
             "## What was downloaded", "",
             f"- {download['game_events']:,} NFL game events ending {download['events_end_from'][:10]} to "
             f"{download['events_end_to'][:10]}, with {download['tokens']:,} outcome tokens.",
             f"- {download['trades']:,} taker trades on their moneyline markets, {download['trades_before_kickoff']:,} "
             f"of them before kickoff, from {download['first_trade_utc'][:16]} to {download['last_trade_utc'][:16]} "
             "UTC.",
             f"- The last run made {run['requests']:,} requests ({run['event_requests']:,} for events, "
             f"{run['trade_requests']:,} for trades) in {run['seconds'] / 60:.1f} minutes, with "
             f"{run['http_429']} answers of HTTP 429. It read {run['markets_read_this_run']:,} markets and reused "
             f"{run['markets_reused_from_an_earlier_run']:,} from an earlier run; "
             f"{len(run['markets_stopped_at_page_cap'])} tapes stopped at the page cap.", ""]
    lines += markdown_table(pd.DataFrame(download["by_season"]),
                            {"season": "Season", "game_events": "Game events", "trades": "Trades",
                             "before_kickoff": "Before kickoff"},
                            {"season": "{:.0f}", "game_events": "{:,.0f}", "trades": "{:,}", "before_kickoff": "{:,}"})
    lines += ["", "## Markets", "",
              f"The combiner scores {scored['game_winner_markets']:,} game-winner markets in "
              f"{scored['game_winner_games']:,} games after its burn-in weeks "
              f"({scored['game_winner_markets_before_burn_in']:,} game-winner markets before it; "
              f"{scored['games_all_families']:,} games over all families). The table below covers every "
              "game-winner market in the warehouse that has a Kalshi price in Gold, burn-in weeks included.", "",
              "## Matching coverage", ""]
    lines += markdown_table(cover, {"season": "Season", "games": "Games", "markets": "Markets", "value": "With a value",
                                    "no event": "No event", "more than one event": "More than one event",
                                    "no trade before the snapshot": "No trade before snapshot",
                                    "last trade over 6 h old": "Last trade over 6 h old"},
                            {})
    lines += ["", "Games with no single event: " + ("; ".join(missing_games) or "none") + "."]
    lines += ["", f"Polymarket events matched to no game: {unused['events_without_game']:,}: "
              f"{unused['preseason']:,} August (preseason) games and " + ", ".join(f"`{slug}`" for slug in
                                                                                unused["other_slugs"]) + ".",
              "", "## How old the used trade is", "",
              f"Over the {outcome['markets_with_value']:,} markets with a value, minutes between the trade and the "
              f"snapshot: 25th percentile {outcome['trade_age_minutes']['p25']:.1f}, median "
              f"{outcome['trade_age_minutes']['median']:.1f}, 75th percentile "
              f"{outcome['trade_age_minutes']['p75']:.1f}, longest {outcome['trade_age_minutes']['max']:.1f}.", "",
              "## The gap", "",
              f"Polymarket minus Kalshi, in probability points (0.01 = 1 point): mean {outcome['gap']['mean']:+.4f}, "
              f"25th percentile {outcome['gap']['p25']:+.4f}, median {outcome['gap']['median']:+.4f}, 75th "
              f"percentile {outcome['gap']['p75']:+.4f}. Share above 2 points in absolute value "
              f"{outcome['gap']['share_abs_over_2_points']:.1%}, above 5 points "
              f"{outcome['gap']['share_abs_over_5_points']:.1%}. Correlation of the two prices "
              f"{outcome['price_correlation']:.4f}.", "",
              "## Brier scores (a reported result; no rule was changed after it)", "",
              "Brier is the mean squared error of a probability; lower is better. On the "
              f"{outcome['brier']['markets']:,} markets with a value and an outcome: Polymarket "
              f"{outcome['brier']['polymarket']:.4f}, Kalshi {outcome['brier']['kalshi']:.4f}.", ""]
    text = "\n".join(lines)
    (REPORTS / "polymarket_gap.md").write_text(text, encoding="utf-8")
    (REPORTS / "polymarket_gap.json").write_text(json.dumps(
        {"download": download, "scored": scored, "coverage": cover.to_dict("records"), "games_without_event": missing_games, "unmatched_events": unused,
         "results": outcome}, indent=2, default=str), encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    if not (HISTORY / "HISTORY_READY").exists():
        raise SystemExit("Run python -m evaluation.polymarket_history first: data/polymarket_history is not ready.")
    downloaded = pd.read_parquet(HISTORY / "events.parquet")
    events = event_teams(downloaded)
    trades = pd.read_parquet(HISTORY / "trades.parquet")
    run = json.loads((HISTORY / "run.json").read_text(encoding="utf-8"))
    all_markets = combiner.load_markets()
    gold = all_markets[all_markets["family"] == "game_winner"]
    markets = with_kalshi_price(load_warehouse_markets(target), gold)
    games = match_games(markets.drop_duplicates("game_key")[["game_key", "season", "week", "home_team", "away_team",
                                                             "kickoff_utc"]], events)
    log.info("games: %s", games["match"].value_counts().to_dict())
    markets = markets.merge(games[["game_key", "match", "event_id"]], on="game_key", how="left")
    markets["token_id"] = side_tokens(markets, events)
    markets = apply_age_rule(last_trade_before(markets, trades))
    log.info("markets by reason: %s", markets["reason"].value_counts().to_dict())
    signals = signal_frame(markets)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "polymarket.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "polymarket.parquet", *signals.shape)
    unused = unmatched_events(events, games)
    return write_report(download_summary(downloaded, trades, run), scored_counts(all_markets), coverage(markets),
                        games_without_event(games), unused,
                        results(markets))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
