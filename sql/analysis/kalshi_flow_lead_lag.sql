-- requires: raw.stream_kalshi_trades
-- Does order flow move ahead of the Kalshi price, or follow it? One row per game phase (before kickoff,
-- during the game) and lag. Every NFL market with a known game is cut into 5-minute windows counted from
-- kickoff, from 24 hours before to 4 hours after. A window's net flow is the contracts takers bought on yes
-- minus those bought on no; its price move is the change in the last traded yes price since the window
-- before (both windows must have trades). Lag k sets a window's net flow beside the price move k windows
-- later: k = 0 is the same 5 minutes, k = +1 the next (flow ahead of price), k = -1 the one before (flow
-- following price). same_direction_share is the share of moved_pairs (both the flow and the price moved)
-- where the price moved the way the flow pushed: 0.5 is no relation.
WITH trades AS (
    SELECT t.ticker, t.trade_id, t.created_utc, t.yes_price,
           IFF(t.taker_side = 'yes', t.contracts, -t.contracts) AS signed_contracts,
           CAST(FLOOR(DATEDIFF('second', g.kickoff_utc, t.created_utc) / 300.0) AS INT) AS window_no
    FROM stg.kalshi_trades t
    JOIN mart.dim_market m ON m.ticker = t.ticker
    JOIN mart.dim_game g ON g.game_key = m.game_key
    WHERE t.is_nfl
      AND DATEDIFF('second', g.kickoff_utc, t.created_utc) BETWEEN -24 * 3600 AND 4 * 3600 - 1
),
flow AS (
    SELECT ticker, window_no, SUM(signed_contracts) AS net_flow
    FROM trades
    GROUP BY ticker, window_no
),
closing AS (
    SELECT ticker, window_no, yes_price AS close_price
    FROM trades
    QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker, window_no ORDER BY created_utc DESC, trade_id DESC) = 1
),
moves AS (
    SELECT ticker, window_no,
           close_price - LAG(close_price) OVER (PARTITION BY ticker ORDER BY window_no) AS price_move,
           window_no - LAG(window_no) OVER (PARTITION BY ticker ORDER BY window_no) AS windows_since_last
    FROM closing
),
lags AS (
    SELECT -3 AS lag UNION ALL SELECT -2 UNION ALL SELECT -1 UNION ALL SELECT 0
    UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
)
SELECT CASE WHEN f.window_no < 0 THEN 'before kickoff' ELSE 'during the game' END AS phase,
       l.lag,
       COUNT(*) AS window_pairs,
       COUNT(DISTINCT f.ticker) AS markets,
       SUM(CASE WHEN f.net_flow * m.price_move <> 0 THEN 1 ELSE 0 END) AS moved_pairs,
       CORR(f.net_flow, m.price_move) AS correlation,
       SUM(CASE WHEN f.net_flow * m.price_move > 0 THEN 1 ELSE 0 END) * 1.0
         / NULLIF(SUM(CASE WHEN f.net_flow * m.price_move <> 0 THEN 1 ELSE 0 END), 0) AS same_direction_share
FROM flow f
CROSS JOIN lags l
JOIN moves m ON m.ticker = f.ticker AND m.window_no = f.window_no + l.lag AND m.windows_since_last = 1
GROUP BY 1, 2
ORDER BY 1, 2;
