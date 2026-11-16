# CNDE-Final-Project: Market vs. Model

Does a model built only from public NFL stats price player and game outcomes as well as the betting market, and does fan sentiment explain where the two disagree?

We will serve each Sunday's model-vs-market gaps in an app. Bettors and fantasy players want to know where public data disagrees with the price; sports media need an evidence-based read on market accuracy; and exchange integrity teams care when prices move ahead of public information.

## Pipeline

```
ingest/  (laptop; Databricks Free Edition blocks outbound internet)
  nflverse.py          -> landing/nflverse/   pbp, weekly stats, rosters, snaps, injuries, games.csv (2015-2026)
  kalshi_backfill.py   -> landing/kalshi/     settled markets (historical + live tiers) and hourly candles
capture.py             -> capture/            live Kalshi polls + Bluesky Jetstream on game days
pipeline/
  silver.py            -> data/silver/        dim_team, dim_game, dim_player (SCD2), dim_market,
                                              fact_player_game, fact_market_price
  gold.py              -> data/gold/          gold_market_vs_model: one row per market at its pre-kickoff snapshot
  results.py           -> reports/            EDA figures, results.json, player-match hand check
scripts/upload_to_databricks.sh               push landing/ and data/ to a Unity Catalog Volume
```

## Run

```bash
pip install -r requirements.txt
python -m ingest.nflverse
python -m ingest.kalshi_backfill markets
python -m ingest.kalshi_backfill candles --tier live
python -m ingest.kalshi_backfill candles --tier historical
python -m pipeline.silver
python -m pipeline.gold
python -m pipeline.results
```

Every backfill step is resumable. `landing/`, `data/`, `capture/` and `logs/` are gitignored; no raw data or credentials are committed.

## Data sources and terms

Kalshi public market data (coursework only, not redistributed); nflverse data releases (MIT code, data owned by the NFL and others, used with attribution); Bluesky public posts (deletions honored in Silver).

## Run it locally

Python 3.9 or newer. From the repo root:

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 1. Collect raw data into landing/ (not committed)
python -m ingest.nflverse
python -m ingest.kalshi_backfill markets
python -m ingest.kalshi_backfill candles --tier live --workers 8
python -m ingest.kalshi_backfill candles --tier historical --workers 8

# 2. Build tables into data/ (not committed)
python -m pipeline.silver      # dimensions, player stats, Kalshi markets and hourly prices
python -m pipeline.gold        # player features + model probability for every market
python -m pipeline.results     # model vs. market report -> reports/
python -m pipeline.validate
python -m evaluation.market_eval   # simulated bets after fees, and where the model trails the market

# 3. Model evaluation on outcomes only (needs just ingest.nflverse)
python -m pipeline.features
python -m evaluation.yards_eval    # yards model, one change at a time
python -m evaluation.games_eval    # game model vs. sportsbook closing lines
python -m pytest

# 4. Live capture and the Bluesky feed (run during games; Ctrl+C to stop)
python capture.py --series KXNFLGAME KXNFLRSHYDS KXNFLRECYDS
python -m pipeline.bluesky         # team mentions per 15 minutes from capture/bluesky/

