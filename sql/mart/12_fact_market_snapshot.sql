-- fact_market_snapshot: the comparison table. One row per settled market at its last price
-- before kickoff, beside the model's probability for the same event and what happened.
-- Grain: market. This is the SQL build of the Python pipeline's Gold table, and the checks
-- compare the two row for row.
--
-- The price: the last hourly candle that closes at or before kickoff. Candles close on the hour
-- and kickoffs fall at :00 to :25, so it is 0 to 60 minutes old: after inactives are announced,
-- before any play. A price counts as liquid when both sides are quoted, the spread is at most
-- 10 cents and the quote is under two hours old.
CREATE OR REPLACE TABLE mart.fact_market_snapshot AS
WITH before_kickoff AS (
    SELECT p.*,
           SUM(p.volume) OVER (PARTITION BY p.market_key) AS volume_pre_kickoff
    FROM mart.fact_market_price p
    WHERE p.minutes_to_kickoff >= 0
),
last_quote AS (
    SELECT *
    FROM before_kickoff
    QUALIFY ROW_NUMBER() OVER (PARTITION BY market_key ORDER BY period_end_utc DESC) = 1
)
SELECT q.market_key, m.game_key,
       COALESCE(pl.player_key, -1) AS player_key,
       g.date_key,
       m.ticker, m.family, m.threshold, g.season, g.week,
       q.period_end_utc AS snapshot_utc,
       q.minutes_to_kickoff AS snapshot_age_min,
       q.mid AS market_prob, q.yes_bid, q.yes_ask, q.spread,
       q.volume_pre_kickoff,
       (q.spread <= 0.10 AND q.yes_bid > 0 AND q.yes_ask < 1 AND q.minutes_to_kickoff <= 120) AS liquid,
       pr.model_prob, pr.baseline_prob, pr.vegas_prob, pr.model_mean_yards, pr.actual_yards,
       m.outcome,
       pr.model_prob - q.mid AS edge,
       SQUARE(pr.model_prob - m.outcome) AS brier_model,
       SQUARE(q.mid - m.outcome) AS brier_market,
       SQUARE(pr.baseline_prob - m.outcome) AS brier_baseline
FROM last_quote q
JOIN mart.dim_market m ON m.market_key = q.market_key
JOIN mart.dim_game g ON g.game_key = m.game_key
LEFT JOIN raw.model_market_predictions pr ON pr.ticker = m.ticker
LEFT JOIN mart.dim_player pl
       ON pl.gsis_id = m.gsis_id
      AND g.season * 100 + g.week >= pl.valid_from
      AND g.season * 100 + g.week < pl.valid_to
WHERE m.outcome IS NOT NULL;
