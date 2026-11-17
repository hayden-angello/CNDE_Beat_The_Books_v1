-- fact_market_price: one row per Kalshi market per hourly candle. The largest table (2.5M rows).
-- Grain: market x hour. minutes_to_kickoff is positive before the game and negative once it starts,
-- which is what every "price as of" question filters on.
CREATE OR REPLACE TABLE mart.fact_market_price AS
SELECT m.market_key, m.game_key,
       c.period_end_utc,
       YEAR(c.period_end_utc) * 10000 + MONTH(c.period_end_utc) * 100 + DAY(c.period_end_utc) AS date_key,
       c.yes_bid, c.yes_ask, c.mid, c.spread, c.price_close, c.volume, c.open_interest,
       DATEDIFF('second', c.period_end_utc, g.kickoff_utc) / 60.0 AS minutes_to_kickoff
FROM stg.kalshi_candles c
JOIN mart.dim_market m ON m.ticker = c.ticker
LEFT JOIN mart.dim_game g ON g.game_key = m.game_key;
