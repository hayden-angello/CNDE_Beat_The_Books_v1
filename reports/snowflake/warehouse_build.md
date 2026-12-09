# Warehouse build

Target: snowflake. Every step replaces its table, so running the build again gives the same result.

## RAW: stage files loaded as they are

| Table | Rows in stage file | Rows loaded |
|---|---|---|
| raw.board_picks | 4,140 | 4,140 |
| raw.calendar_dates | 4,748 | 4,748 |
| raw.kalshi_candles | 3,100,188 | 3,100,188 |
| raw.kalshi_markets | 50,472 | 50,472 |
| raw.kickoff_weather | 2,451 | 2,451 |
| raw.model_game_features | 3,300 | 3,300 |
| raw.model_game_predictions | 557 | 557 |
| raw.model_market_predictions | 44,769 | 44,769 |
| raw.model_player_features | 118,955 | 118,955 |
| raw.nfl_games | 3,300 | 3,300 |
| raw.nfl_injuries | 64,970 | 64,970 |
| raw.nfl_player_stats | 213,005 | 213,005 |
| raw.nfl_rosters_weekly | 529,797 | 529,797 |
| raw.nfl_stadiums | 47 | 47 |
| raw.odds_quotes | 4,452 | 4,452 |
| raw.stream_bluesky_nfl | 5,498,123 | 5,498,123 |
| raw.stream_kalshi_quotes | 320,583,913 | 320,583,913 |
| raw.stream_kalshi_trades | 95,020,099 | 95,020,099 |
| raw.stream_kalshi_market_details | 1,410,409 | 1,410,409 |

## Staging and marts

| SQL file | Object | Rows | Seconds |
|---|---|---|---|
| staging/01_staging.sql | stg.roster_week | view | 1.22 |
| staging/01_staging.sql | stg.kalshi_candles | view | 1.22 |
| staging/01_staging.sql | stg.player_game_status | view | 1.22 |
| staging/02_stream.sql | stg.bluesky_nfl_posts | view | 0.59 |
| staging/02_stream.sql | stg.kalshi_live_quotes | view | 0.59 |
| staging/03_stream_trades.sql | stg.kalshi_trades | view | 0.38 |
| staging/04_kalshi_live_markets.sql | stg.kalshi_live_markets | view | 0.34 |
| mart/01_dim_team.sql | mart.dim_team | 35 | 0.83 |
| mart/02_dim_date.sql | mart.dim_date | 4,748 | 0.83 |
| mart/03_dim_game.sql | mart.dim_game | 3,300 | 2.79 |
| mart/04_dim_player.sql | mart.dim_player | 30,254 | 1.77 |
| mart/05_dim_market.sql | mart.dim_market | 50,472 | 1.92 |
| mart/05b_dim_market_live.sql | mart.dim_market_live | 13,893 | 3.08 |
| mart/06_dim_book.sql | mart.dim_book | 4 | 0.92 |
| mart/10_fact_player_game.sql | mart.fact_player_game | 213,005 | 1.73 |
| mart/11_fact_market_price.sql | mart.fact_market_price | 3,100,188 | 2.76 |
| mart/12_fact_market_snapshot.sql | mart.fact_market_snapshot | 44,769 | 1.63 |
| mart/13_fact_prop_quote.sql | mart.fact_prop_quote | 4,452 | 1.84 |
| mart/14_fact_pick.sql | mart.fact_pick | 4,140 | 1.97 |
| mart/15_fact_team_mention.sql | skipped: raw.bluesky_team_mentions not collected yet | | |
| mart/16_fact_team_buzz.sql | mart.fact_team_buzz | 56,580 | 2.77 |
| mart/17_fact_live_quote.sql | mart.fact_live_quote | 320,583,913 | 205.39 |
| mart/18_fact_kickoff_weather.sql | mart.fact_kickoff_weather | 2,451 | 3.26 |
