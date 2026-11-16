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
