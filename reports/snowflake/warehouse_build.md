# Warehouse build

Target: snowflake. Every step replaces its table, so running the build again gives the same result.

## RAW: stage files loaded as they are

| Table | Rows in stage file | Rows loaded |
|---|---|---|
| raw.board_picks | 1,546 | 1,546 |
| raw.calendar_dates | 4,748 | 4,748 |
| raw.kalshi_candles | 2,931,776 | 2,931,776 |
| raw.kalshi_markets | 47,691 | 47,691 |
| raw.model_game_predictions | 557 | 557 |
| raw.model_market_predictions | 42,306 | 42,306 |
| raw.model_player_features | 118,364 | 118,364 |
| raw.nfl_games | 3,300 | 3,300 |
| raw.nfl_injuries | 64,622 | 64,622 |
| raw.nfl_player_stats | 212,065 | 212,065 |
| raw.nfl_rosters_weekly | 527,513 | 527,513 |
| raw.odds_quotes | 2,499 | 2,499 |
| raw.stream_bluesky_nfl | 3,461,920 | 3,461,920 |
| raw.stream_kalshi_quotes | 117,681,036 | 117,681,036 |

## Staging and marts

| SQL file | Object | Rows | Seconds |
|---|---|---|---|
| staging/01_staging.sql | stg.roster_week | view | 1.6 |
| staging/01_staging.sql | stg.kalshi_candles | view | 1.6 |
| staging/01_staging.sql | stg.player_game_status | view | 1.6 |
| staging/02_stream.sql | stg.bluesky_nfl_posts | view | 0.65 |
| staging/02_stream.sql | stg.kalshi_live_quotes | view | 0.65 |
| mart/01_dim_team.sql | mart.dim_team | 35 | 1.32 |
| mart/02_dim_date.sql | mart.dim_date | 4,748 | 0.98 |
| mart/03_dim_game.sql | mart.dim_game | 3,300 | 0.98 |
| mart/04_dim_player.sql | mart.dim_player | 30,196 | 1.85 |
| mart/05_dim_market.sql | mart.dim_market | 47,691 | 1.31 |
| mart/06_dim_book.sql | mart.dim_book | 4 | 0.67 |
| mart/10_fact_player_game.sql | mart.fact_player_game | 212,065 | 1.95 |
| mart/11_fact_market_price.sql | mart.fact_market_price | 2,931,776 | 2.51 |
| mart/12_fact_market_snapshot.sql | mart.fact_market_snapshot | 42,306 | 1.47 |
| mart/13_fact_prop_quote.sql | mart.fact_prop_quote | 2,479 | 1.01 |
| mart/14_fact_pick.sql | mart.fact_pick | 1,546 | 1.81 |
| mart/15_fact_team_mention.sql | skipped: raw.bluesky_team_mentions not collected yet | | |
| mart/16_fact_team_buzz.sql | mart.fact_team_buzz | 36,034 | 2.15 |
| mart/17_fact_live_quote.sql | mart.fact_live_quote | 117,681,036 | 63.56 |
