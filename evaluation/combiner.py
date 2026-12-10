"""Does anything add to Kalshi's pre-kickoff price? A walk-forward combiner on top of the price.

Run: python -m evaluation.combiner      (after pipeline.gold)
Writes reports/combiner.json and reports/combiner.md.

Each variant is a logistic regression on the logit of Kalshi's mid plus groups of features. For
every week it is refit on markets from strictly earlier weeks and predicts that week; the first
BURN_IN_WEEKS weeks only train. All variants are scored on the same markets, against the price
itself and against the variant they extend. A group is "kept" only when the 95% interval of its
Brier change (resampling whole games) lies entirely below zero.

Signals: every data/signals/<name>.parquet (a unique ticker column plus numeric features) is
left-joined on ticker and gets two variants: on the price alone, and on top of the bands and the model.
An empty feature value (and every feature of a market with no row) is replaced by that feature's mean
over the training weeks, so it says nothing; a market with no row also gets <name>_missing = 1.
Band edges and regularisation are fixed below, before any result was seen; nothing is tuned.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import make_column_transformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluation import market, market_eval, metrics
from ingest import REPO_ROOT

log = logging.getLogger("combiner")

SIGNALS = REPO_ROOT / "data" / "signals"
REPORTS = market_eval.REPORTS
BURN_IN_WEEKS = 4  # the first four weeks (2025 weeks 1-4, game winners only) are never scored
BAND_EDGES = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]  # YES-price bands, ten cents wide
REGULARISATION_C = 1.0  # scikit-learn's default L2 strength, not tuned
EDGES = [0.03, 0.05]
SCOPE_NAMES = {"all": "All", **market_eval.FAMILIES}

VariantSpecs = dict[str, tuple[list[str], "str | None"]]


def load_markets() -> pd.DataFrame:
    """The markets market_eval scores: liquid Gold rows with both a model and a market probability."""
    gold = pd.read_parquet(market_eval.GOLD)
    liquid = gold[gold["liquid"]]
    markets = liquid.dropna(subset=["model_prob", "market_prob"]).reset_index(drop=True)
    log.info("gold %s; dropped %d illiquid markets and %d with no model or market probability; markets %s",
             gold.shape, len(gold) - len(liquid), len(liquid) - len(markets), markets.shape)
    return markets


def add_features(markets: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Logits of the price and the model, family indicators and family x YES-price-band indicators."""
    price = markets["market_prob"].clip(metrics.EPS, 1 - metrics.EPS)
    model = markets["model_prob"].clip(metrics.EPS, 1 - metrics.EPS)
    band_index = np.digitize(markets["market_prob"], BAND_EDGES[1:-1])
    band_label = pd.Series([f"{BAND_EDGES[i]:.1f}-{BAND_EDGES[i + 1]:.1f}" for i in band_index], index=markets.index)
    families = pd.get_dummies(markets["family"], prefix="family", dtype=float)
    bands = pd.get_dummies(markets["family"] + "_" + band_label, prefix="band", dtype=float)
    frame = pd.concat([markets.assign(price_logit=np.log(price / (1 - price)), model_logit=np.log(model / (1 - model))),
                       families, bands], axis=1)
    groups = {"family": list(families.columns), "price": ["price_logit"], "bands": list(bands.columns),
              "model": ["model_logit"]}
    log.info("features %s: %d family and %d family x band indicators", frame.shape, len(families.columns),
             len(bands.columns))
    return frame, groups


