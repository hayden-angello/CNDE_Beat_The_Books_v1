-- How have the +EV sides done? Every +EV side from the last +EV board made before its game's kickoff, counted
-- once, by tier: high priority (the model agrees) or +EV only. Won and lost against the average break-even, and
-- profit in units at the price on the board. Pushes and voids are not counted.
-- requires: raw.ev_quotes
WITH last_board AS (
    SELECT e.*, ROW_NUMBER() OVER (PARTITION BY e.book, e.gsis_id, e.family, e.line, e.side
                                   ORDER BY e.priced_utc DESC) AS newest
    FROM mart.fact_ev_quote e
    JOIN mart.dim_game g ON g.game_key = e.game_key
    WHERE e.is_plus_ev AND e.priced_utc < g.kickoff_utc
)
SELECT IFF(is_high_priority, 'High priority (model agrees)', '+EV only') AS tier,
       COUNT(*) AS sides,
       COUNT_IF(result IN ('won', 'lost')) AS graded,
       COUNT_IF(result = 'won') AS won,
       COUNT_IF(result = 'lost') AS lost,
       COUNT_IF(result = 'won') / NULLIF(COUNT_IF(result IN ('won', 'lost')), 0) AS hit_rate,
       AVG(IFF(result IN ('won', 'lost'), breakeven, NULL)) AS avg_breakeven,
       AVG(ev_pct) AS avg_ev_pct,
       SUM(IFF(result IN ('won', 'lost'), profit_units, 0)) AS units
FROM last_board
WHERE newest = 1
GROUP BY 1
ORDER BY 1
