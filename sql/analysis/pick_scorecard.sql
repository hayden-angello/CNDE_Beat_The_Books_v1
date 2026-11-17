-- requires: raw.board_picks, raw.odds_quotes
-- How have the board's paper picks done? One row per kind of pick.
-- Only the best-priced contract per player, market and side on each board counts as a pick,
-- and only picks with a positive edge. Hit rate is read against the break-even of the prices
-- taken: a 55% hit rate loses money if the prices needed 58%.
WITH picks AS (
    SELECT *
    FROM mart.fact_pick
    WHERE edge > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY board_id, gsis_id, family, side ORDER BY edge DESC) = 1
)
SELECT IFF(is_unflagged, 'Unflagged under', 'Flagged: ' || side) AS pick_type,
       COUNT(*) AS picks,
       COUNT_IF(is_tracked) AS tracked,
       COUNT_IF(result = 'open') AS still_open,
       COUNT_IF(result = 'won') AS won,
       COUNT_IF(result = 'lost') AS lost,
       COUNT_IF(result IN ('push', 'void')) AS push_or_void,
       DIV0(COUNT_IF(result = 'won'), COUNT_IF(result IN ('won', 'lost'))) AS hit_rate,
       AVG(IFF(result IN ('won', 'lost'), breakeven, NULL)) AS breakeven_needed,
       SUM(profit_units) AS profit_units,
       DIV0(SUM(profit_units), COUNT_IF(result IN ('won', 'lost'))) AS roi,
       AVG(clv) AS avg_clv,
       COUNT(clv) AS picks_with_closing_price,
       AVG(line_move_toward_pick) AS avg_line_move_toward_pick,
       COUNT_IF(line_move_toward_pick > 0) AS lines_moved_toward,
       COUNT_IF(line_move_toward_pick < 0) AS lines_moved_against
FROM picks
GROUP BY IFF(is_unflagged, 'Unflagged under', 'Flagged: ' || side)
ORDER BY pick_type;