def join_signals(frame: pd.DataFrame, signals_dir: Path) -> tuple[pd.DataFrame, dict[str, list[str]], dict[str, dict]]:
    """Left-join every signal file on ticker.

    Returns the joined frame, each signal's columns (features plus its missing flag) and a count
    of matches per signal. Duplicate tickers or a column name already in use raise ValueError.
    """
    signal_columns, counts = {}, {}
    for path in sorted(signals_dir.glob("*.parquet")):
        name = path.stem
        signal = pd.read_parquet(path)
        duplicates = int(signal["ticker"].duplicated().sum())
        if duplicates:
            raise ValueError(f"{path.name}: {duplicates} duplicate tickers")
        features = [c for c in signal.columns if c != "ticker"]
        flag = f"{name}_missing"
        clashes = set(features + [flag]) & set(frame.columns)
        if clashes:
            raise ValueError(f"{path.name}: columns already in use: {sorted(clashes)}")
        signal = signal.astype({c: float for c in features})
        frame = frame.merge(signal, on="ticker", how="left", indicator=True)
        matched = frame.pop("_merge") == "both"
        empty_values = int(frame.loc[matched, features].isna().sum().sum())  # left empty: fit_variant fills them
        frame[flag] = (~matched).astype(float)
        signal_columns[name] = features + [flag]
        counts[name] = {"features": features, "markets_matched": int(matched.sum()), "markets": int(len(frame)),
                        "signal_rows": int(len(signal)),
                        "signal_rows_unmatched": int((~signal["ticker"].isin(frame["ticker"])).sum()),
                        "empty_values_in_matched_rows": empty_values}
        log.info("signal %s: %d features; %d of %d markets matched (rest get %s = 1); %d of its %d rows match no "
                 "market; %d empty values in matched rows; every empty value takes the training weeks' mean",
                 name, len(features), counts[name]["markets_matched"], len(frame), flag,
                 counts[name]["signal_rows_unmatched"], len(signal), empty_values)
    if not counts:
        log.info("no signal files in %s", signals_dir)
    return frame, signal_columns, counts


def variant_specs(groups: dict[str, list[str]], signal_columns: dict[str, list[str]]) -> VariantSpecs:
    """Each variant's feature columns and the variant it extends (None for the price alone)."""
    base = groups["family"] + groups["price"]
    full = base + groups["bands"] + groups["model"]
    specs = {"price": (base, None),
             "price + bands": (base + groups["bands"], "price"),
             "price + model": (base + groups["model"], "price"),
             "price + bands + model": (full, "price + bands")}
    for name, columns in signal_columns.items():
        specs[f"price + {name}"] = (base + columns, "price")  # the signal against the price alone
        specs[f"price + bands + model + {name}"] = (full + columns, "price + bands + model")
    return specs


def fit_variant(features: pd.DataFrame, outcome: pd.Series) -> Pipeline:
    """L2 logistic regression; columns that are not 0/1 indicators are standardised on the training rows.

    An empty value takes the training rows' mean of its column, which is zero once standardised: a
    filled-in 0 would read as a real value (balanced order flow, say) where the mean is far from 0.
    """
    continuous = [c for c in features.columns if not features[c].isin([0, 1]).all()]
    fill_and_scale = make_pipeline(SimpleImputer(keep_empty_features=True), StandardScaler())
    scaler = make_column_transformer((fill_and_scale, continuous), remainder="passthrough")
    return make_pipeline(scaler, LogisticRegression(C=REGULARISATION_C, max_iter=1000)).fit(features, outcome)


def walk_forward(frame: pd.DataFrame, specs: VariantSpecs) -> pd.DataFrame:
    """Each variant's probability for every market after the burn-in, fit only on strictly earlier weeks.

    Returns one column per variant, indexed like the scored rows of `frame`.
    """
    if frame[["season", "week"]].isna().any().any():
        raise ValueError("markets without a season or week cannot be placed in time")
    week_index = frame.groupby(["season", "week"]).ngroup()  # 0, 1, ... in (season, week) order
    predictions = []
    for week in range(BURN_IN_WEEKS, week_index.max() + 1):
        train, test = frame[week_index < week], frame[week_index == week]
        probs = {name: fit_variant(train[columns], train["outcome"]).predict_proba(test[columns])[:, 1]
                 for name, (columns, _) in specs.items()}
        predictions.append(pd.DataFrame(probs, index=test.index))
    scored = pd.concat(predictions)
    log.info("walk-forward: %d weeks, %d burn-in; %d of %d markets scored (%d in burn-in weeks, unscored) x %d variants",
             week_index.max() + 1, BURN_IN_WEEKS, len(scored), len(frame), len(frame) - len(scored), len(specs))
    return scored


def scopes(scored: pd.DataFrame) -> list[str]:
    return ["all"] + [family for family in market_eval.FAMILIES if family in set(scored["family"])]


