-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- fact_live_quote: every Kalshi quote the capture service saw. Grain: market x poll (15 seconds).
-- This is the high-frequency version of fact_market_price (hourly candles). market_key is -1 for
-- a market the hourly backfill has not listed yet; the ticker always identifies it.
CREATE OR REPLACE TABLE mart.fact_live_quote AS
SELECT COALESCE(m.market_key, -1) AS market_key,
       m.game_key,
       q.ticker, q.series, q.received_utc,
       YEAR(q.received_utc) * 10000 + MONTH(q.received_utc) * 100 + DAY(q.received_utc) AS date_key,
       q.yes_bid, q.yes_ask, q.mid, q.spread, q.yes_bid_size, q.yes_ask_size, q.last_price,
       q.volume, q.open_interest,
       -- contracts traded since this market's previous poll
       q.volume - LAG(q.volume) OVER (PARTITION BY q.ticker ORDER BY q.received_utc) AS volume_change,
       q.mid - LAG(q.mid) OVER (PARTITION BY q.ticker ORDER BY q.received_utc) AS mid_change,
       DATEDIFF('second', q.received_utc, g.kickoff_utc) / 60.0 AS minutes_to_kickoff
FROM stg.kalshi_live_quotes q
LEFT JOIN mart.dim_market m ON m.ticker = q.ticker
LEFT JOIN mart.dim_game g ON g.game_key = m.game_key;
