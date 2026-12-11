# Warehouse build

Target: snowflake. Every step replaces its table, so running the build again gives the same result.

## RAW: stage files loaded as they are

| Table | Rows in stage file | Rows loaded |
|---|---|---|
| raw.board_picks | 4,456 | 4,456 |
| raw.calendar_dates | 4,748 | 4,748 |
| raw.ev_quotes | 632 | 632 |
| raw.kalshi_candles | 3,112,243 | 3,112,243 |
| raw.kalshi_markets | 50,664 | 50,664 |
| raw.kickoff_weather | 2,455 | 2,455 |
| raw.model_game_features | 3,300 | 3,300 |
| raw.model_game_predictions | 557 | 557 |
| raw.model_market_predictions | 44,946 | 44,946 |
| raw.model_player_features | 118,988 | 118,988 |
| raw.nfl_depth_charts | 507,457 | 507,457 |
| raw.nfl_ep_weekly | 63,806 | 63,806 |
| raw.nfl_game_qbs | 3,300 | 3,300 |
| raw.nfl_games | 3,300 | 3,300 |
| raw.nfl_injuries | 65,275 | 65,275 |
| raw.nfl_pbp | 402,617 | 402,617 |
| raw.nfl_player_stats | 213,073 | 213,073 |
| raw.nfl_rosters_weekly | 532,244 | 532,244 |
| raw.nfl_snap_counts | 295,060 | 295,060 |
| raw.nfl_stadiums | 47 | 47 |
| raw.nfl_stats_player | 213,323 | 213,323 |
| raw.odds_quotes | 4,770 | 4,770 |
| raw.stream_bluesky_nfl | 6,230,589 | 6,230,589 |
| raw.stream_kalshi_quotes | 451,830,902 | 451,830,902 |
| raw.stream_kalshi_trades | 156,601,590 | 156,601,590 |
| raw.stream_kalshi_market_details | 2,014,649 | 2,014,649 |

## Staging and marts

| SQL file | Object | Rows | Seconds |
|---|---|---|---|
| staging/01_staging.sql | stg.roster_week | view | 1.21 |
| staging/01_staging.sql | stg.kalshi_candles | view | 1.21 |
| staging/01_staging.sql | stg.player_game_status | view | 1.21 |
| staging/02_stream.sql | stg.bluesky_nfl_posts | view | 2.02 |
| staging/02_stream.sql | stg.kalshi_live_quotes | view | 2.02 |
| staging/03_stream_trades.sql | stg.kalshi_trades | view | 0.36 |
| staging/04_kalshi_live_markets.sql | stg.kalshi_live_markets | view | 0.64 |
| mart/01_dim_team.sql | mart.dim_team | 35 | 1.04 |
| mart/02_dim_date.sql | mart.dim_date | 4,748 | 0.78 |
| mart/03_dim_game.sql | mart.dim_game | 3,300 | 4.96 |
| mart/04_dim_player.sql | mart.dim_player | 30,295 | 1.28 |
| mart/05_dim_market.sql | mart.dim_market | 50,664 | 1.25 |
| mart/05b_dim_market_live.sql | mart.dim_market_live | 22,459 | 2.73 |
| mart/06_dim_book.sql | mart.dim_book | 4 | 3.04 |
| mart/10_fact_player_game.sql | mart.fact_player_game | 213,073 | 2.91 |
| mart/11_fact_market_price.sql | mart.fact_market_price | 3,112,243 | 4.39 |
| mart/12_fact_market_snapshot.sql | mart.fact_market_snapshot | 44,946 | 1.88 |
| mart/13_fact_prop_quote.sql | mart.fact_prop_quote | 4,770 | 1.04 |
| mart/14_fact_pick.sql | mart.fact_pick | 4,456 | 3.69 |
| mart/15_fact_team_mention.sql | skipped: raw.bluesky_team_mentions not collected yet | | |
| mart/16_fact_team_buzz.sql | mart.fact_team_buzz | 64,867 | 3.06 |
| mart/17_fact_live_quote.sql | mart.fact_live_quote | 451,830,902 | 328.96 |
| mart/18_fact_kickoff_weather.sql | mart.fact_kickoff_weather | 2,455 | 1.81 |
| mart/19_fact_ev_quote.sql | mart.fact_ev_quote | 632 | 1.75 |
