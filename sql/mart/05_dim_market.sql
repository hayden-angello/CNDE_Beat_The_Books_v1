-- dim_market: one row per Kalshi market (a yes/no contract on one game or one player threshold).
-- opened_before_kickoff matters because Kalshi adds ladder rungs during games; anything built
-- from the set of rungs listed for a player must use only the ones that existed before kickoff.
-- These are the markets the hourly backfill lists (3 series); 05b_dim_market_live.sql adds the ones only
-- the live capture has seen, with source = 'live_capture'.
CREATE OR REPLACE TABLE mart.dim_market AS
SELECT ROW_NUMBER() OVER (ORDER BY m.ticker) AS market_key,
       m.ticker, m.event_ticker, m.series, m.family, m.tier,
       m.threshold, m.strike_type,
       g.game_key, m.game_id,
       m.gsis_id, m.player_name, m.side_team, m.match_method,
       m.open_time AS open_utc, m.close_time AS close_utc,
       m.open_time < g.kickoff_utc AS opened_before_kickoff,
       m.result, m.outcome, m.volume_fp AS lifetime_volume,
       -- cast: Snowflake would size a bare literal to VARCHAR(8), and 05b inserts 'live_capture'
       CAST('backfill' AS VARCHAR) AS source
FROM raw.kalshi_markets m
LEFT JOIN mart.dim_game g ON g.game_id = m.game_id;
