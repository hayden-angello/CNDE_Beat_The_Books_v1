-- Who prices each market better: Kalshi, the current model or the checkpoint model?
-- One row per market family and season, plus one row per family for all seasons.
-- Brier score is the mean squared gap between a probability and what happened; lower is better.
-- Only liquid pre-kickoff prices count, so the market is judged on prices someone could trade.
SELECT s.family,
       s.season,
       COUNT(*) AS markets,
       COUNT(DISTINCT s.game_key) AS games,
       AVG(s.brier_market) AS brier_kalshi,
       AVG(s.brier_model) AS brier_model,
       AVG(s.brier_baseline) AS brier_checkpoint,
       AVG(s.brier_model) - AVG(s.brier_market) AS model_minus_kalshi,
       AVG(s.outcome) AS yes_rate
FROM mart.fact_market_snapshot s
WHERE s.liquid AND s.model_prob IS NOT NULL AND s.baseline_prob IS NOT NULL
GROUP BY GROUPING SETS ((s.family, s.season), (s.family))
ORDER BY s.family, s.season NULLS FIRST;
