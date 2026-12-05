"""Kalshi's trade tape: when NFL trading happens, and whether order flow moves ahead of the price (#28).

Run (after Monday's games, so the tape covers whole slates):
    python -m evaluation.trade_flow --target snowflake

It runs two named queries, `kalshi_trades_by_kickoff` and `kalshi_flow_lead_lag`, and writes
reports/trade_flow.md, reports/trade_flow.json and reports/figures/trade_flow.png. The finding sentence
for the slides is written from the numbers, so rerunning it after more games updates it.

Reading the lead/lag result: in each 5-minute window of a market, takers buying yes push the price up and
takers buying no push it down. If the price keeps moving the way the flow pushed in the *next* window
(lag +1) more often than a coin flip, flow runs ahead of the price: traders know something before the
price shows it. If flow lines up with the move in the window *before* (lag -1), traders chase moves that
already happened. The same window (lag 0) is mostly mechanical: buying lifts the price as it trades.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import math

import pandas as pd

from warehouse import REPORTS

log = logging.getLogger("evaluation.trade_flow")

FIGURES = REPORTS / "figures"
PHASES = ("before kickoff", "during the game")


def clear_of_chance(share: float, pairs: int) -> bool:
    """A same-direction share more than two standard errors from 0.5 (a coin flip)."""
    if pairs <= 0 or pd.isna(share):
        return False
    return abs(share - 0.5) > 2 * 0.5 / math.sqrt(pairs)


def lag_shares(lead_lag: pd.DataFrame, phase: str) -> dict[int, tuple[float, int]]:
    if lead_lag.empty:
        return {}
    part = lead_lag[lead_lag["phase"] == phase]
    return {int(r.lag): (float(r.same_direction_share), int(r.moved_pairs)) for r in part.itertuples()
            if r.moved_pairs and not pd.isna(r.same_direction_share)}


def lead_lag_finding(lead_lag: pd.DataFrame, phase: str = "during the game") -> str:
    """One sentence on whether flow runs ahead of the price, follows it, or neither, in one phase."""
    shares = lag_shares(lead_lag, phase)
    if not {-1, 0, 1} <= set(shares):
        return f"Too few traded 5-minute windows {phase} to say whether order flow leads the price."
    (before, n_before), (same, _), (after, n_after) = shares[-1], shares[0], shares[1]
    where = "during games" if phase == "during the game" else "before kickoff"
    opening = (f"In NFL markets {where}, the price moved the way takers pushed it in {same:.0%} of 5-minute "
               f"windows as they traded")
    if clear_of_chance(after, n_after) and after > 0.5 and after - 0.5 > abs(before - 0.5):
        return (f"{opening}, and kept moving that way in the next 5 minutes {after:.0%} of the time "
                f"(a coin flip is 50%): order flow ran ahead of the price.")
    if clear_of_chance(before, n_before) and before > 0.5:
        return (f"{opening}; takers also bought in the direction of the previous window's move {before:.0%} "
                f"of the time, but the next window was a coin flip ({after:.0%}): flow followed the price "
                f"more than it led it.")
    return (f"{opening}, but the next window's move was a coin flip ({after:.0%}): the price takes in the "
            f"flow within the same 5 minutes, so the flow gives no head start.")


def kickoff_summary(kickoff: pd.DataFrame) -> dict:
    """Games covered, the share of contracts traded after kickoff, the busiest window, the last hour's share."""
    if kickoff.empty:
        return {"games": 0}
    total = float(kickoff["contracts_per_game"].sum())
    busiest = kickoff.loc[kickoff["contracts_per_game"].idxmax()]
    last_hour = kickoff[(kickoff["minutes_from_kickoff"] >= -60) & (kickoff["minutes_from_kickoff"] < 0)]
    return {"games": int(kickoff["games"].iloc[0]),
            "contracts_per_game": round(total, 1),
            "trades_per_game": round(float(kickoff["trades_per_game"].sum()), 1),
            "share_during_game": round(float(
                kickoff.loc[kickoff["minutes_from_kickoff"] >= 0, "contracts_per_game"].sum()) / total, 4),
            "share_last_hour_before": round(float(last_hour["contracts_per_game"].sum()) / total, 4),
            "busiest_window_minutes_from_kickoff": int(busiest["minutes_from_kickoff"]),
            "busiest_window_contracts_per_game": round(float(busiest["contracts_per_game"]), 1)}


