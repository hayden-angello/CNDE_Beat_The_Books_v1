-- When a forecaster says 30%, does it happen 30% of the time?
-- One row per market family, forecaster and tenth of the probability scale.
-- A calibrated forecaster has avg_predicted equal to observed_rate in every bucket.
WITH forecasts AS (
    SELECT family, 'Kalshi' AS forecaster, market_prob AS predicted, outcome
    FROM mart.fact_market_snapshot WHERE liquid AND model_prob IS NOT NULL
    UNION ALL
    SELECT family, 'Model', model_prob, outcome
    FROM mart.fact_market_snapshot WHERE liquid AND model_prob IS NOT NULL
)
SELECT family, forecaster,
       LEAST(FLOOR(predicted * 10) + 1, 10) AS bucket,
       COUNT(*) AS markets,
       AVG(predicted) AS avg_predicted,
       AVG(outcome) AS observed_rate,
       AVG(outcome) - AVG(predicted) AS gap
FROM forecasts
GROUP BY family, forecaster, LEAST(FLOOR(predicted * 10) + 1, 10)
ORDER BY family, forecaster, bucket;