def brier_table(scored: pd.DataFrame, predictions: pd.DataFrame, specs: VariantSpecs) -> list[dict]:
    """Brier of each variant and of Kalshi's mid, overall and per family, with game-resampled changes."""
    rows = []
    for scope in scopes(scored):
        part = scored if scope == "all" else scored[scored["family"] == scope]
        games = part["game_id"].to_numpy()
        kalshi = metrics.brier(part["market_prob"], part["outcome"])
        losses = {name: metrics.brier(predictions.loc[part.index, name], part["outcome"]) for name in specs}
        for name, (_, parent) in specs.items():
            row = {"scope": scope, "variant": name, "parent": parent, "markets": int(len(part)),
                   "games": int(part["game_id"].nunique()), "brier_kalshi": round(float(kalshi.mean()), 4),
                   "brier": round(float(losses[name].mean()), 4),
                   "minus_kalshi": metrics.loss_change(losses[name], kalshi, games)}
            if parent:
                row["minus_parent"] = metrics.loss_change(losses[name], losses[parent], games)
            rows.append(row)
    return rows


def bets_table(scored: pd.DataFrame, predictions: pd.DataFrame) -> list[dict]:
    """Simulated bets at the quoted bid and ask with each variant's probability, per family and pooled."""
    rows = []
    quotes = scored.rename(columns={"market_prob": "close_mid"})
    families = scopes(scored)[1:]
    for name in predictions.columns:
        for edge in EDGES:
            placed = []
            for family in families:
                part = quotes[quotes["family"] == family]
                bets = market.simulate_bets(part.assign(model_prob=predictions.loc[part.index, name]), min_edge=edge,
                                            one_per_ladder=family != "game_winner")
                placed.append(bets)
                rows.append({"variant": name, "family": family, "min_edge": edge, **market.summarize_bets(bets)})
            rows.append({"variant": name, "family": "all", "min_edge": edge,
                         **market.summarize_bets(pd.concat(placed, ignore_index=True))})
    return rows


def span(change: dict) -> str:
    return f"{change['change']:+.4f} ({change['ci95'][0]:+.4f} to {change['ci95'][1]:+.4f})"


def direction(change: dict, better: str, worse: str, neither: str) -> str:
    low, high = change["ci95"]
    return better if high < 0 else worse if low > 0 else neither


def findings(brier_rows: list[dict], bet_rows: list[dict]) -> dict[str, str]:
    """One plain sentence per variant from the overall Brier change, per-family wins and pooled bets at 0.05."""
    out = {}
    for row in (r for r in brier_rows if r["scope"] == "all"):
        name, parent = row["variant"], row["parent"]
        text = (f"{name}: Brier {row['brier']:.4f} against Kalshi's {row['brier_kalshi']:.4f}, "
                + direction(row["minus_kalshi"], "better than the price", "worse than the price",
                            "no clear difference from the price") + f" {span(row['minus_kalshi'])}")
        if parent:
            added = name[len(parent) + 3:]
            text += (f"; adding {added} to {parent} " + direction(row["minus_parent"], "helps", "hurts",
                                                                  "makes no clear difference")
                     + f" {span(row['minus_parent'])}")
        wins = [SCOPE_NAMES[r["scope"]].lower() for r in brier_rows
                if r["variant"] == name and r["scope"] != "all" and r["minus_kalshi"]["kept"]]
        text += f"; it beats the price within {', '.join(wins)}" if wins else "; it beats the price in no single family"
        pooled = next(r for r in bet_rows if r["variant"] == name and r["family"] == "all" and r["min_edge"] == 0.05)
        if pooled["bets"]:
            low, high = pooled["roi_ci95"]
            text += (f"; at a 0.05 edge its {pooled['bets']:,} bets returned {pooled['roi']:+.1%} after fees "
                     f"({low:+.1%} to {high:+.1%}" + (", which includes zero)." if low <= 0 <= high else ")."))
        else:
            text += "; it finds no bet at a 0.05 edge."
        out[name] = text
    return out