def kickoff_finding(summary: dict) -> str:
    if not summary.get("games"):
        return ("No game is covered by the trade tape from 24 hours before kickoff to 4 hours after yet "
                "(the tape started on December 3).")
    when = summary["busiest_window_minutes_from_kickoff"]
    side = "after" if when > 0 else "before"
    span = f"{abs(when) / 60:g} hours" if abs(when) >= 120 else f"{abs(when)} minutes"
    label = "kickoff" if when == 0 else f"{span} {side} kickoff"
    return (f"Over {summary['games']} games, {summary['share_during_game']:.0%} of NFL contracts on Kalshi traded "
            f"after kickoff and {summary['share_last_hour_before']:.0%} in the hour before; the busiest "
            f"15 minutes began at {label}.")


def figure(lead_lag: pd.DataFrame, kickoff: pd.DataFrame, path) -> None:
    from eda import style  # matplotlib loads only when a chart is drawn

    fig, (left, right) = style.new_figure(11, 4.2, ncols=2)
    if not kickoff.empty:
        hours = kickoff["minutes_from_kickoff"] / 60
        left.plot(hours, kickoff["contracts_per_game"], color=style.BLUE, linewidth=2)
        left.fill_between(hours, kickoff["contracts_per_game"], color=style.BLUE, alpha=0.12, linewidth=0)
        left.axvline(0, color=style.NEUTRAL, linewidth=1)
        left.annotate("kickoff", (0, 1), xycoords=("data", "axes fraction"), xytext=(4, -12),
                      textcoords="offset points", color=style.INK_SECONDARY, fontsize=9)
        left.set_ylim(bottom=0)
    left.set_xlabel("Hours from kickoff")
    left.set_ylabel("Contracts per game, per 15 min")
    summary = kickoff_summary(kickoff)
    claim = ("Most NFL trading happens after kickoff" if summary.get("share_during_game", 0) > 0.5
             else "Most NFL trading happens before kickoff")
    style.title(left, claim if summary.get("games") else "When NFL trades happen",
                f"Kalshi NFL markets, average over {summary.get('games', 0)} games")

    width = 0.38
    for offset, phase, color in ((-width / 2, PHASES[0], style.BLUE), (width / 2, PHASES[1], style.ORANGE)):
        part = lead_lag[lead_lag["phase"] == phase].sort_values("lag")
        if not part.empty:
            right.bar(part["lag"] + offset, part["same_direction_share"], width=width, color=color, label=phase)
    right.axhline(0.5, color=style.INK_MUTED, linewidth=1, linestyle=(0, (4, 3)))
    right.annotate("coin flip", (1, 0.5), xycoords=("axes fraction", "data"), xytext=(-4, 4),
                   textcoords="offset points", ha="right", color=style.INK_SECONDARY, fontsize=9)
    right.set_ylim(0, 1)
    right.set_xticks(range(-3, 4))
    right.set_xticklabels(["-3", "-2", "-1", "same\nwindow", "+1", "+2", "+3"])
    right.yaxis.set_major_formatter(lambda value, _: f"{value:.0%}")
    right.set_xlabel("Price move, in 5-minute windows after (+) or before (-) the flow")
    right.set_ylabel("Price moved the way takers pushed")
    right.legend(frameon=False, fontsize=9, labelcolor=style.INK_SECONDARY, loc="upper right")
    style.title(right, "Does order flow move ahead of the price?",
                "Share of window pairs where the price moved with the net taker flow")
    fig.subplots_adjust(top=0.8, bottom=0.17, left=0.07, right=0.98, wspace=0.28)
    style.save(fig, path, layout=False)


