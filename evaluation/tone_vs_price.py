"""Bluesky fan mood against the Kalshi price: does a change in tone lead the price, or follow it? (#7)

Run (after Monday's games, for the most game windows):
    python -m evaluation.tone_vs_price --target snowflake

It runs the named query `tone_vs_price` and writes reports/tone_vs_price.md, reports/tone_vs_price.json and
reports/figures/tone_vs_price.png, with the slide sentence written from the numbers. "No clear relationship"
is a fine result.

Tone is VADER's score of each post naming a team, taken at capture: a general-purpose word list, so it
misreads sports slang ("they killed it" reads as negative). Averaging over a team's posts in 15 minutes
softens that but does not remove it.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import pandas as pd

from evaluation.trade_flow import PHASES, clear_of_chance, lag_shares, markdown_table
from warehouse import REPORTS

log = logging.getLogger("evaluation.tone_vs_price")

FIGURES = REPORTS / "figures"
VADER_CAVEAT = ("Tone is VADER, a general word list, so it misreads sports slang (\"killed it\" reads as "
                "negative).")


def finding(result: pd.DataFrame, phase: str = "during the game") -> str:
    """One sentence on whether fan tone moves with, ahead of, or after a team's Kalshi price, in one phase."""
    shares = lag_shares(result, phase)
    where = "during games" if phase == "during the game" else "before kickoff"
    if not {-1, 0, 1} <= set(shares):
        return f"Too few 15-minute windows with enough scored posts {where} to compare tone with the price."
    (before, n_before), (same, n_same), (after, n_after) = shares[-1], shares[0], shares[1]
    opening = f"{where.capitalize()}, a team's fan tone and its Kalshi price moved the same way in {same:.0%} " \
              f"of 15-minute windows"
    if not clear_of_chance(same, n_same):
        opening = f"{where.capitalize()}, a team's fan tone and its Kalshi price moved the same way in only " \
                  f"{same:.0%} of 15-minute windows, about a coin flip"
    if clear_of_chance(after, n_after) and after > 0.5 and after - 0.5 > abs(before - 0.5):
        return (f"{opening}, and a change in tone was followed by a price move the same way {after:.0%} of the "
                f"time in the next 15 minutes: mood ran ahead of the price.")
    if clear_of_chance(before, n_before) and before > 0.5:
        return (f"{opening}; tone followed the price's move from the window before {before:.0%} of the time, "
                f"but did not predict the next one ({after:.0%}): the price moved first and fans' mood caught "
                f"up.")
    return (f"{opening}; neither led the other (next window {after:.0%}, previous {before:.0%}): no clear "
            f"lead or lag.")


def figure(result: pd.DataFrame, path) -> None:
    from eda import style  # matplotlib loads only when a chart is drawn

    fig, ax = style.new_figure(7.5, 4.2)
    width = 0.38
    for offset, phase, color in ((-width / 2, PHASES[0], style.BLUE), (width / 2, PHASES[1], style.ORANGE)):
        part = result[result["phase"] == phase].sort_values("lag")
        if not part.empty:
            ax.bar(part["lag"] + offset, part["same_direction_share"], width=width, color=color, label=phase)
    ax.axhline(0.5, color=style.INK_MUTED, linewidth=1, linestyle=(0, (4, 3)))
    ax.annotate("coin flip", (1, 0.5), xycoords=("axes fraction", "data"), xytext=(-4, 4),
                textcoords="offset points", ha="right", color=style.INK_SECONDARY, fontsize=9)
    ax.set_ylim(0, 1)
    ax.set_xticks(range(-2, 3))
    ax.set_xticklabels(["-2", "-1", "same\nwindow", "+1", "+2"])
    ax.yaxis.set_major_formatter(lambda value, _: f"{value:.0%}")
    ax.set_xlabel("Price move, in 15-minute windows after (+) or before (-) the tone change")
    ax.set_ylabel("Tone and price moved the same way")
    ax.legend(frameon=False, fontsize=9, labelcolor=style.INK_SECONDARY, loc="upper right")
    style.title(ax, "Does Bluesky mood move ahead of the Kalshi price?",
                "Share of window pairs where a team's fan tone and its game-winner price moved together")
    fig.subplots_adjust(top=0.8, bottom=0.18, left=0.1, right=0.97)
    style.save(fig, path, layout=False)


def write_report(result: pd.DataFrame, figure_drawn: bool) -> str:
    findings = {"during_the_game": finding(result, "during the game"),
                "before_kickoff": finding(result, "before kickoff")}
    lines = ["# Bluesky fan mood against the Kalshi price", "",
             "For each team's Kalshi game-winner market, from 24 hours before kickoff to 4 hours after, in "
             "15-minute windows: the change in the average tone of Bluesky posts naming the team (`mart.fact_team_buzz`, "
             "windows with 5+ scored posts) beside the team's price move (`mart.fact_live_quote`). Made by "
             "`python -m evaluation.tone_vs_price` from `sql/analysis/tone_vs_price.sql`.", "",
             "## For the findings slide", "",
             f"- {findings['during_the_game']}",
             f"- {findings['before_kickoff']}",
             f"- {VADER_CAVEAT}", ""]
    if figure_drawn:
        lines += ["![Tone vs. price](figures/tone_vs_price.png)", ""]
    lines += ["## The numbers", "",
              "Lag +1 sets a tone change beside the next window's price move. Same direction 50% is a coin flip; "
              "with n pairs where both moved, a share further than about 1/√n from 50% is unlikely to be chance.", ""]
    if result.empty:
        lines += ["No windows to compare yet: the tone and the live quotes need to overlap around a game.", ""]
    else:
        lines += markdown_table(result, {"phase": "Phase", "lag": "Lag (windows)", "window_pairs": "Window pairs",
                                         "moved_pairs": "Both moved", "games": "Games",
                                         "same_direction_share": "Same direction", "correlation": "Correlation"},
                                {"window_pairs": "{:,}", "moved_pairs": "{:,}", "games": "{:,}",
                                 "same_direction_share": "{:.1%}", "correlation": "{:.3f}"})
        lines.append("")
    lines += ["Caveats: during a game, a score moves the price and the fans' mood at once, so the same window says "
              "little about who leads. The two teams of a game mirror each other, so pairs are not independent and "
              "the coin-flip test is generous.", ""]
    text = "\n".join(lines)
    (REPORTS / "tone_vs_price.md").write_text(text, encoding="utf-8")
    (REPORTS / "tone_vs_price.json").write_text(json.dumps(
        {"findings": findings, "result": result.to_dict("records")}, indent=2, default=str), encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    from warehouse import queries
    from warehouse.engine import Warehouse

    wh = Warehouse(target)
    try:
        result = queries.run(wh, "tone_vs_price")
    finally:
        wh.close()
    FIGURES.mkdir(parents=True, exist_ok=True)
    if not result.empty:
        figure(result, FIGURES / "tone_vs_price.png")
    return write_report(result, not result.empty)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
