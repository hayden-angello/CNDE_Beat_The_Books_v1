# Reconciliation

Target: snowflake. 96 checks passed, 0 failed, 1 skipped. Each row follows one count or total from where it was collected to where it is served.

## Landed files to stage files

| Check | Expected | Actual | Result |
|---|---|---|---|
| Kalshi hourly candles in 48,813 landed JSON files = rows staged | 3,112,243 | 3,112,243 | ok |
| nflverse games.csv rows from 2015 = rows staged | 3,300 | 3,300 | ok |

## Operational store to the warehouse

| Check | Expected | Actual | Result |
|---|---|---|---|
| prop_quote rows in Postgres = raw.odds_quotes rows | 4,770 | 4,770 | ok |
| total of quoted lines in Postgres = in raw.odds_quotes | 151899.0 | 151899.0 | ok |
| board_pick rows in Postgres = raw.board_picks rows | 4,456 | 4,456 | ok |
| tracked picks in Postgres = tracked picks in fact_pick | 0 | 0 | ok |

## Stage files to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.nfl_games: rows | 3,300 | 3,300 | ok |
| raw.nfl_games: total total | 147180.0 | 147180.0 | ok |
| raw.nfl_stadiums: rows | 47 | 47 | ok |
| raw.kickoff_weather: rows | 2,455 | 2,455 | ok |
| raw.kickoff_weather: total precip_mm | 621.6 | 621.6 | ok |
| raw.model_game_features: rows | 3,300 | 3,300 | ok |
| raw.nfl_rosters_weekly: rows | 532,244 | 532,244 | ok |
| raw.nfl_player_stats: rows | 213,073 | 213,073 | ok |
| raw.nfl_player_stats: total receiving_yards | 1572314.0 | 1572314.0 | ok |
| raw.nfl_injuries: rows | 65,275 | 65,275 | ok |
| raw.nfl_game_qbs: rows | 3,300 | 3,300 | ok |
| raw.nfl_stats_player: rows | 213,323 | 213,323 | ok |
| raw.nfl_pbp: rows | 402,617 | 402,617 | ok |
| raw.nfl_snap_counts: rows | 295,060 | 295,060 | ok |
| raw.nfl_ep_weekly: rows | 63,806 | 63,806 | ok |
| raw.nfl_depth_charts: rows | 507,457 | 507,457 | ok |
| raw.kalshi_markets: rows | 50,664 | 50,664 | ok |
| raw.kalshi_markets: total threshold | 2409167.0 | 2409167.0 | ok |
| raw.kalshi_candles: rows | 3,112,243 | 3,112,243 | ok |
| raw.kalshi_candles: total volume | 8792789178.88 | 8792789178.88 | ok |
| raw.calendar_dates: rows | 4,748 | 4,748 | ok |
| raw.model_player_features: rows | 118,988 | 118,988 | ok |
| raw.model_market_predictions: rows | 44,946 | 44,946 | ok |
| raw.model_game_predictions: rows | 557 | 557 | ok |
| raw.odds_quotes: rows | 4,770 | 4,770 | ok |
| raw.odds_quotes: total line | 151899.0 | 151899.0 | ok |
| raw.board_picks: rows | 4,456 | 4,456 | ok |
| raw.board_picks: total edge | 241.8371 | 241.8371 | ok |
| raw.ev_quotes: rows | 632 | 632 | ok |
| raw.ev_quotes: total price | -67163.0 | -67163.0 | ok |