def markdown_table(frame: pd.DataFrame, columns: dict[str, str], formats: dict[str, str]) -> list[str]:
    lines = ["| " + " | ".join(columns.values()) + " |", "|" + "---|" * len(columns)]
    for row in frame.to_dict("records"):
        cells = []
        for key in columns:
            value = row[key]
            cells.append("" if pd.isna(value) else formats.get(key, "{}").format(value))
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def write_report(lead_lag: pd.DataFrame, kickoff: pd.DataFrame, figure_drawn: bool) -> str:
    summary = kickoff_summary(kickoff)
    findings = {"kickoff": kickoff_finding(summary),
                "during_the_game": lead_lag_finding(lead_lag, "during the game"),
                "before_kickoff": lead_lag_finding(lead_lag, "before kickoff")}
    lines = ["# Kalshi's trade tape: when NFL trading happens, and whether flow leads the price", "",
             "Every trade on every Kalshi market since December 3, from the public trade tape "
             "(`RAW.STREAM_KALSHI_TRADES`), limited to NFL markets matched to a game in `mart.dim_market`. "
             "Made by `python -m evaluation.trade_flow` from `sql/analysis/kalshi_trades_by_kickoff.sql` and "
             "`sql/analysis/kalshi_flow_lead_lag.sql`.", "",
             "## For the findings slide", "",
             f"- {findings['kickoff']}",
             f"- {findings['during_the_game']}",
             f"- {findings['before_kickoff']}", ""]
    if figure_drawn:
        lines += ["![Trade flow](figures/trade_flow.png)", ""]
    lines += ["## When trades happen", ""]
    if summary.get("games"):
        lines += [f"Games covered end to end: {summary['games']}. Per game: {summary['trades_per_game']:,.0f} trades "
                  f"and {summary['contracts_per_game']:,.0f} contracts from 24 hours before kickoff to 4 hours after "
                  f"(a contract pays $1, so contracts are also dollars at stake).", "",
                  "| Measure | Value |", "|---|---|",
                  f"| Share of contracts traded after kickoff | {summary['share_during_game']:.1%} |",
                  f"| Share traded in the hour before kickoff | {summary['share_last_hour_before']:.1%} |",
                  f"| Busiest 15 minutes (minutes from kickoff) | {summary['busiest_window_minutes_from_kickoff']} |",
                  f"| Contracts per game in those 15 minutes | {summary['busiest_window_contracts_per_game']:,.0f} |", ""]
    else:
        lines += [findings["kickoff"], ""]
    lines += ["## Does order flow move ahead of the price?", "",
              "Each market is cut into 5-minute windows. Net flow is the contracts takers bought on yes minus those "
              "bought on no; the price move is the change in the last traded price since the window before. "
              "Lag +1 compares a window's flow with the next window's move. Same direction 50% is a coin flip; "
              "with n pairs where both moved, a share further than about 1/√n from 50% is unlikely to be chance.", ""]
    if lead_lag.empty:
        lines += ["No traded window pairs yet.", ""]
    else:
        lines += markdown_table(lead_lag, {"phase": "Phase", "lag": "Lag (windows)", "window_pairs": "Window pairs",
                                           "moved_pairs": "Both moved", "markets": "Markets",
                                           "same_direction_share": "Same direction",
                                           "correlation": "Correlation"},
                                {"window_pairs": "{:,}", "moved_pairs": "{:,}", "markets": "{:,}",
                                 "same_direction_share": "{:.1%}",
                                 "correlation": "{:.3f}"})
        lines.append("")
    lines += ["Caveats: a game-winner game has two markets, one per team, which move together, so window pairs "
              "are not independent and the coin-flip test is generous. Windows with no trades are left out. "
              "Correlation weighs big trades heavily; the same-direction share counts each window once.", ""]
    text = "\n".join(lines)
    (REPORTS / "trade_flow.md").write_text(text, encoding="utf-8")
    (REPORTS / "trade_flow.json").write_text(json.dumps(
        {"findings": findings, "kickoff": summary, "lead_lag": lead_lag.to_dict("records")}, indent=2, default=str),
        encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    from warehouse import queries
    from warehouse.engine import Warehouse

    wh = Warehouse(target)
    try:
        kickoff = queries.run(wh, "kalshi_trades_by_kickoff")
        lead_lag = queries.run(wh, "kalshi_flow_lead_lag")
    finally:
        wh.close()
    FIGURES.mkdir(parents=True, exist_ok=True)
    drawn = not (kickoff.empty and lead_lag.empty)
    if drawn:
        figure(lead_lag, kickoff, FIGURES / "trade_flow.png")
    return write_report(lead_lag, kickoff, drawn)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
