# Reconciliation

Target: duckdb. 64 checks passed, 0 failed, 0 skipped. Each row follows one count or total from where it was collected to where it is served.

## Landed files to stage files

| Check | Expected | Actual | Result |
|---|---|---|---|
| Kalshi hourly candles in 38,199 landed JSON files = rows staged | 2,474,065 | 2,474,065 | ok |
| nflverse games.csv rows from 2015 = rows staged | 3,300 | 3,300 | ok |

## Operational store to the warehouse

| Check | Expected | Actual | Result |
|---|---|---|---|
| prop_quote rows in Postgres = raw.odds_quotes rows | 948 | 948 | ok |
| total of quoted lines in Postgres = in raw.odds_quotes | 40862.0 | 40862.0 | ok |
| board_pick rows in Postgres = raw.board_picks rows | 781 | 781 | ok |
| tracked picks in Postgres = tracked picks in fact_pick | 0 | 0 | ok |

## Stage files to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.nfl_games: rows | 3,300 | 3,300 | ok |
| raw.nfl_games: total total | 145155.0 | 145155.0 | ok |
| raw.nfl_rosters_weekly: rows | 522,805 | 522,805 | ok |
| raw.nfl_player_stats: rows | 209,998 | 209,998 | ok |
| raw.nfl_player_stats: total receiving_yards | 1551557.0 | 1551557.0 | ok |
| raw.nfl_injuries: rows | 63,956 | 63,956 | ok |
| raw.kalshi_markets: rows | 41,361 | 41,361 | ok |
| raw.kalshi_markets: total threshold | 1963587.5 | 1963587.5 | ok |
| raw.kalshi_candles: rows | 2,474,065 | 2,474,065 | ok |
| raw.kalshi_candles: total volume | 6955983100.51 | 6955983100.5103 | ok |
| raw.calendar_dates: rows | 4,748 | 4,748 | ok |
| raw.model_player_features: rows | 117,219 | 117,219 | ok |
| raw.model_market_predictions: rows | 35,259 | 35,259 | ok |
| raw.model_game_predictions: rows | 557 | 557 | ok |
| raw.odds_quotes: rows | 948 | 948 | ok |
| raw.odds_quotes: total line | 40862.0 | 40862.0 | ok |
| raw.board_picks: rows | 781 | 781 | ok |
| raw.board_picks: total edge | -25.8018 | -25.8018 | ok |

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
| mart.fact_market_price keeps every row of raw.kalshi_candles: rows | 2474065.0 | 2474065.0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: total volume | 6955983100.5105 | 6955983100.5105 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 209998.0 | 209998.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total receiving_yards | 1551557.0 | 1551557.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 209998.0 | 209998.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total rushing_yards | 726983.0 | 726983.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: rows | 41361.0 | 41361.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: total threshold | 1963587.5 | 1963587.5 | ok |
| mart.dim_game keeps every row of raw.nfl_games: rows | 3300.0 | 3300.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: total total_points | 145155.0 | 145155.0 | ok |
| dim_player: one current version per player | 10,266 | 10,266 | ok |
| dim_player: every roster week falls inside exactly one version | 520,885 | 520,885 | ok |
| dim_player: a version's team matches the roster for every week it covers | 0 | 0 | ok |
| fact_player_game: share of stat lines with no roster version (limit 0.5%) | <= 0.005 | 0.0 | ok |
| fact_player_game: every row has a team and an opponent in dim_team | 0 | 0 | ok |
| fact_market_snapshot: no price taken after kickoff | 0 | 0 | ok |

## SQL against the pandas pipeline

| Check | Expected | Actual | Result |
|---|---|---|---|
| every market in the pandas Gold table is in fact_market_snapshot | 35,259 | 35,259 | ok |
| pre-kickoff snapshot: largest relative difference in market_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_bid | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_ask | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in spread | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in volume_pre_kickoff | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in snapshot_age_min | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in model_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: markets whose liquid flag differs | 0 | 0 | ok |
| Brier score, model, game_winner, liquid markets | 0.22073 | 0.22073 | ok |
| Brier score, market, game_winner, liquid markets | 0.211913 | 0.211913 | ok |
| Brier score, model, rec_yds, liquid markets | 0.182344 | 0.182344 | ok |
| Brier score, market, rec_yds, liquid markets | 0.175005 | 0.175005 | ok |
| Brier score, model, rush_yds, liquid markets | 0.183262 | 0.183262 | ok |
| Brier score, market, rush_yds, liquid markets | 0.171282 | 0.171282 | ok |
| player versions identical to pandas for the 10,079 players never listed twice in one week | 29,265 | 29,265 | ok |

Note: 187 players have a week on two teams; pandas resolved those by file order, SQL by a fixed rule, so they are compared separately.

