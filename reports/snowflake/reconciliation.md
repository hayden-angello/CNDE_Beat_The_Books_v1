# Reconciliation

Target: snowflake. 76 checks passed, 0 failed, 0 skipped. Each row follows one count or total from where it was collected to where it is served.

## Landed files to stage files

| Check | Expected | Actual | Result |
|---|---|---|---|
| Kalshi hourly candles in 48,621 landed JSON files = rows staged | 3,100,188 | 3,100,188 | ok |
| nflverse games.csv rows from 2015 = rows staged | 3,300 | 3,300 | ok |

## Operational store to the warehouse

| Check | Expected | Actual | Result |
|---|---|---|---|
| prop_quote rows in Postgres = raw.odds_quotes rows | 4,452 | 4,452 | ok |
| total of quoted lines in Postgres = in raw.odds_quotes | 142075.0 | 142075.0 | ok |
| board_pick rows in Postgres = raw.board_picks rows | 4,140 | 4,140 | ok |
| tracked picks in Postgres = tracked picks in fact_pick | 0 | 0 | ok |

## Stage files to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.nfl_games: rows | 3,300 | 3,300 | ok |
| raw.nfl_games: total total | 147161.0 | 147161.0 | ok |
| raw.nfl_stadiums: rows | 47 | 47 | ok |
| raw.kickoff_weather: rows | 2,451 | 2,451 | ok |
| raw.kickoff_weather: total precip_mm | 634.5 | 634.5 | ok |
| raw.model_game_features: rows | 3,300 | 3,300 | ok |
| raw.nfl_rosters_weekly: rows | 529,797 | 529,797 | ok |
| raw.nfl_player_stats: rows | 213,005 | 213,005 | ok |
| raw.nfl_player_stats: total receiving_yards | 1571885.0 | 1571885.0 | ok |
| raw.nfl_injuries: rows | 64,970 | 64,970 | ok |
| raw.kalshi_markets: rows | 50,472 | 50,472 | ok |
| raw.kalshi_markets: total threshold | 2400847.0 | 2400847.0 | ok |
| raw.kalshi_candles: rows | 3,100,188 | 3,100,188 | ok |
| raw.kalshi_candles: total volume | 8752452226.74 | 8752452226.74 | ok |
| raw.calendar_dates: rows | 4,748 | 4,748 | ok |
| raw.model_player_features: rows | 118,955 | 118,955 | ok |
| raw.model_market_predictions: rows | 44,769 | 44,769 | ok |
| raw.model_game_predictions: rows | 557 | 557 | ok |
| raw.odds_quotes: rows | 4,452 | 4,452 | ok |
| raw.odds_quotes: total line | 142075.0 | 142075.0 | ok |
| raw.board_picks: rows | 4,140 | 4,140 | ok |
| raw.board_picks: total edge | 220.2035 | 220.2035 | ok |

## Live stream parts to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.stream_bluesky_nfl: rows skipped by the load in the 1,061 parts (835,984 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_quotes: rows skipped by the load in the 1,079 parts (138,932,142 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_trades: rows skipped by the load in the 1,061 parts (78,703,108 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |

## RAW to the star schema

| Check | Expected | Actual | Result |
|---|---|---|---|
| mart.dim_team: one row per team_key | 0 | 0 | ok |
| mart.dim_date: one row per date_key | 0 | 0 | ok |
| mart.dim_game: one row per game_key | 0 | 0 | ok |
| mart.dim_player: one row per player_key | 0 | 0 | ok |
| mart.dim_market: one row per market_key | 0 | 0 | ok |
| mart.fact_player_game: one row per gsis_id x game_id | 0 | 0 | ok |
| mart.fact_market_price: one row per market_key x period_end_utc | 0 | 0 | ok |
| mart.fact_market_snapshot: one row per market_key | 0 | 0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: rows | 3100188.0 | 3100188.0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: total volume | 8752452226.74 | 8752452226.74 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 213005.0 | 213005.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total receiving_yards | 1571885.0 | 1571885.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 213005.0 | 213005.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total rushing_yards | 737139.0 | 737139.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: rows | 50472.0 | 50472.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: total threshold | 2400847.0 | 2400847.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: rows | 3300.0 | 3300.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: total total_points | 147161.0 | 147161.0 | ok |
| dim_player: one current version per player | 10,266 | 10,266 | ok |
| dim_player: every roster week falls inside exactly one version | 527,877 | 527,877 | ok |
| dim_player: a version's team matches the roster for every week it covers | 0 | 0 | ok |
| fact_player_game: share of stat lines with no roster version (limit 0.5%) | <= 0.005 | 0.0 | ok |
| fact_player_game: every row has a team and an opponent in dim_team | 0 | 0 | ok |
| fact_market_snapshot: no price taken after kickoff | 0 | 0 | ok |

## SQL against the pandas pipeline

| Check | Expected | Actual | Result |
|---|---|---|---|
| every market in the pandas Gold table is in fact_market_snapshot | 44,769 | 44,769 | ok |
| pre-kickoff snapshot: largest relative difference in market_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_bid | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_ask | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in spread | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in volume_pre_kickoff | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in snapshot_age_min | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in model_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: markets whose liquid flag differs | 0 | 0 | ok |
| Brier score, model, game_winner, liquid markets | 0.219111 | 0.219111 | ok |
| Brier score, market, game_winner, liquid markets | 0.212076 | 0.212076 | ok |
| Brier score, model, rec_yds, liquid markets | 0.180484 | 0.180484 | ok |
| Brier score, market, rec_yds, liquid markets | 0.173522 | 0.173522 | ok |
| Brier score, model, rush_yds, liquid markets | 0.185159 | 0.185159 | ok |
| Brier score, market, rush_yds, liquid markets | 0.171911 | 0.171911 | ok |
| player versions identical to pandas for the 10,079 players never listed twice in one week | 29,397 | 29,397 | ok |
| schedule flags: every Python game is in dim_game | 3,300 | 3,300 | ok |
| schedule flags: games where SQL bye_diff differs from Python | 0 | 0 | ok |
| schedule flags: games where SQL west_to_east_early differs from Python | 0 | 0 | ok |
| schedule flags: games where SQL new_hc differs from Python | 0 | 0 | ok |
| kickoff weather: every forecast row joins a game | 2,451 | 2,451 | ok |

Note: 187 players have a week on two teams; pandas resolved those by file order, SQL by a fixed rule, so they are compared separately.

