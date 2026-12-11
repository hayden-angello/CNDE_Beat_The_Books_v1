"""+EV: where a sportsbook's price beats a fair price set by sharper books, and where the model agrees.

Run: python -m pipeline.ev      (after pipeline.board; reads landing/oddspapi/ when ingest.oddspapi has run)
Writes data/board/ev.csv (every priced side of the latest board), data/board/ev.md (the +EV sides) and a
dated copy of the csv under data/board/ev_history/, one per board, for the warehouse and for grading later.

Every contract on the edge board is priced against a fair probability, taken the strongest way available:
  sharp        Pinnacle or Circa price this exact line. Their vig is removed four ways (multiplicative,
               additive, power, Shin) and the lowest probability for the side is kept; two books are averaged.
  sharp_shift  they price this player at another line: their probabilities are moved to this line, by
               interpolating between two lines on either side of it, else with a normal curve fitted to the
               nearest one (no further than 15% of the line).
  consensus    no sharp price: the median of our other books at this exact line, vig removed the same way.
When both sharp_shift and consensus apply, the stricter (lower) probability is kept.

EV is fair probability x decimal price - 1. A side is +EV when that clears its method's threshold (3% on an
exact sharp line, 5% otherwise, as in the scanner this comes from) and is not implausibly large (over 20% is
almost always a stale or mismatched price, so it is marked suspicious instead). A side is high priority when it
is +EV and our yards model, independently, also puts that side above its break-even.

Read it as the board is read: paper tracking. The fair price is the sharp market's, so +EV says the soft book is
out of line with the sharp books, not that the bet will win; and the model's overs lost in the backtest, so an
over flagged high priority still carries the board's caution.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import logging
import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from ingest import REPO_ROOT
from pipeline.board import OVER_FLAG

log = logging.getLogger("ev")

BOARD_DIR = REPO_ROOT / "data" / "board"
EV_HISTORY = BOARD_DIR / "ev_history"
SHARP_BOOKS = ("pinnacle", "circasports")
THRESHOLD_PCT = {"sharp": 3.0, "sharp_shift": 5.0, "consensus": 5.0, "sharp_shift+consensus": 5.0}
MAX_EV_PCT = 20.0  # above this a price is almost always stale or mismatched: shown as suspicious, never flagged
MAX_SHARP_HOLD_PCT = 8.0  # a sharp market with more vig than this is not used
MAX_CONSENSUS_HOLD_PCT = 12.0  # nor is one of our books' markets with more than this
MIN_OTHER_BOOKS = 2  # consensus needs this many of our other books on the same line (our feed has five)
MAX_SHIFT_FRAC = 0.15  # a sharp line is moved at most this fraction of itself (at least 1.5 yards)
# yards are modelled as normal with SD proportional to the mean, as in the scanner's prop models
SD_RATIO = {"rec_yds": 0.65, "rush_yds": 0.55}
EV_COLS = ["board_id", "fetched_at", "kickoff_utc", "game_id", "gsis_id", "full_name", "team", "opponent", "position",
           "family", "book", "is_alt", "line", "side", "price", "breakeven", "fair_p", "fair_price", "ev_pct",
           "method", "fair_books", "fair_lines", "threshold_pct", "is_plus_ev", "is_suspicious", "model_p_side",
           "model_edge", "is_high_priority", "flags"]


# ---------- removing the vig: odds are decimal, one entry per outcome of a market ----------

def devig_multiplicative(odds: list[float]) -> list[float]:
    q = [1 / o for o in odds]
    return [x / sum(q) for x in q]


def devig_additive(odds: list[float]) -> list[float] | None:
    q = [1 / o for o in odds]
    over = (sum(q) - 1) / len(q)
    p = [x - over for x in q]
    return p if all(x > 0 for x in p) else None


def devig_power(odds: list[float]) -> list[float]:
    q = [1 / o for o in odds]
    if sum(q) <= 1:
        return devig_multiplicative(odds)
    lo, hi = 1.0, 20.0
    for _ in range(100):
        k = (lo + hi) / 2
        lo, hi = (k, hi) if sum(x ** k for x in q) > 1 else (lo, k)
    p = [x ** ((lo + hi) / 2) for x in q]
    return [x / sum(p) for x in p]


def devig_shin(odds: list[float]) -> list[float]:
    q = [1 / o for o in odds]
    s = sum(q)
    if s <= 1:
        return devig_multiplicative(odds)

    def probs(z: float) -> list[float]:
        return [(math.sqrt(z * z + 4 * (1 - z) * x * x / s) - z) / (2 * (1 - z)) for x in q]

    lo, hi = 0.0, 0.5
    for _ in range(100):
        z = (lo + hi) / 2
        lo, hi = (z, hi) if sum(probs(z)) > 1 else (lo, z)
    p = probs((lo + hi) / 2)
    return [x / sum(p) for x in p]


def devig_probit(odds: list[float]) -> list[float]:
    """Shift every side's z-score by the same amount until the probabilities sum to 1."""
    nd = NormalDist()
    z = [nd.inv_cdf(min(max(1 / o, 1e-9), 1 - 1e-9)) for o in odds]
    lo, hi = -10.0, 10.0
    for _ in range(200):
        c = (lo + hi) / 2
        lo, hi = (c, hi) if sum(nd.cdf(zi - c) for zi in z) > 1 else (lo, c)
    p = [nd.cdf(zi - (lo + hi) / 2) for zi in z]
    return [x / sum(p) for x in p]


