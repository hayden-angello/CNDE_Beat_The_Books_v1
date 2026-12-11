"""Profile every source: shape, distributions, missing values, outliers, and what each finding changed.

Run: python -m eda.profile [--target snowflake]      (after warehouse.build)
Writes reports/eda.md, reports/eda.json and reports/figures/eda_*.png.

The numbers come from SQL on the warehouse, so the same profile runs on Snowflake. Every figure
has its table beside it in the report: nothing is readable only from a picture.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
from decimal import Decimal

import matplotlib.dates as mdates
import numpy as np
import pandas as pd

from eda import style
from ingest import LANDING, REPO_ROOT
from warehouse import REPORTS, queries
from warehouse.engine import TARGETS, Warehouse

log = logging.getLogger("eda")

FIGURES = REPORTS / "figures"
CAPTURE_STATS = REPO_ROOT / "capture" / "stats.csv"
STREAM_PROFILE = "stream_profile.json"  # python -m stream.profile gs://BUCKET/landing --json reports/...
STREAM_NAMES = {"bluesky": "Full Bluesky stream", "bluesky_nfl": "Bluesky posts naming a team, and every deletion",
                "kalshi_quotes": "Kalshi quotes, every 15 s", "kalshi_trades": "Kalshi trades, every market"}
# The markets with price history. dim_market also holds markets only the live capture has seen (32 series),
# which have no hourly prices, so counting them would mix families in every market total here.
PRICED_MARKETS = "(SELECT * FROM mart.dim_market WHERE source <> 'live_capture')"
FAMILY = {"rec_yds": "Receiving yards", "rush_yds": "Rushing yards", "game_winner": "Game winner"}
# raw table -> (what it is, where it comes from, the expression that dates a row)
SOURCES = {
    "kalshi_candles": ("Kalshi hourly prices", "Kalshi REST API, one JSON file per market", "period_end_utc"),
    "kalshi_markets": ("Kalshi markets", "Kalshi REST API", "open_time"),
    "nfl_rosters_weekly": ("Weekly rosters", "nflverse release files", "season"),
    "nfl_player_stats": ("Player box scores", "nflverse release files", "season"),
    "nfl_injuries": ("Injury reports", "nflverse release files", "season"),
    "nfl_games": ("Schedule, scores, closing lines", "nflverse games.csv", "kickoff_utc"),
    "odds_quotes": ("Sportsbook player props", "The Odds API, one JSON file per game per pull", "fetched_at"),
    "bluesky_team_mentions": ("Bluesky posts naming a team", "Bluesky Jetstream WebSocket", "window_start"),
}
VOLUME_BANDS = [("Top 1% of markets", 0.00, 0.01), ("Next 9%", 0.01, 0.10), ("Next 40%", 0.10, 0.50),
                ("Bottom 50%", 0.50, 1.00)]


def raw_tables(wh: Warehouse) -> list[str]:
    found = wh.query("SELECT table_name FROM information_schema.tables WHERE LOWER(table_schema) = 'raw'")
    return sorted(found["table_name"].str.lower())


# ---------- shape ----------
def shape(wh: Warehouse) -> list[dict]:
    rows = []
    have = raw_tables(wh)
    for table, (what, origin, dated_by) in SOURCES.items():
        if table not in have:
            rows.append({"table": table, "what": what, "origin": origin, "rows": None})
            continue
        span = wh.query(f"SELECT COUNT(*) AS n, MIN({dated_by}) AS first, MAX({dated_by}) AS last FROM raw.{table}")
        columns = int(wh.scalar("SELECT COUNT(*) FROM information_schema.columns WHERE LOWER(table_schema) = 'raw' "
                                f"AND LOWER(table_name) = '{table}'"))
        first, last = span["first"][0], span["last"][0]
        fmt = lambda v: str(pd.Timestamp(v).date()) if dated_by != "season" else str(int(v))
        rows.append({"table": table, "what": what, "origin": origin, "rows": int(span["n"][0]), "columns": columns,
                     "first": fmt(first), "last": fmt(last)})
    return rows


def landing_inventory() -> list[dict]:
    """Files and megabytes per landed source folder, when the landing zone is on this machine."""
    rows = []
    for source in sorted(p for p in LANDING.iterdir() if p.is_dir()) if LANDING.exists() else []:
        files = [f for f in source.rglob("*") if f.is_file()]
        rows.append({"source": source.name, "files": len(files),
                     "megabytes": round(sum(f.stat().st_size for f in files) / 1e6, 1)})
    return rows


def stream_rate() -> dict | None:
    """Messages and bytes per minute from a live capture, the evidence for the streaming sources."""
    if not CAPTURE_STATS.exists():
        return None
    stats = pd.read_csv(CAPTURE_STATS)
    stats.columns = [c.strip().lower() for c in stats.columns]
    out = {"minutes": int(stats.iloc[:, 0].nunique()), "by_source": []}
    for source, part in stats.groupby("source"):
        out["by_source"].append({"source": source, "messages": int(part["messages"].sum()),
                                 "megabytes": round(float(part["bytes"].sum()) / 1e6, 1),
                                 "peak_per_second": round(float(part["messages"].max()) / 60, 1),
                                 "mean_per_second": round(float(part["messages"].mean()) / 60, 1)})
    return out


def cloud_streams() -> dict | None:
    """The always-on capture's measured volume and rate, from the part manifests in Cloud Storage."""
    path = REPORTS / STREAM_PROFILE
    if not path.exists():
        return None
    profile = json.loads(path.read_text(encoding="utf-8"))
    rows = [{"stream": STREAM_NAMES.get(name, name), "events": p["events"], "raw_gb": p["raw_gb"],
             "gz_gb": p["gz_gb"], "hours": p["minutes_covered"] / 60, "mean": p["mean_events_per_second"],
             "peak": p["peak_events_per_second"], "per_day": p["raw_gb_per_day_at_mean"],
             "first": p["first"], "last": p["last"]} for name, p in profile.items()]
    names = [n for n in STREAM_NAMES if n in profile]
    fig, axes = style.new_figure(10, 3.6, ncols=len(names))
    axes = [axes] if len(names) == 1 else list(axes)
    for ax, name, color in zip(axes, names, style.SERIES):
        hours = profile[name]["hourly"]
        x = pd.to_datetime([h["hour_utc"] for h in hours])
        ax.plot(x, [h["events_per_second"] for h in hours], color=color, linewidth=2)
        ax.set_ylim(bottom=0)
        ax.set_title(STREAM_NAMES[name], loc="left", fontsize=9.5, color=style.INK_SECONDARY, pad=8)
        ax.xaxis.set_major_locator(mdates.HourLocator(interval=max(1, len(hours) // 4)))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b\n%H:00"))
    fig.text(0.06, 0.95, "The capture never stops: events per second, hour by hour", fontsize=11.5,
             fontweight="bold", color=style.INK, va="top")
    fig.text(0.06, 0.88, "Mean events per second in each UTC hour, from the part manifests. "
             "Each panel has its own scale.", fontsize=9, color=style.INK_SECONDARY, va="top")
    fig.subplots_adjust(top=0.72, bottom=0.17, left=0.06, right=0.98, wspace=0.28)
    style.save(fig, FIGURES / "eda_stream_rate.png", layout=False)
    return {"rows": rows}


# ---------- missing values ----------
def missing(wh: Warehouse) -> pd.DataFrame:
    """Share of rows with no value, for every column of every source table that has any."""
    rows = []
    for table in [t for t in raw_tables(wh) if t in SOURCES]:
        columns = wh.query("SELECT column_name FROM information_schema.columns WHERE LOWER(table_schema) = 'raw' "
                           f"AND LOWER(table_name) = '{table}'")["column_name"].str.lower().tolist()
        counts = wh.query(f"SELECT COUNT(*) AS n, {', '.join(f'COUNT({c}) AS {c}' for c in columns)} FROM raw.{table}")
        total = int(counts["n"][0])
        rows += [{"table": table, "column": c, "rows": total, "missing_share": 1 - int(counts[c][0]) / total}
                 for c in columns if total and int(counts[c][0]) < total]
    return pd.DataFrame(rows).sort_values("missing_share", ascending=False).reset_index(drop=True)


def missing_figure(frame: pd.DataFrame) -> None:
    top = frame.head(12)
    fig, ax = style.new_figure(8, 4.6)
    style.ranked_bars(ax, [f"{r.table}.{r.column}" for r in top.itertuples()], top["missing_share"].tolist(),
                      "Most hourly Kalshi candles have no trade in them",
                      "Share of rows with no value, for the twelve emptiest columns across all sources")
    style.save(fig, FIGURES / "eda_missing_values.png", layout=False)


# ---------- distributions ----------
def yards(wh: Warehouse) -> list[dict]:
    games = wh.query("SELECT p.position, f.receiving_yards, f.rushing_yards FROM mart.fact_player_game f "
                     "JOIN mart.dim_player p ON p.player_key = f.player_key WHERE p.position IN ('WR', 'TE', 'RB')")
    panels = [("WR", "receiving_yards", "Wide receivers, receiving yards per game"),
              ("RB", "rushing_yards", "Running backs, rushing yards per game")]
    fig, axes = style.new_figure(9, 4.0, ncols=2)
    rows = []
    for ax, (position, column, label) in zip(axes, panels):
        values = games.loc[games["position"] == position, column].astype(float)
        mean, median = float(values.mean()), float(values.median())
        rows.append({"position": position, "stat": column, "player_games": int(len(values)), "mean": round(mean, 1),
                     "median": median, "share_at_zero_or_less": round(float((values <= 0).mean()), 3),
                     "p99": float(values.quantile(0.99)), "max": float(values.max()), "min": float(values.min()),
                     "skewness": round(float(values.skew()), 2)})
        ax.hist(values.clip(upper=200), bins=np.arange(-10, 205, 5), color=style.BLUE, edgecolor=style.SURFACE,
                linewidth=1)
        top = ax.get_ylim()[1]
        for value, name, height in ((median, f"median {median:.0f}", 0.92), (mean, f"mean {mean:.0f}", 0.78)):
            ax.axvline(value, color=style.INK_SECONDARY, linewidth=1)
            ax.text(value + 4, top * height, name, color=style.INK_SECONDARY, fontsize=9)
        ax.set_xlabel("yards (games above 200 shown at 200)")
        style.title(ax, label)
    axes[0].set_ylabel("player-games")
    style.save(fig, FIGURES / "eda_yards_distribution.png")
    return rows


def spreads(wh: Warehouse) -> pd.DataFrame:
    table = wh.query("""
        SELECT m.family, FLOOR(p.minutes_to_kickoff / 720) * 12 AS hours_before,
               MEDIAN(p.spread) AS median_spread,
               AVG(IFF(p.yes_bid > 0 AND p.yes_ask < 1 AND p.spread <= 0.10, 1, 0)) AS liquid_share,
               COUNT(*) AS candles
        FROM mart.fact_market_price p
        JOIN mart.dim_market m ON m.market_key = p.market_key
        WHERE p.minutes_to_kickoff >= 0 AND p.minutes_to_kickoff < 7 * 24 * 60
        GROUP BY m.family, FLOOR(p.minutes_to_kickoff / 720) * 12
        ORDER BY m.family, hours_before DESC""")
    fig, ax = style.new_figure(8, 4.2)
    ends = []
    for color, family in zip(style.SERIES, ("rec_yds", "rush_yds", "game_winner")):
        part = table[table["family"] == family].sort_values("hours_before", ascending=False)
        cents = part["median_spread"] * 100
        # receiving and rushing sit on top of each other: draw the second one dashed so both stay visible
        ax.plot(part["hours_before"], cents, color=color, linewidth=2, label=FAMILY[family],
                linestyle=(0, (4, 2)) if family == "rush_yds" else "solid", solid_capstyle="round")
        ends.append((FAMILY[family], float(part["hours_before"].iloc[-1]), float(cents.iloc[-1])))
    ax.set_xlim(160, -64)
    ax.set_ylim(0, 14)
    ax.set_xticks([156, 120, 96, 72, 48, 24, 0])
    ax.set_xlabel("hours before kickoff")
    ax.set_ylabel("median bid-ask spread, cents")
    style.end_labels(ax, ends, dx=-3)
    ax.legend(loc="upper right", frameon=False, fontsize=9, labelcolor=style.INK_SECONDARY)
    style.title(ax, "Player markets cost six times more to trade a week out than at kickoff",
                "Median spread of hourly Kalshi quotes in the week before kickoff")
    style.save(fig, FIGURES / "eda_spread_by_hours.png")
    return table


def volume(wh: Warehouse) -> dict:
    per_market = wh.query("SELECT market_key, SUM(volume) AS contracts, COUNT(*) AS candles, "
                          "COUNT(price_close) AS candles_with_trade FROM mart.fact_market_price GROUP BY market_key")
    ordered = per_market["contracts"].sort_values(ascending=False).to_numpy()
    total = float(ordered.sum())
    bands = [{"band": name, "markets": int(round(len(ordered) * (hi - lo))),
              "share_of_volume": float(ordered[int(len(ordered) * lo):int(len(ordered) * hi)].sum() / total)}
             for name, lo, hi in VOLUME_BANDS]
    fig, ax = style.new_figure(8, 2.9)
    style.ranked_bars(ax, [b["band"] for b in bands], [b["share_of_volume"] for b in bands],
                      f"One market in a hundred carries {bands[0]['share_of_volume']:.0%} of the trading",
                      "Share of all contracts traded, by how heavily each market traded")
    style.save(fig, FIGURES / "eda_volume_concentration.png", layout=False)
    return {"markets_with_prices": int(len(per_market)), "contracts_traded": total,
            "median_contracts_per_market": float(np.median(ordered)), "max_contracts_in_one_market": float(ordered[0]),
            "candles": int(per_market["candles"].sum()),
            "share_of_candles_with_a_trade": float(per_market["candles_with_trade"].sum() / per_market["candles"].sum()),
            "bands": bands}


def play_rate(wh: Warehouse) -> pd.DataFrame:
    table = queries.run(wh, "injury_play_rate").sort_values("play_rate", ascending=False)
    short = {"Did Not Participate In Practice": "did not practice", "Limited Participation in Practice": "limited",
             "Full Participation in Practice": "full practice", "Not listed": "practice not listed"}
    labels = [f"{r.report_status}, {short.get(r.practice_status, r.practice_status)}" for r in table.itertuples()]
    fig, ax = style.new_figure(8, 5.0)
    asked = table.loc[table["report_status"] == "Questionable", "play_rate"]
    style.ranked_bars(ax, labels, table["play_rate"].tolist(),
                      f"A questionable tag means anything from {asked.min():.0%} to {asked.max():.0%}",
                      "Share of skill-position players who played, by final injury status and Friday practice")
    style.save(fig, FIGURES / "eda_play_rate_by_designation.png", layout=False)
    return table


# ---------- markets, outliers ----------
def markets(wh: Warehouse) -> dict:
    settled = wh.query(f"SELECT family, COALESCE(result, 'not settled') AS result, COUNT(*) AS markets "
                       f"FROM {PRICED_MARKETS} GROUP BY family, COALESCE(result, 'not settled') ORDER BY family, markets DESC")
    by_season = wh.query(f"""
        SELECT g.season, m.family, COUNT(*) AS markets, COUNT(DISTINCT m.game_key) AS games,
               COUNT(*) / COUNT(DISTINCT m.game_key) AS markets_per_game,
               AVG(IFF(m.opened_before_kickoff, 0, 1)) AS share_opened_after_kickoff
        FROM {PRICED_MARKETS} m JOIN mart.dim_game g ON g.game_key = m.game_key
        GROUP BY g.season, m.family ORDER BY m.family, g.season""")
    funnel = wh.query(f"""
        SELECT (SELECT COUNT(*) FROM {PRICED_MARKETS}) AS listed,
               (SELECT COUNT(*) FROM {PRICED_MARKETS} WHERE game_key IS NOT NULL) AS matched_to_a_game,
               (SELECT COUNT(*) FROM {PRICED_MARKETS} WHERE family <> 'game_winner') AS player_markets,
               (SELECT COUNT(*) FROM {PRICED_MARKETS} WHERE family <> 'game_winner' AND gsis_id IS NOT NULL)
                   AS player_markets_matched_to_a_player,
               (SELECT COUNT(DISTINCT market_key) FROM mart.fact_market_price) AS with_any_price,
               (SELECT COUNT(*) FROM mart.fact_market_snapshot) AS settled_with_a_price_before_kickoff,
               (SELECT COUNT(*) FROM mart.fact_market_snapshot WHERE liquid) AS of_those_liquid""")
    return {"settled": settled.to_dict("records"), "by_season": by_season.to_dict("records"),
            "funnel": {k: int(v) for k, v in funnel.iloc[0].items()}}


def outliers(wh: Warehouse) -> dict:
    one = lambda sql: wh.scalar(sql)
    biggest = wh.query("""
        SELECT p.full_name, g.season, g.week, f.receiving_yards, f.rushing_yards
        FROM mart.fact_player_game f JOIN mart.dim_player p ON p.player_key = f.player_key
        JOIN mart.dim_game g ON g.game_key = f.game_key
        ORDER BY GREATEST(f.receiving_yards, f.rushing_yards) DESC LIMIT 5""")
    return {
        "largest_games": biggest.to_dict("records"),
        "player_games_with_negative_yards": int(one("SELECT COUNT(*) FROM mart.fact_player_game "
                                                    "WHERE receiving_yards < 0 OR rushing_yards < 0")),
        "share_of_pre_kickoff_quotes_one_sided": float(one(
            "SELECT AVG(IFF(yes_bid <= 0 OR yes_ask >= 1, 1, 0)) FROM mart.fact_market_price "
            "WHERE minutes_to_kickoff >= 0")),
        "share_of_pre_kickoff_quotes_wider_than_50_cents": float(one(
            "SELECT AVG(IFF(spread > 0.5, 1, 0)) FROM mart.fact_market_price WHERE minutes_to_kickoff >= 0")),
        "snapshots_older_than_an_hour": int(one("SELECT COUNT(*) FROM mart.fact_market_snapshot "
                                                "WHERE snapshot_age_min > 60")),
        "player_weeks_on_two_rosters": int(one(
            "SELECT COUNT(*) FROM (SELECT gsis_id FROM raw.nfl_rosters_weekly WHERE gsis_id <> '' "
            "GROUP BY gsis_id, season, week HAVING COUNT(*) > 1) d")),
        "roster_rows_with_no_player_id": int(one("SELECT COUNT(*) FROM raw.nfl_rosters_weekly WHERE gsis_id = ''")),
        "markets_settled_without_yes_or_no": int(one(f"SELECT COUNT(*) FROM {PRICED_MARKETS} WHERE result = 'scalar'")),
        "markets_with_no_game": int(one(f"SELECT COUNT(*) FROM {PRICED_MARKETS} WHERE game_key IS NULL")),
    }


# ---------- report ----------
def markdown_table(rows: list[dict], columns: dict[str, str], formats: dict[str, str] | None = None) -> list[str]:
    formats = formats or {}

    def cell(row: dict, key: str) -> str:
        value = row.get(key)
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return ""
        return formats[key].format(value) if key in formats else (f"{value:,}" if isinstance(value, int) else str(value))

    lines = ["| " + " | ".join(columns.values()) + " |", "|" + "---|" * len(columns)]
    return lines + ["| " + " | ".join(cell(row, key) for key in columns) + " |" for row in rows]


def write_markdown(out: dict) -> None:
    v, o, m = out["volume"], out["outliers"], out["markets"]
    ladders_2026 = [r for r in m["by_season"] if r["season"] == 2026 and r["family"] != "game_winner"]
    after_kickoff = sum(r["markets"] * r["share_opened_after_kickoff"] for r in ladders_2026) / max(
        1, sum(r["markets"] for r in ladders_2026))
    wr = next(r for r in out["yards"] if r["position"] == "WR")
    no_trade = next(r for r in out["missing"] if r["column"] == "price_close")
    questionable = [r for r in out["play_rate"] if r["report_status"] == "Questionable"]
    lines = ["# Exploratory data analysis", "",
             "What each source looks like, where it is thin or odd, and what that changed in the design. "
             "Every number here is computed by `python -m eda.profile` from the warehouse.", "",
             "## What the data told us to do", "",
             "| Finding | What it changed |", "|---|---|",
             f"| {no_trade['missing_share']:.0%} of hourly candles contain no trade. | The market's probability is "
             "the midpoint of the bid and ask, not the last trade, and a price only counts when both sides are quoted "
             "within 10 cents. |",
             f"| {after_kickoff:.0%} of 2026 yardage markets opened after kickoff; none did in 2025. | Kalshi adds "
             "rungs as a game unfolds, so any input built from the rungs listed for a player uses only those opened "
             "before kickoff. Without that filter a test model appeared to beat the market. |",
             f"| Receiver yards are skewed (mean {wr['mean']:.0f}, median {wr['median']:.0f}, "
             f"{wr['share_at_zero_or_less']:.0%} of games at zero). | The model predicts the probability of clearing "
             "each threshold directly instead of one average with a bell curve around it. |",
             f"| {o['markets_settled_without_yes_or_no']:,} markets settled with no yes or no, mostly for players "
             "who did not play. | A price is about a player's yards if he plays, so the model prices that and "
             "shows the chance he sits beside it. |",
             f"| A questionable player plays {min(r['play_rate'] for r in questionable):.0%} to "
             f"{max(r['play_rate'] for r in questionable):.0%} of the time depending on Friday practice. | The chance "
             "a player is active comes from designation and practice status together, not the designation alone. |",
             f"| {o['player_weeks_on_two_rosters']:,} player-weeks list the player on two teams. | The player "
             "dimension keeps history (type 2) and resolves a doubled week by a fixed rule, not file order. |",
             "| The median spread on a player market falls from about 12 cents a week out to 2 cents at kickoff. | "
             "The comparison uses the last price before kickoff, where the market is sharpest and cheapest to "
             "trade. |",
             "", "## Shape", "",
             "One row per source table as loaded into the warehouse's RAW schema.", ""]
    lines += markdown_table(out["shape"], {"what": "Source", "origin": "How it is obtained", "rows": "Rows",
                                           "columns": "Columns", "first": "From", "last": "To"})
    if out["landing"]:
        lines += ["", "Raw files as landed, before parsing:", ""]
        lines += markdown_table(out["landing"], {"source": "Landing folder", "files": "Files", "megabytes": "MB"},
                                {"megabytes": "{:,.1f}"})
    lines += ["", "### The streaming sources", ""]
    if out["stream"]:
        lines += [f"From {out['stream']['minutes']:,} minutes of live capture:", ""]
        lines += markdown_table(out["stream"]["by_source"],
                                {"source": "Stream", "messages": "Messages", "megabytes": "MB",
                                 "mean_per_second": "Mean per second", "peak_per_second": "Peak per second"})
    elif not out.get("cloud_streams"):
        lines += ["No live capture has been run yet, so the message rate of the Bluesky and Kalshi streams is not "
                  "measured here. `python capture.py` during a game produces it."]
    if out.get("cloud_streams"):
        lines += ["", "The always-on capture on Cloud Run (`stream/`), measured from what landed in Cloud Storage "
                  "(`python -m stream.profile gs://BUCKET/landing`). This is the project's big-data source: the "
                  "full stream is far larger than one laptop can hold by the deadline.", "",
                  "![Stream rate](figures/eda_stream_rate.png)", ""]
        lines += markdown_table(out["cloud_streams"]["rows"],
                                {"stream": "Stream", "events": "Events", "raw_gb": "Raw GB", "gz_gb": "Compressed GB",
                                 "hours": "Hours", "mean": "Mean per second", "peak": "Peak per second",
                                 "per_day": "Raw GB per day", "first": "From", "last": "To"},
                                {"raw_gb": "{:,.2f}", "gz_gb": "{:,.2f}", "hours": "{:,.1f}", "mean": "{:,.1f}",
                                 "peak": "{:,.1f}", "per_day": "{:,.1f}"})
    lines += ["", "## Distributions", "", "### Yards per game", "",
              "![Yards per game](figures/eda_yards_distribution.png)", ""]
    lines += markdown_table(out["yards"], {"position": "Position", "stat": "Stat", "player_games": "Player-games",
                                           "mean": "Mean", "median": "Median",
                                           "share_at_zero_or_less": "At zero or less", "p99": "99th pct.",
                                           "max": "Max", "skewness": "Skewness"},
                            {"share_at_zero_or_less": "{:.1%}", "median": "{:.0f}", "p99": "{:.0f}", "max": "{:.0f}"})
    lines += ["", "### Kalshi spreads in the week before kickoff", "",
              "![Spread by hours before kickoff](figures/eda_spread_by_hours.png)", "",
              "Median spread in cents, and the share of hourly quotes that pass the liquidity rule.", ""]
    wide = pd.DataFrame(out["spreads"]).pivot(index="hours_before", columns="family")
    rows = [{"hours": int(h), **{f"{f}_spread": float(wide["median_spread"][f][h]) * 100 for f in FAMILY},
             **{f"{f}_liquid": float(wide["liquid_share"][f][h]) for f in FAMILY}}
            for h in sorted(wide.index, reverse=True)]
    lines += markdown_table(rows, {"hours": "Hours before", "rec_yds_spread": "Receiving", "rush_yds_spread": "Rushing",
                                   "game_winner_spread": "Game winner", "rec_yds_liquid": "Receiving liquid",
                                   "rush_yds_liquid": "Rushing liquid", "game_winner_liquid": "Game winner liquid"},
                            {**{f"{f}_spread": "{:.0f}" for f in FAMILY}, **{f"{f}_liquid": "{:.0%}" for f in FAMILY}})
    lines += ["", "### Trading volume", "", "![Volume concentration](figures/eda_volume_concentration.png)", "",
              f"{v['markets_with_prices']:,} markets traded {v['contracts_traded']:,.0f} contracts. The median market "
              f"traded {v['median_contracts_per_market']:,.0f}; the busiest traded "
              f"{v['max_contracts_in_one_market']:,.0f}. Only {v['share_of_candles_with_a_trade']:.0%} of "
              f"{v['candles']:,} hourly candles contain a trade.", ""]
    lines += markdown_table(v["bands"], {"band": "Markets", "markets": "Count", "share_of_volume": "Share of volume"},
                            {"share_of_volume": "{:.1%}"})
    lines += ["", "### Who plays, by injury designation", "",
              "![Play rate by designation](figures/eda_play_rate_by_designation.png)", ""]
    lines += markdown_table(out["play_rate"], {"report_status": "Final status", "practice_status": "Friday practice",
                                               "player_weeks": "Player-weeks", "play_rate": "Played"},
                            {"play_rate": "{:.1%}"})
    lines += ["", "## Missing values", "", "![Missing values](figures/eda_missing_values.png)", "",
              "Every column with at least one empty row, emptiest first (top 25).", ""]
    lines += markdown_table(out["missing"][:25], {"table": "Table", "column": "Column", "rows": "Rows",
                                                  "missing_share": "Missing"}, {"missing_share": "{:.1%}"})
    f = m["funnel"]
    lines += ["", "### Coverage: from listed markets to scored markets", "",
              "| Step | Markets |", "|---|---|"]
    lines += [f"| {name} | {f[key]:,} |" for key, name in (
        ("listed", "Listed on Kalshi"), ("matched_to_a_game", "Matched to an NFL game"),
        ("player_markets", "Player yardage markets"),
        ("player_markets_matched_to_a_player", "of those, matched to an nflverse player"),
        ("with_any_price", "With at least one hourly price"),
        ("settled_with_a_price_before_kickoff", "Settled yes or no, with a price before kickoff"),
        ("of_those_liquid", "of those, liquid"))]
    lines += ["", "## Outliers and oddities", "",
              f"- **In-game rungs.** Kalshi listed {ladders_2026[0]['markets_per_game']:.0f} receiving and "
              f"{ladders_2026[1]['markets_per_game']:.0f} rushing markets per game in 2026, and "
              f"{after_kickoff:.1%} of them opened after kickoff.",
              f"- **Settlements that are neither yes nor no.** {o['markets_settled_without_yes_or_no']:,} markets "
              "settled `scalar`; they are excluded from scoring because there is no outcome to score.",
              f"- **One-sided quotes.** {o['share_of_pre_kickoff_quotes_one_sided']:.1%} of pre-kickoff hourly quotes "
              f"have no bid or no ask, and {o['share_of_pre_kickoff_quotes_wider_than_50_cents']:.1%} are wider than "
              "50 cents. Their midpoint is not a market opinion, which is why the liquidity rule exists.",
              f"- **Stale snapshots.** {o['snapshots_older_than_an_hour']:,} markets' last price before kickoff is "
              "more than an hour old; the rule drops any older than two hours.",
              f"- **Negative yards.** {o['player_games_with_negative_yards']:,} player-games have negative rushing or "
              "receiving yards. They are real (losses behind the line) and are kept.",
              f"- **Doubled roster weeks.** {o['player_weeks_on_two_rosters']:,} player-weeks appear on two teams and "
              f"{o['roster_rows_with_no_player_id']:,} roster rows have no player id.",
              f"- **Markets with no game.** {o['markets_with_no_game']:,} Kalshi markets could not be tied to a game "
              "on the schedule and are kept in the dimension but never scored.",
              "", "The five largest single-game totals, as a sanity check on the tail:", ""]
    lines += markdown_table(o["largest_games"], {"full_name": "Player", "season": "Season", "week": "Week",
                                                 "receiving_yards": "Receiving", "rushing_yards": "Rushing"})
    lines += ["", "## Kalshi markets by season", ""]
    lines += markdown_table(m["by_season"], {"family": "Market", "season": "Season", "markets": "Markets",
                                             "games": "Games", "markets_per_game": "Per game",
                                             "share_opened_after_kickoff": "Opened after kickoff"},
                            {"markets_per_game": "{:.0f}", "share_opened_after_kickoff": "{:.1%}"})
    lines += ["", "How markets settled:", ""]
    lines += markdown_table(m["settled"], {"family": "Market", "result": "Result", "markets": "Markets"})
    (REPORTS / "eda.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def floats(frame: pd.DataFrame) -> pd.DataFrame:
    """Turn columns of decimal.Decimal into floats, so arithmetic and charts work the same on both targets."""
    for column in frame.columns:
        if frame[column].map(lambda value: isinstance(value, Decimal)).any():
            frame[column] = frame[column].astype(float)
    return frame


def main(target: str = "duckdb") -> dict:
    FIGURES.mkdir(parents=True, exist_ok=True)
    wh = Warehouse(target)
    run_query = wh.query
    wh.query = lambda sql: floats(run_query(sql))  # Snowflake returns NUMBER columns as Decimal
    try:
        gaps = missing(wh)
        missing_figure(gaps)
        out = {"shape": shape(wh), "landing": landing_inventory(), "stream": stream_rate(), "cloud_streams": cloud_streams(),
               "missing": gaps.to_dict("records"), "yards": yards(wh), "spreads": spreads(wh).to_dict("records"),
               "volume": volume(wh), "play_rate": play_rate(wh).to_dict("records"), "markets": markets(wh),
               "outliers": outliers(wh)}
    finally:
        wh.close()
    (REPORTS / "eda.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    write_markdown(out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    main(parser.parse_args().target)
    print((REPORTS / "eda.md").read_text(encoding="utf-8")[:3000])