def write_markdown(out: dict) -> None:
    setup = out["setup"]
    signals = ", ".join(f"{name} ({c['markets_matched']:,} of {c['markets']:,} markets matched)"
                        for name, c in setup["signals"].items()) or "none"
    lines = ["# Does anything add to Kalshi's price?", "",
             f"{setup['markets_scored']:,} liquid markets from {setup['games_scored']} games scored in "
             f"{setup['weeks_scored']} weeks ({setup['first_scored_week']} to {setup['last_scored_week']}); the first "
             f"{setup['burn_in_weeks']} weeks only train. Each variant is a logistic regression on the logit of "
             "Kalshi's last pre-kickoff mid plus family indicators, refit every week on strictly earlier weeks. "
             f"Bands are ten-cent YES-price bands per family; L2 strength C = {setup['regularisation_c']}, not tuned. "
             f"Signals found: {signals}.", "",
             "Brier score: lower is better. Changes carry a 95% interval from resampling whole games; a group is kept "
             "only when the interval lies entirely below zero.", "",
             "## Brier score", "",
             "| Market | Variant | Markets | Games | Kalshi | Variant | Minus Kalshi | Kept | Extends | "
             "Minus what it extends | Kept |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in out["brier"]:
        parent = row.get("minus_parent")
        lines.append(f"| {SCOPE_NAMES[row['scope']]} | {row['variant']} | {row['markets']:,} | {row['games']} | "
                     f"{row['brier_kalshi']:.4f} | {row['brier']:.4f} | {span(row['minus_kalshi'])} | "
                     f"{'yes' if row['minus_kalshi']['kept'] else 'no'} | {row['parent'] or ''} | "
                     f"{span(parent) if parent else ''} | {('yes' if parent['kept'] else 'no') if parent else ''} |")
    lines += ["", "## Simulated bets", "",
              "A bet is placed when the variant's edge after the spread and Kalshi's taker fee is at least the "
              "threshold, at the quoted bid or ask: 100 contracts, one bet per player ladder. ROI is profit over "
              "money staked.", "",
              "| Variant | Market | Min. edge | Bets | ROI | 95% interval | Win rate |", "|---|---|---|---|---|---|---|"]
    for row in out["bets"]:
        head = f"| {row['variant']} | {SCOPE_NAMES[row['family']]} | {row['min_edge']:.2f} | {row['bets']:,} |"
        if row["bets"]:
            lines.append(f"{head} {row['roi']:+.1%} | {row['roi_ci95'][0]:+.1%} to {row['roi_ci95'][1]:+.1%} | "
                         f"{row['win_rate']:.1%} |")
        else:
            lines.append(f"{head} | | |")
    lines += ["", "## Findings", ""] + [f"- {text}" for text in out["findings"].values()]
    (REPORTS / "combiner.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    frame, groups = add_features(load_markets())
    frame, signal_columns, signal_counts = join_signals(frame, SIGNALS)
    log.info("joined %s", frame.shape)
    specs = variant_specs(groups, signal_columns)
    predictions = walk_forward(frame, specs)
    scored = frame.loc[predictions.index]
    weeks = scored[["season", "week"]].drop_duplicates().sort_values(["season", "week"])
    label = lambda row: f"{int(row['season'])} week {int(row['week'])}"
    brier_rows = brier_table(scored, predictions, specs)
    bet_rows = bets_table(scored, predictions)
    out = {"setup": {"markets": int(len(frame)), "markets_scored": int(len(scored)),
                     "games_scored": int(scored["game_id"].nunique()), "burn_in_weeks": BURN_IN_WEEKS,
                     "weeks_scored": int(len(weeks)), "first_scored_week": label(weeks.iloc[0]),
                     "last_scored_week": label(weeks.iloc[-1]), "band_edges": BAND_EDGES,
                     "regularisation_c": REGULARISATION_C, "signals": signal_counts,
                     "variants": {name: {"columns": columns, "extends": parent} for name, (columns, parent) in specs.items()},
                     "entry": "last hourly candle before kickoff (Gold snapshot)"},
           "brier": brier_rows, "bets": bet_rows, "findings": findings(brier_rows, bet_rows)}
    (REPORTS / "combiner.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    write_markdown(out)
    print((REPORTS / "combiner.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