METHODS = (devig_multiplicative, devig_additive, devig_power, devig_shin)


def fair_worst_case(odds: list[float]) -> list[float]:
    """Every method, and for each outcome the lowest fair probability: a bet only counts as +EV if it is +EV
    however the vig is assumed to be spread."""
    results = [r for r in (m(odds) for m in METHODS) if r]
    return [min(r[i] for r in results) for i in range(len(odds))]


def fair_central(odds: list[float]) -> list[float]:
    """The average of the methods: used where the probability itself is moved to another line."""
    results = [r for r in (m(odds) for m in METHODS) if r]
    return [sum(r[i] for r in results) / len(results) for i in range(len(odds))]


def hold_pct(odds: list[float]) -> float:
    return (sum(1 / o for o in odds) - 1) * 100


def decimal(american: float) -> float:
    return 1 + american / 100 if american > 0 else 1 + 100 / abs(american)


def american(dec: float) -> float:
    return round((dec - 1) * 100) if dec >= 2 else round(-100 / (dec - 1))


# ---------- moving a probability to another line ----------

def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _normal_over(line: float, mu: float, ratio: float) -> float:
    return 0.5 * math.erfc((line - mu) / max(ratio * mu, 1e-6) / math.sqrt(2))


def _fit_normal(line: float, p_over: float, ratio: float) -> float:
    lo, hi = 1e-3, 10 * line + 100
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _normal_over(line, mid, ratio) < p_over else (lo, mid)
    return (lo + hi) / 2


def is_half_line(x: float) -> bool:
    return abs((x * 2) % 2 - 1) < 1e-9


def p_over_at(line: float, points: list[tuple[float, float]], family: str) -> tuple[float | None, str]:
    """P(over `line`) from sharp (line, fair P(over)) points for one player and stat, and how it was got."""
    if not is_half_line(line):
        return None, "whole-number line (a push is possible)"
    pts = sorted((l, p) for l, p in points if is_half_line(l) and 0 < p < 1)
    if not pts:
        return None, "no usable sharp line"
    below, above = [pt for pt in pts if pt[0] < line], [pt for pt in pts if pt[0] > line]
    if below and above:  # bracketed: interpolate in log-odds, no distribution assumed
        (l1, p1), (l2, p2) = below[-1], above[0]
        w = (line - l1) / (l2 - l1)
        return 1 / (1 + math.exp(-(_logit(p1) + w * (_logit(p2) - _logit(p1))))), f"between {l1:g} and {l2:g}"
    line_from, p_from = min(pts, key=lambda pt: abs(pt[0] - line))
    if abs(line - line_from) > max(1.5, MAX_SHIFT_FRAC * line_from):
        return None, "too far from a sharp line"
    ratio = SD_RATIO[family]
    return _normal_over(line, _fit_normal(line_from, p_from, ratio), ratio), f"moved from {line_from:g}"


# ---------- pricing the board ----------

def _two_sided(rows: pd.DataFrame, max_hold: float) -> pd.DataFrame:
    """Rows with both prices whose market's vig is within `max_hold`, with decimal odds (kept as given when the
    source quotes decimal odds, as OddsPapi does, so nothing is rounded through American odds)."""
    if "over_dec" not in rows.columns:
        rows = rows.dropna(subset=["over_price", "under_price"])
        rows = rows.assign(over_dec=rows["over_price"].map(decimal), under_dec=rows["under_price"].map(decimal))
    rows = rows.dropna(subset=["over_dec", "under_dec"])
    if rows.empty:
        return rows
    hold = [hold_pct([o, u]) for o, u in zip(rows["over_dec"], rows["under_dec"])]
    return rows[[-1 <= h <= max_hold for h in hold]]


