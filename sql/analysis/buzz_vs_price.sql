-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- Does fan attention move with the market? One row per team per 15 minutes around its games.
-- For each game-winner market, the window's posts naming the team are set beside how far the
-- team's Kalshi price moved in the same window and how many contracts traded. A spike in posts
-- with no price move is attention the market ignored; a price move with no spike is the market
-- moving on something fans are not talking about (yet). The window's fan tone (VADER, -1 to +1) sits beside
-- it; sql/analysis/tone_vs_price.sql tests whether tone changes lead or follow the price.
WITH price AS (
    SELECT m.side_team AS team_abbr, m.game_key,
           TIME_SLICE(q.received_utc, 15, 'MINUTE') AS window_start_utc,
           MAX_BY(q.mid, q.received_utc) - MIN_BY(q.mid, q.received_utc) AS price_move,
           SUM(q.volume_change) AS contracts_traded,
           AVG(q.spread) AS avg_spread
    FROM mart.fact_live_quote q
    JOIN mart.dim_market m ON m.market_key = q.market_key
    WHERE m.family = 'game_winner' AND q.mid IS NOT NULL
    GROUP BY m.side_team, m.game_key, TIME_SLICE(q.received_utc, 15, 'MINUTE')
)
SELECT p.team_abbr, g.game_id, p.window_start_utc,
       DATEDIFF('minute', g.kickoff_utc, p.window_start_utc) AS minutes_from_kickoff,
       COALESCE(b.posts, 0) AS posts,
       COALESCE(b.authors, 0) AS authors,
       b.scored_posts, b.avg_sentiment, b.positive_share, b.negative_share,
       p.price_move, p.contracts_traded, p.avg_spread
FROM price p
JOIN mart.dim_game g ON g.game_key = p.game_key
LEFT JOIN mart.fact_team_buzz b ON b.team_abbr = p.team_abbr AND b.window_start_utc = p.window_start_utc
ORDER BY g.game_id, p.team_abbr, p.window_start_utc;