# 5. The edge board for upcoming games (needs ODDS_API_KEY=... in a .env file; free plan is 500 credits a month)
python -m ingest.odds_api status   # credits left; costs nothing
python -m ingest.odds_api props    # sportsbook player props for games in the next 60 hours (~2 credits a game)
python -m pipeline.odds            # props as contracts, matched to games and players
python -m pipeline.board           # model vs. each book's price -> data/board/board.md
```

The Kalshi and sportsbook collectors must run on your own machine: neither API answers from a
cloud notebook or CI runner we have tried. Everything after collection runs anywhere.

## What the reports say

| Report | Question | Answer so far |
|---|---|---|
| `reports/yards_eval.md` | Which changes to the yards model lower error on seasons it has not seen? | Usage, availability, context and current role do. Closing sportsbook lines and expected yards (ffopportunity) add almost nothing and are left out. |
| `reports/market_eval.md` | Does the model price Kalshi's markets better than Kalshi, and would betting its disagreements pay? | No. Kalshi is ahead on all three markets and simulated bets lose after fees. Overs lose 5% to 21%; unders land between -3% and +3%, which is not distinguishable from zero. |
| `reports/games_eval.md` | Does the game model beat the sportsbooks' closing lines? | No. It trails the line on win probability, margin and total in every season from 2018. |

## Reading the edge board

`data/board/board.md` lists the contracts where the model's probability is furthest above the
break-even of a book's price, one row per player, market and side at the book with the best price.
It is a list of disagreements to look into, not a list of bets: no rule in this repo has beaten
its price in a backtest.

The board has two parts. The first holds unders on players with no injury designation, at least
17 career games and a game in the last 16 days, which is where the model has come closest to
break-even. Everything else goes in the second part with the reason for caution written on the
row: the bet is an over, the player is on the injury report, he has little history, he is coming
off a layoff, or our data says he is out while a book is still pricing him. Those reasons come
from `reports/market_eval.md`, not from judgment.

Sportsbooks void a player prop when the player does not play, so the board's probabilities
assume he plays and the chance that he sits is shown as a caution instead of being multiplied in.

## How the yardage model is judged

`reports/yards_eval.md` compares every version of the rushing and receiving yards model on
seasons it was not trained on, using only information available before kickoff. A change to
the model is kept only if it lowers out-of-sample error there. `tests/test_features_leakage.py`
rebuilds the feature table from data cut off before a given week and fails if any of that
week's features change, which is how we know no feature looks ahead.

| Folder | What it holds |
|---|---|
| `ingest/` | Collectors that write raw source files to `landing/`: nflverse, Kalshi and sportsbook odds |
| `pipeline/` | Silver and Gold builds, player features (`features.py`), the yardage model (`yards.py`), the game model (`games.py`), the Bluesky feed (`bluesky.py`), sportsbook props (`odds.py`) and the edge board (`board.py`) |
| `evaluation/` | Metrics, the walk-forward model comparisons, and bet simulation against Kalshi and sportsbook prices |
| `notebooks/` | `lakehouse_pipeline.py`, the Databricks version of Bronze, Silver and Gold including Bluesky |
| `tests/` | Leakage, model, Bluesky and bet-arithmetic tests |
| `reports/` | Committed results and figures |

## Data traps we have hit

- **Kalshi adds ladder rungs during games.** About 9% of 2026 yard-ladder markets opened after
  kickoff, and which rungs get added depends on how the player is doing. Anything built from the
  set of rungs listed for a player (how many, the lowest, the middle) must first drop markets
  whose `open_time` is after kickoff, or it leaks the result. Gold is safe because it only scores
  markets with a price before kickoff.
- **Never give a contract a price it did not have.** A sportsbook line with only one side quoted keeps
  the other side empty, and a backtest must grade each bet at the exact price offered. Assuming -110, or
  pairing a consensus line with the best price on any book, is how an edge gets invented.
- **A hit rate means nothing without its break-even.** Heavily favoured alternate lines hit often and
  still lose; every result here is reported against the break-even of the prices actually paid.
- **Depth charts before 2025 have no publication time.** nflverse's weekly charts through 2024 do not
  say when they were posted, so the feature table uses the previous week's chart for those seasons.
  From 2025 the charts are timestamped and the latest one before kickoff is used.
- **The game model's quarterback is the actual starter.** nflverse records who started; starters are
  announced before kickoff, so this is fair against a closing line but not against an early-week line.
- **Team nicknames are ambiguous on Bluesky.** "Giants", "Cardinals", "Jets", "Bills" and "Panthers"
  also match other sports and ordinary words, so raw mention counts overstate NFL attention.
- **A player who sits is not a NO.** Kalshi settled all 476 yard markets on game-day inactives with
  its `scalar` result, not `no`, and sportsbooks void the bet. A price is about his yards if he
  plays, so a model probability that multiplies in the chance he sits will lean under on every
  injured player. Gold scores markets after inactives are announced, where that chance is 1.
- **A book pricing a player is information.** Our injury and roster data can lag by days. When it
  says a player is out and a sportsbook is still offering his line, the book is usually right, so
  the board flags the row instead of treating a near-certain under as an edge.
- **Rolling stats lag a player's current role.** The model trails the market most for players with
  few career games or a long layoff (see `evaluation.market_eval`).