## Live stream parts to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.stream_bluesky_nfl: rows skipped by the load in the 1,976 parts (1,563,602 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_quotes: rows skipped by the load in the 2,008 parts (269,928,540 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_market_details: rows skipped by the load in the 2,781 parts (2,014,649 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_trades: rows skipped by the load in the 1,954 parts (140,050,559 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_bluesky_feed_hourly: rows skipped by the load in the 1 parts (0 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_kalshi_trades_history: rows skipped by the load in the 334 parts (49,276,356 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_polymarket_trades: rows skipped by the load in the 802 parts (3,288,026 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_polymarket_fills: rows skipped by the load in the 799 parts (8,777,519 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_polymarket_events: rows skipped by the load in the 809 parts (407,071 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_polymarket_markets: rows skipped by the load in the 814 parts (14,116,766 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_polymarket_books: rows skipped by the load in the 806 parts (11,830,874 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |
| raw.stream_gdelt_nfl: rows skipped by the load in the 630,113 parts (4,037,725,146 rows) loaded since 2026-12-04 19:45 UTC | 0 | 0 | ok |

## Two feeds of one network: firehose against Jetstream

| Check | Expected | Actual | Result |
|---|---|---|---|
| Bluesky posts, likes and reposts: full firehose = Jetstream, hour by hour |  |  | skipped: no hour was received whole by both feeds yet |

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
| mart.fact_ev_quote: one row per board_id x book x gsis_id x family x line x side | 0 | 0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: rows | 3112243.0 | 3112243.0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: total volume | 8792789178.88 | 8792789178.88 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 213073.0 | 213073.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total receiving_yards | 1572314.0 | 1572314.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 213073.0 | 213073.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total rushing_yards | 737264.0 | 737264.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: rows | 50664.0 | 50664.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: total threshold | 2409167.0 | 2409167.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: rows | 3300.0 | 3300.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: total total_points | 147180.0 | 147180.0 | ok |
| mart.fact_ev_quote keeps every row of raw.ev_quotes: rows | 632.0 | 632.0 | ok |
| mart.fact_ev_quote keeps every row of raw.ev_quotes: total price | -67163.0 | -67163.0 | ok |
| dim_player: one current version per player | 10,266 | 10,266 | ok |
| dim_player: every roster week falls inside exactly one version | 530,324 | 530,324 | ok |
| dim_player: a version's team matches the roster for every week it covers | 0 | 0 | ok |
| fact_player_game: share of stat lines with no roster version (limit 0.5%) | <= 0.005 | 0.0 | ok |
| fact_player_game: every row has a team and an opponent in dim_team | 0 | 0 | ok |
| fact_market_snapshot: no price taken after kickoff | 0 | 0 | ok |

## SQL against the pandas pipeline

| Check | Expected | Actual | Result |
|---|---|---|---|
| every market in the pandas Gold table is in fact_market_snapshot | 44,946 | 44,946 | ok |
| pre-kickoff snapshot: largest relative difference in market_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_bid | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_ask | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in spread | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in volume_pre_kickoff | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in snapshot_age_min | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in model_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: markets whose liquid flag differs | 0 | 0 | ok |
| Brier score, model, game_winner, liquid markets | 0.218994 | 0.218994 | ok |
| Brier score, market, game_winner, liquid markets | 0.211836 | 0.211836 | ok |
| Brier score, model, rec_yds, liquid markets | 0.180145 | 0.180145 | ok |
| Brier score, market, rec_yds, liquid markets | 0.173348 | 0.173348 | ok |
| Brier score, model, rush_yds, liquid markets | 0.18524 | 0.18524 | ok |
| Brier score, market, rush_yds, liquid markets | 0.171669 | 0.171669 | ok |
| player versions identical to pandas for the 10,079 players never listed twice in one week | 29,438 | 29,438 | ok |
| schedule flags: every Python game is in dim_game | 3,300 | 3,300 | ok |
| schedule flags: games where SQL bye_diff differs from Python | 0 | 0 | ok |
| schedule flags: games where SQL west_to_east_early differs from Python | 0 | 0 | ok |
| schedule flags: games where SQL new_hc differs from Python | 0 | 0 | ok |
| kickoff weather: every forecast row joins a game | 2,455 | 2,455 | ok |

Note: 187 players have a week on two teams; pandas resolved those by file order, SQL by a fixed rule, so they are compared separately.

