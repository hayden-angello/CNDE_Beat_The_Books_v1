# Warehouse build

Target: duckdb. Every step replaces its table, so running the build again gives the same result.

## RAW: stage files loaded as they are

| Table | Rows in stage file | Rows loaded |
|---|---|---|
| raw.board_picks | 781 | 781 |
| raw.calendar_dates | 4,748 | 4,748 |
| raw.kalshi_candles | 2,474,065 | 2,474,065 |
| raw.kalshi_markets | 41,361 | 41,361 |
| raw.model_game_predictions | 557 | 557 |
| raw.model_market_predictions | 35,259 | 35,259 |
| raw.model_player_features | 117,219 | 117,219 |
| raw.nfl_games | 3,300 | 3,300 |
| raw.nfl_injuries | 63,956 | 63,956 |
| raw.nfl_player_stats | 209,998 | 209,998 |
| raw.nfl_rosters_weekly | 522,805 | 522,805 |
| raw.odds_quotes | 948 | 948 |

## Staging and marts

| SQL file | Object | Rows | Seconds |
|---|---|---|---|
| staging/01_staging.sql | stg.roster_week | view | 0.01 |
| staging/01_staging.sql | stg.kalshi_candles | view | 0.01 |
| staging/01_staging.sql | stg.player_game_status | view | 0.01 |
| mart/01_dim_team.sql | mart.dim_team | 35 | 0.01 |
| mart/02_dim_date.sql | mart.dim_date | 4,748 | 0.01 |
| mart/03_dim_game.sql | mart.dim_game | 3,300 | 0.01 |
| mart/04_dim_player.sql | mart.dim_player | 30,122 | 0.45 |
| mart/05_dim_market.sql | mart.dim_market | 41,361 | 0.19 |
| mart/06_dim_book.sql | mart.dim_book | 4 | 0.0 |
| mart/10_fact_player_game.sql | mart.fact_player_game | 209,998 | 0.17 |
| mart/11_fact_market_price.sql | mart.fact_market_price | 2,474,065 | 0.57 |
| mart/12_fact_market_snapshot.sql | mart.fact_market_snapshot | 35,259 | 0.37 |
| mart/13_fact_prop_quote.sql | mart.fact_prop_quote | 948 | 0.02 |
| mart/14_fact_pick.sql | mart.fact_pick | 781 | 0.02 |
| mart/15_fact_team_mention.sql | skipped: raw.bluesky_team_mentions not collected yet | | |
