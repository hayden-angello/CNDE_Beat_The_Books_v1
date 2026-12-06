-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- Does Bluesky fan mood lead or lag the Kalshi price? One row per game phase (before kickoff, during the
-- game) and lag. For each team's game-winner market, from 24 hours before kickoff to 4 hours after, in
-- 15-minute windows: the change in the average tone of posts naming the team since the window before (both
-- windows need 5+ scored posts), set beside the team's price move k windows later. k = 0 is the same
-- 15 minutes, k = +1 the next (mood ahead of the price), k = -1 the one before (mood following the price).
-- same_direction_share is the share of moved_pairs (both moved) where they moved the same way: 0.5 is
-- no relation.
WITH price AS (
    SELECT m.side_team AS team_abbr, m.game_key,
           TIME_SLICE(q.received_utc, 15, 'MINUTE') AS window_start_utc,
           MAX_BY(q.mid, q.received_utc) - MIN_BY(q.mid, q.received_utc) AS price_move
    FROM mart.fact_live_quote q
    JOIN mart.dim_market m ON m.market_key = q.market_key
    WHERE m.family = 'game_winner' AND m.side_team IS NOT NULL AND q.mid IS NOT NULL
    GROUP BY m.side_team, m.game_key, TIME_SLICE(q.received_utc, 15, 'MINUTE')
),
windows AS (
    SELECT p.team_abbr, p.game_key, p.price_move, b.avg_sentiment, b.scored_posts,
           CAST(FLOOR(DATEDIFF('minute', g.kickoff_utc, p.window_start_utc) / 15.0) AS INT) AS window_no
    FROM price p
    JOIN mart.dim_game g ON g.game_key = p.game_key
    LEFT JOIN mart.fact_team_buzz b ON b.team_abbr = p.team_abbr AND b.window_start_utc = p.window_start_utc
    WHERE DATEDIFF('minute', g.kickoff_utc, p.window_start_utc) BETWEEN -24 * 60 AND 4 * 60 - 1
),
tone AS (
    SELECT team_abbr, game_key, window_no,
           avg_sentiment - LAG(avg_sentiment) OVER (PARTITION BY team_abbr, game_key ORDER BY window_no)
             AS tone_change,
           window_no - LAG(window_no) OVER (PARTITION BY team_abbr, game_key ORDER BY window_no) AS windows_since_last
    FROM windows
    WHERE scored_posts >= 5
),
lags AS (
    SELECT -2 AS lag UNION ALL SELECT -1 UNION ALL SELECT 0 UNION ALL SELECT 1 UNION ALL SELECT 2
)
SELECT CASE WHEN t.window_no < 0 THEN 'before kickoff' ELSE 'during the game' END AS phase,
       l.lag,
       COUNT(*) AS window_pairs,
       COUNT(DISTINCT t.game_key) AS games,
       SUM(CASE WHEN t.tone_change * w.price_move <> 0 THEN 1 ELSE 0 END) AS moved_pairs,
       CORR(t.tone_change, w.price_move) AS correlation,
       SUM(CASE WHEN t.tone_change * w.price_move > 0 THEN 1 ELSE 0 END) * 1.0
         / NULLIF(SUM(CASE WHEN t.tone_change * w.price_move <> 0 THEN 1 ELSE 0 END), 0) AS same_direction_share
FROM tone t
CROSS JOIN lags l
JOIN windows w ON w.team_abbr = t.team_abbr AND w.game_key = t.game_key AND w.window_no = t.window_no + l.lag
WHERE t.windows_since_last = 1
GROUP BY 1, 2
ORDER BY 1, 2;