def sharp_fair(contract, sharp: pd.DataFrame) -> tuple[dict | None, str, str, str]:
    """Fair {"over": p, "under": p} for one contract from the sharp books, the method, books and lines used."""
    exact = sharp[sharp["line"] == contract.line]
    if not exact.empty:
        per_book = [fair_worst_case([r.over_dec, r.under_dec]) for r in exact.itertuples()]
        fair = {"over": float(np.mean([p[0] for p in per_book])), "under": float(np.mean([p[1] for p in per_book]))}
        return fair, "sharp", "+".join(sorted(exact["book"].unique())), f"{contract.line:g}"
    # each sharp line's central P(over), averaged across the sharp books that price it
    points = {}
    for r in sharp.itertuples():
        points.setdefault(r.line, []).append(fair_central([r.over_dec, r.under_dec])[0])
    p_over, how = p_over_at(contract.line, [(l, float(np.mean(v))) for l, v in points.items()], contract.family)
    if p_over is None:
        return None, "", "", ""
    return ({"over": p_over, "under": 1 - p_over}, "sharp_shift", "+".join(sorted(sharp["book"].unique())), how)


def consensus_fair(contract, others: pd.DataFrame) -> tuple[dict | None, str]:
    """Median fair probability from our other books on the exact same line."""
    same = others[(others["line"] == contract.line) & (others["book"] != contract.book)]
    if same["book"].nunique() < MIN_OTHER_BOOKS:
        return None, ""
    per_book = [fair_worst_case([r.over_dec, r.under_dec]) for r in same.itertuples()]
    return ({"over": float(np.median([p[0] for p in per_book])), "under": float(np.median([p[1] for p in per_book]))},
            "+".join(sorted(same["book"].unique())))


def side_flags(flags, side: str) -> str:
    """A board row's cautions belong to the model's side; the over-only one follows the side being priced."""
    kept = [f for f in ("" if pd.isna(flags) else str(flags)).split("; ") if f and f != OVER_FLAG]
    return "; ".join(kept + [OVER_FLAG] if side == "over" else kept)


def score(board: pd.DataFrame, sharp: pd.DataFrame | None) -> pd.DataFrame:
    """One row per side of every contract a book is still offering, with its fair price, EV and the model's view.

    board: the edge board (pipeline.board), one row per contract with both prices and model_p_over.
    sharp: sharp-book quotes matched to the board's games and players (ingest.oddspapi), or None.
    """
    columns = [c for c in EV_COLS if c != "board_id"]
    live = board[~board.get("pulled_by_book", pd.Series(False, index=board.index)).fillna(False).astype(bool)]
    if live.empty:
        return pd.DataFrame(columns=columns)
    key = ["game_id", "gsis_id", "family"]
    sharp_two = (_two_sided(sharp, MAX_SHARP_HOLD_PCT) if sharp is not None and len(sharp)
                 else pd.DataFrame(columns=key + ["book", "line", "over_dec", "under_dec"]))
    sharp_groups = {k: g for k, g in sharp_two.groupby(key)} if len(sharp_two) else {}
    ours = _two_sided(live[~live["is_alt"].astype(bool)], MAX_CONSENSUS_HOLD_PCT)
    our_groups = {k: g for k, g in ours.groupby(key)} if len(ours) else {}
    rows = []
    for c in live.itertuples():
        k = (c.game_id, c.gsis_id, c.family)
        fair, method, books, lines = None, "", "", ""
        if k in sharp_groups:
            fair, method, books, lines = sharp_fair(c, sharp_groups[k])
        if method != "sharp":  # an exact sharp line stands alone; otherwise also try our books' consensus
            cons, cons_books = consensus_fair(c, our_groups[k]) if k in our_groups else (None, "")
            if cons:
                if fair:  # both: keep the stricter probability for each side
                    fair = {s: min(fair[s], cons[s]) for s in fair}
                    method, books = f"{method}+consensus", f"{books}; {cons_books}"
                else:
                    fair, method, books, lines = cons, "consensus", cons_books, f"{c.line:g}"
        for side, price in (("over", c.over_price), ("under", c.under_price)):
            if pd.isna(price):
                continue
            dec = decimal(price)
            p = fair[side] if fair else np.nan
            ev_pct = (p * dec - 1) * 100 if fair else np.nan
            model_p = c.model_p_over if side == "over" else 1 - c.model_p_over
            threshold = THRESHOLD_PCT.get(method, np.nan)
            plus = bool(fair) and ev_pct >= threshold
            suspicious = bool(fair) and ev_pct > MAX_EV_PCT
            model_edge = model_p - 1 / dec
            rows.append({
                "fetched_at": c.fetched_at, "kickoff_utc": c.kickoff_utc, "game_id": c.game_id, "gsis_id": c.gsis_id,
                "full_name": c.full_name, "team": c.team, "opponent": c.opponent, "position": c.position,
                "family": c.family, "book": c.book, "is_alt": bool(c.is_alt), "line": c.line, "side": side,
                "price": price, "breakeven": 1 / dec, "fair_p": p,
                "fair_price": american(1 / p) if fair and 0 < p < 1 else np.nan,
                "ev_pct": round(ev_pct, 2) if fair else np.nan, "method": method or "none",
                "fair_books": books, "fair_lines": lines, "threshold_pct": threshold,
                "is_plus_ev": plus and not suspicious, "is_suspicious": suspicious,
                "model_p_side": model_p, "model_edge": model_edge,
                "is_high_priority": plus and not suspicious and model_edge > 0,
                "flags": side_flags(c.flags, side)})
    out = pd.DataFrame(rows, columns=columns)
    return out.sort_values(["is_high_priority", "ev_pct"], ascending=[False, False], na_position="last") \
              .reset_index(drop=True)


