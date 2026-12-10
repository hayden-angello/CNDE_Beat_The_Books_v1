"""Order flow on Kalshi's trade history before the snapshot price, as a signal file for the combiner.

Run:
    python -m evaluation.order_flow --target snowflake

It runs the named query `kalshi_flow_before_kickoff` (one row per settled market with a trade before its
snapshot), writes data/signals/order_flow.parquet (`ticker` plus the `flow_` features) and describes coverage
and each feature's spread in reports/order_flow.md and reports/order_flow.json. Whether the features add
anything to the price is tested by evaluation/combiner.py, not here: this report never looks at outcomes.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import pandas as pd

from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS

log = logging.getLogger("evaluation.order_flow")

SIGNALS = REPO_ROOT / "data" / "signals"
QUERY = "kalshi_flow_before_kickoff"
FEATURES = {
    "flow_trades": "Trades before the snapshot.",
    "flow_log_contracts": "ln(1 + contracts traded before the snapshot).",
    "flow_net_taker": "Contracts takers bought on yes minus on no, over all contracts before the snapshot (-1 to 1).",
    "flow_net_taker_late": "The same over trades in the 3 hours before the snapshot.",
    "flow_net_large": "The same over large trades only: 500 contracts or more, about the 95th percentile of "
                      "pre-snapshot trade size in every family.",
    "flow_late_drift": "Last traded yes price minus the contract-weighted price of trades more than 3 hours before "
                       "the snapshot; empty unless there are trades both before and inside those 3 hours.",
    "flow_last_vs_mid": "Last traded yes price minus the snapshot's mid (market_prob).",
}
MARKETS_SQL = ("SELECT family, season, COUNT(*) AS markets, SUM(CASE WHEN liquid THEN 1 ELSE 0 END) AS liquid_markets "
               "FROM mart.fact_market_snapshot GROUP BY family, season")


def signal_frame(flow: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: one row per ticker, with only the numeric `flow_` features beside it."""
    if not flow["ticker"].is_unique:
        raise ValueError(f"{QUERY} returned {flow['ticker'].duplicated().sum()} repeated tickers")
    return flow[["ticker", *FEATURES]].astype({name: float for name in FEATURES})


def coverage(flow: pd.DataFrame, markets: pd.DataFrame) -> pd.DataFrame:
    """Settled markets with and without a trade before the snapshot, by family and season, all and liquid."""
    traded = (flow.assign(liquid=flow["liquid"].astype(bool))
              .groupby(["family", "season"])
              .agg(with_trades=("ticker", "size"), liquid_with_trades=("liquid", "sum")).reset_index())
    table = markets.merge(traded, on=["family", "season"], how="left").fillna({"with_trades": 0,
                                                                               "liquid_with_trades": 0})
    table = table.astype({"markets": int, "liquid_markets": int, "with_trades": int, "liquid_with_trades": int})
    table["without_trades"] = table["markets"] - table["with_trades"]
    table["share_with_trades"] = table["with_trades"] / table["markets"]
    table["liquid_share_with_trades"] = table["liquid_with_trades"] / table["liquid_markets"].where(
        table["liquid_markets"] > 0)
    return table.sort_values(["family", "season"]).reset_index(drop=True)


def distribution(flow: pd.DataFrame) -> pd.DataFrame:
    """Each feature's count of non-empty values, mean and 10th, 50th and 90th percentiles, by family."""
    long = flow.melt(id_vars="family", value_vars=list(FEATURES), var_name="feature")
    long["value"] = long["value"].astype(float)
    summary = long.groupby(["family", "feature"], sort=False)["value"].describe(percentiles=[0.1, 0.5, 0.9])
    summary = summary.rename(columns={"count": "with_value", "10%": "p10", "50%": "median", "90%": "p90"})
    # groups come out feature by feature in FEATURES order; a stable sort on family keeps that order inside each
    return summary[["with_value", "mean", "p10", "median", "p90"]].reset_index().sort_values(
        "family", kind="stable").reset_index(drop=True)


def write_report(cover: pd.DataFrame, spread: pd.DataFrame) -> str:
    lines = ["# Order flow before the snapshot price", "",
             "Every trade in Kalshi's NFL trade history (`RAW.KALSHI_TRADES_HISTORY`, markets closed since August "
             "2025) strictly before each settled market's snapshot in `mart.fact_market_snapshot`. Made by "
             f"`python -m evaluation.order_flow` from `sql/analysis/{QUERY}.sql`; the features are written to "
             "`data/signals/order_flow.parquet` for `evaluation/combiner.py`. No outcome is used here.", "",
             "## Features", ""]
    lines += [f"- `{name}`: {definition}" for name, definition in FEATURES.items()]
    lines += ["", "A feature is empty when its window has no trades; a market with no trade before its snapshot "
              "has no row.", "", "## Coverage", ""]
    lines += markdown_table(cover, {"family": "Family", "season": "Season", "markets": "Markets",
                                    "with_trades": "With trades", "without_trades": "Without",
                                    "share_with_trades": "Share with trades", "liquid_markets": "Liquid markets",
                                    "liquid_with_trades": "Liquid with trades",
                                    "liquid_share_with_trades": "Liquid share"},
                            {"markets": "{:,}", "with_trades": "{:,}", "without_trades": "{:,}",
                             "share_with_trades": "{:.1%}", "liquid_markets": "{:,}", "liquid_with_trades": "{:,}",
                             "liquid_share_with_trades": "{:.1%}"})
    lines += ["", "## Feature distributions by family", ""]
    lines += markdown_table(spread, {"family": "Family", "feature": "Feature", "with_value": "Markets with a value",
                                     "mean": "Mean", "p10": "10th pct", "median": "Median", "p90": "90th pct"},
                            {"with_value": "{:,.0f}", "mean": "{:.3f}", "p10": "{:.3f}", "median": "{:.3f}",
                             "p90": "{:.3f}"})
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "order_flow.md").write_text(text, encoding="utf-8")
    (REPORTS / "order_flow.json").write_text(json.dumps(
        {"features": FEATURES, "coverage": cover.to_dict("records"), "distribution": spread.to_dict("records")},
        indent=2, default=str), encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    from warehouse import queries
    from warehouse.engine import Warehouse

    wh = Warehouse(target)
    try:
        flow = queries.run(wh, QUERY)
        markets = wh.query(MARKETS_SQL)
    finally:
        wh.close()
    log.info("%s: %d rows x %d columns", QUERY, *flow.shape)
    signals = signal_frame(flow)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "order_flow.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "order_flow.parquet", *signals.shape)
    cover = coverage(flow, markets)
    log.info("%d of %d settled markets have no trade before the snapshot, so no row", cover["without_trades"].sum(),
             cover["markets"].sum())
    return write_report(cover, distribution(flow))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
