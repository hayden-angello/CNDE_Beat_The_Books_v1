# Reconciliation

Target: snowflake. 60 checks passed, 0 failed, 1 skipped. Each row follows one count or total from where it was collected to where it is served.

## Landed files to stage files

| Check | Expected | Actual | Result |
|---|---|---|---|
| Kalshi hourly candles in 45,858 landed JSON files = rows staged | 2,931,776 | 2,931,776 | ok |
| nflverse games.csv rows from 2015 = rows staged | 3,300 | 3,300 | ok |

## Operational store to the warehouse

| Check | Expected | Actual | Result |
|---|---|---|---|
| operational store: quotes and picks = rows in RAW |  |  | skipped: OLTP_URL is not set on this machine |

## Stage files to RAW

| Check | Expected | Actual | Result |
|---|---|---|---|
| raw.nfl_games: rows | 3,300 | 3,300 | ok |
| raw.nfl_games: total total | 146547.0 | 146547.0 | ok |
| raw.nfl_rosters_weekly: rows | 527,513 | 527,513 | ok |
| raw.nfl_player_stats: rows | 212,065 | 212,065 | ok |
| raw.nfl_player_stats: total receiving_yards | 1565163.0 | 1565163.0 | ok |
| raw.nfl_injuries: rows | 64,622 | 64,622 | ok |
| raw.kalshi_markets: rows | 47,691 | 47,691 | ok |
| raw.kalshi_markets: total threshold | 2265958.5 | 2265958.5 | ok |
| raw.kalshi_candles: rows | 2,931,776 | 2,931,776 | ok |
| raw.kalshi_candles: total volume | 8421994535.75 | 8421994535.75 | ok |
| raw.calendar_dates: rows | 4,748 | 4,748 | ok |
| raw.model_player_features: rows | 118,364 | 118,364 | ok |
| raw.model_market_predictions: rows | 42,306 | 42,306 | ok |
| raw.model_game_predictions: rows | 557 | 557 | ok |
| raw.odds_quotes: rows | 2,499 | 2,499 | ok |
| raw.odds_quotes: total line | 84918.5 | 84918.5 | ok |
| raw.board_picks: rows | 1,546 | 1,546 | ok |
| raw.board_picks: total edge | 32.321 | 32.321 | ok |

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
| mart.fact_market_price keeps every row of raw.kalshi_candles: rows | 2931776.0 | 2931776.0 | ok |
| mart.fact_market_price keeps every row of raw.kalshi_candles: total volume | 8421994535.75 | 8421994535.75 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 212065.0 | 212065.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total receiving_yards | 1565163.0 | 1565163.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: rows | 212065.0 | 212065.0 | ok |
| mart.fact_player_game keeps every row of raw.nfl_player_stats: total rushing_yards | 734081.0 | 734081.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: rows | 47691.0 | 47691.0 | ok |
| mart.dim_market keeps every row of raw.kalshi_markets: total threshold | 2265958.5 | 2265958.5 | ok |
| mart.dim_game keeps every row of raw.nfl_games: rows | 3300.0 | 3300.0 | ok |
| mart.dim_game keeps every row of raw.nfl_games: total total_points | 146547.0 | 146547.0 | ok |
| dim_player: one current version per player | 10,266 | 10,266 | ok |
| dim_player: every roster week falls inside exactly one version | 525,593 | 525,593 | ok |
| dim_player: a version's team matches the roster for every week it covers | 0 | 0 | ok |
| fact_player_game: share of stat lines with no roster version (limit 0.5%) | <= 0.005 | 0.0 | ok |
| fact_player_game: every row has a team and an opponent in dim_team | 0 | 0 | ok |
| fact_market_snapshot: no price taken after kickoff | 0 | 0 | ok |

## SQL against the pandas pipeline

| Check | Expected | Actual | Result |
|---|---|---|---|
| every market in the pandas Gold table is in fact_market_snapshot | 42,306 | 42,306 | ok |
| pre-kickoff snapshot: largest relative difference in market_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_bid | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in yes_ask | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in spread | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in volume_pre_kickoff | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in snapshot_age_min | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: largest relative difference in model_prob | 0.0 | 0.0 | ok |
| pre-kickoff snapshot: markets whose liquid flag differs | 0 | 0 | ok |
| Brier score, model, game_winner, liquid markets | 0.219002 | 0.219002 | ok |
| Brier score, market, game_winner, liquid markets | 0.211509 | 0.211509 | ok |
| Brier score, model, rec_yds, liquid markets | 0.180958 | 0.180958 | ok |
| Brier score, market, rec_yds, liquid markets | 0.173331 | 0.173331 | ok |
| Brier score, model, rush_yds, liquid markets | 0.187273 | 0.187273 | ok |
| Brier score, market, rush_yds, liquid markets | 0.171921 | 0.171921 | ok |
| player versions identical to pandas for the 10,079 players never listed twice in one week | 29,339 | 29,339 | ok |

Note: 187 players have a week on two teams; pandas resolved those by file order, SQL by a fixed rule, so they are compared separately.