# ---------- the run ----------

FAMILY_LABEL = {"rec_yds": "receiving yards", "rush_yds": "rushing yards"}
METHOD_LABEL = {"sharp": "Pinnacle/Circa, same line", "sharp_shift": "Pinnacle/Circa, moved to this line",
                "consensus": "our other books", "sharp_shift+consensus": "moved sharp line and our books (stricter)"}
MAX_BOARD_AGE = pd.Timedelta(hours=6)  # an older board's prices are stale: re-pricing them would mislead


def write(scored: pd.DataFrame, board_id: str) -> None:
    EV_HISTORY.mkdir(parents=True, exist_ok=True)
    scored = scored.assign(board_id=board_id)[EV_COLS]
    scored.to_csv(BOARD_DIR / "ev.csv", index=False)
    scored.to_csv(EV_HISTORY / f"ev_{board_id.removeprefix('board_')}.csv", index=False)
    plus = scored[scored["is_plus_ev"]]
    header = ["| Priority | Player | Market | Bet | Book | Price | Fair | EV | Fair price from | Model | Caution |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    rows = [f"| {'HIGH' if r.is_high_priority else ''} | {r.full_name} ({r.team}) | {FAMILY_LABEL[r.family]} | "
            f"{r.side} {r.line:g}{' (alt)' if r.is_alt else ''} | {r.book} | {r.price:+.0f} | {r.fair_price:+.0f} | "
            f"{r.ev_pct:+.1f}% | {METHOD_LABEL.get(r.method, r.method)} | {r.model_p_side:.0%} | {r.flags} |"
            for r in plus.itertuples()]
    counts = scored["method"].value_counts().to_dict()
    lines = ["# +EV board", "",
             f"{len(scored):,} priced sides on {scored['game_id'].nunique()} game(s) from {board_id}. "
             f"Fair price found for {len(scored) - counts.get('none', 0):,}: " +
             ", ".join(f"{METHOD_LABEL.get(k, k)} {v:,}" for k, v in counts.items() if k != "none") + ". "
             f"{len(plus)} side(s) are +EV and {int(scored['is_high_priority'].sum())} of them high priority "
             "(our model also favours that side). Paper tracking only.", ""]
    lines += header + rows if rows else ["No +EV side on this board."]
    (BOARD_DIR / "ev.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    from ingest import oddspapi

    path = BOARD_DIR / "board.csv"
    if not path.exists():
        raise SystemExit("No edge board yet. Run `python -m pipeline.board` first.")
    board = pd.read_csv(path, parse_dates=["fetched_at"])
    newest = board["fetched_at"].max()
    newest = newest.tz_localize("UTC") if newest.tzinfo is None else newest
    if pd.Timestamp.now(tz="UTC") - newest > MAX_BOARD_AGE:
        log.warning("the edge board is from %s, too old to price: +EV skipped", newest)
        return
    sharp = oddspapi.sharp_quotes(board)
    scored = score(board, sharp)
    if scored.empty:
        log.warning("nothing on the board to price")
        return
    write(scored, f"board_{newest:%Y%m%dT%H%MZ}")
    log.info("+EV: %d sides priced, %d +EV, %d high priority (sharp prices for %d players)", scored["fair_p"].notna().sum(),
             int(scored["is_plus_ev"].sum()), int(scored["is_high_priority"].sum()),
             0 if sharp is None else sharp["gsis_id"].nunique())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
