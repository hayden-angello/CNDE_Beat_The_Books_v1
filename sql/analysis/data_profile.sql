-- How big is each table, and what span does it cover? One row per warehouse table.
-- The app's pipeline page and the EDA report read this.
SELECT 'fact_market_price' AS table_name, 'Kalshi market x hour' AS grain, COUNT(*) AS row_count,
       MIN(period_end_utc) AS first_at, MAX(period_end_utc) AS last_at FROM mart.fact_market_price
UNION ALL
SELECT 'fact_market_snapshot', 'Kalshi market at kickoff', COUNT(*), MIN(snapshot_utc), MAX(snapshot_utc)
FROM mart.fact_market_snapshot
UNION ALL
SELECT 'fact_player_game', 'player x game', COUNT(*), MIN(g.kickoff_utc), MAX(g.kickoff_utc)
FROM mart.fact_player_game f JOIN mart.dim_game g ON g.game_key = f.game_key
UNION ALL
SELECT 'dim_market', 'Kalshi market', COUNT(*), MIN(open_utc), MAX(close_utc) FROM mart.dim_market
UNION ALL
SELECT 'dim_player', 'player version (type 2)', COUNT(*), NULL, NULL FROM mart.dim_player
UNION ALL
SELECT 'dim_game', 'game', COUNT(*), MIN(kickoff_utc), MAX(kickoff_utc) FROM mart.dim_game
UNION ALL
SELECT 'fact_kickoff_weather', 'game kickoff forecast', COUNT(*), MIN(g.kickoff_utc), MAX(g.kickoff_utc)
FROM mart.fact_kickoff_weather w
JOIN mart.dim_game g ON g.game_key = w.game_key
UNION ALL
SELECT 'dim_team', 'team', COUNT(*), NULL, NULL FROM mart.dim_team
UNION ALL
SELECT 'dim_date', 'day', COUNT(*), NULL, NULL FROM mart.dim_date
ORDER BY row_count DESC;
