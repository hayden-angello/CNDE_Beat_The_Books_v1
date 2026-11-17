-- How much sharper does the market get as kickoff approaches?
-- One row per market family and horizon (hours before kickoff). For each market the query takes
-- the last hourly candle at or before each horizon, keeps quotes that are liquid and fresh, and
-- then keeps only markets that have such a quote at every horizon, so every row scores the same
-- markets. This scans all 2.5M candles once; the window does the "as of" lookup.
WITH horizons AS (
    SELECT 72 AS hours_before UNION ALL SELECT 24 UNION ALL SELECT 6 UNION ALL SELECT 1
),
as_of AS (
    SELECT h.hours_before, p.market_key, p.mid, p.spread, p.yes_bid, p.yes_ask,
           p.minutes_to_kickoff - h.hours_before * 60 AS quote_age_min
    FROM mart.fact_market_price p
    JOIN horizons h ON p.minutes_to_kickoff >= h.hours_before * 60
    QUALIFY ROW_NUMBER() OVER (PARTITION BY h.hours_before, p.market_key ORDER BY p.period_end_utc DESC) = 1
),
tradable AS (
    SELECT a.*
    FROM as_of a
    WHERE a.spread <= 0.10 AND a.yes_bid > 0 AND a.yes_ask < 1 AND a.quote_age_min <= 120
    QUALIFY COUNT(*) OVER (PARTITION BY a.market_key) = (SELECT COUNT(*) FROM horizons)
)
SELECT m.family, t.hours_before,
       COUNT(*) AS markets,
       AVG(SQUARE(t.mid - m.outcome)) AS brier_kalshi,
       AVG(t.spread) AS avg_spread
FROM tradable t
JOIN mart.dim_market m ON m.market_key = t.market_key
WHERE m.outcome IS NOT NULL
GROUP BY m.family, t.hours_before
ORDER BY m.family, t.hours_before DESC;
