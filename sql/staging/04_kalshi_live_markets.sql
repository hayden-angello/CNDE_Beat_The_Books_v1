-- requires: raw.stream_kalshi_market_details
-- Every Kalshi market the live quote capture has seen, latest details first (stream/kalshi.py writes a
-- market's details the first time it is quoted and once an hour after that). In its own file so the other
-- streams' views still build where this stream has not been loaded.
--
-- The event code names the game: 'KXNFLSPREAD-26DEC06NYJMIA' is 6 Dec 2026, NYJ at MIA. It is split into
-- a date_key (YYYYMMDD, the local game day, as in dim_game) and the two teams in Kalshi's spelling.
CREATE OR REPLACE VIEW stg.kalshi_live_markets AS
SELECT ticker, event_ticker, series, title, subtitle,
       floor_strike AS threshold, strike_type,
       open_utc, close_utc, status,
       NULLIF(result, '') AS result,
       volume AS lifetime_volume,
       received_utc AS details_received_utc,
       (2000 + TRY_CAST(SUBSTR(SPLIT_PART(event_ticker, '-', 2), 1, 2) AS INT)) * 10000
         + CASE SUBSTR(SPLIT_PART(event_ticker, '-', 2), 3, 3)
             WHEN 'JAN' THEN 1 WHEN 'FEB' THEN 2 WHEN 'MAR' THEN 3 WHEN 'APR' THEN 4
             WHEN 'MAY' THEN 5 WHEN 'JUN' THEN 6 WHEN 'JUL' THEN 7 WHEN 'AUG' THEN 8
             WHEN 'SEP' THEN 9 WHEN 'OCT' THEN 10 WHEN 'NOV' THEN 11 WHEN 'DEC' THEN 12 END * 100
         + TRY_CAST(SUBSTR(SPLIT_PART(event_ticker, '-', 2), 6, 2) AS INT) AS event_date_key,
       SUBSTR(SPLIT_PART(event_ticker, '-', 2), 8) AS event_teams
FROM raw.stream_kalshi_market_details
WHERE ticker IS NOT NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY received_utc DESC) = 1;
