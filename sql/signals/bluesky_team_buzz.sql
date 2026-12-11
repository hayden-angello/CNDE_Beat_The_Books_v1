-- What were Bluesky users posting about each side of a game-winner market before its price? One row per
-- game-winner market in mart.fact_market_snapshot, describing the market's own team and its opponent from the
-- posts in stg.bluesky_nfl_posts (the view mart.fact_team_buzz is built from: deleted posts are already gone and a
-- re-delivered post is kept once). A post's time is event_utc, the column the mart uses, and only posts stamped
-- strictly before the market's snapshot_utc count (a bet is placed at that price, so nothing later may be seen).
-- The posts are read directly rather than through the 15-minute windows of mart.fact_team_buzz, because the
-- cut-off is then exact to the second whether or not a snapshot falls on a window boundary.
-- A post is about a team when its TEAMS list (comma-separated) names the team, matched as the mart matches it; a
-- post naming both teams of a game counts for both sides, in volume and in tone. SENTIMENT is VADER's tone of the
-- post, taken at capture; posts captured before the scoring began have none.
-- The window is the 24 hours before the snapshot: event_utc >= snapshot_utc - 24 hours and < snapshot_utc.
-- The capture start is the earliest event_utc in stg.bluesky_nfl_posts, taken from the data.
-- Features:
--   bsky_tone_vs_opponent: mean SENTIMENT of the team's posts in the window minus the opponent's. NULL unless each
--     side has at least 5 scored posts in the window (the 5-scored-posts rule of sql/analysis/tone_vs_price.sql).
--   bsky_volume_vs_opponent: ln(1 + the team's posts in the window) minus ln(1 + the opponent's). NULL when the
--     window starts before the capture start, because posts from before the capture were never collected.
-- team_posts, opponent_posts, team_scored_posts, opponent_scored_posts and capture_start_utc are returned for
-- coverage; they are not features.
WITH sides AS (
    SELECT s.ticker, s.snapshot_utc, 'team' AS side, m.side_team AS team
    FROM mart.fact_market_snapshot s
    JOIN mart.dim_market m ON m.ticker = s.ticker
    WHERE s.family = 'game_winner'
    UNION ALL
    SELECT s.ticker, s.snapshot_utc, 'opponent' AS side, IFF(m.side_team = g.home_team, g.away_team, g.home_team)
    FROM mart.fact_market_snapshot s
    JOIN mart.dim_market m ON m.ticker = s.ticker
    JOIN mart.dim_game g ON g.game_key = s.game_key
    WHERE s.family = 'game_winner'
),
team_codes AS (
    SELECT DISTINCT team FROM sides
),
capture AS (
    SELECT MIN(event_utc) AS capture_start_utc FROM stg.bluesky_nfl_posts
),
team_posts AS (
    SELECT c.team, p.event_utc, p.sentiment
    FROM stg.bluesky_nfl_posts p
    JOIN team_codes c ON POSITION(',' || c.team || ',' IN ',' || p.teams || ',') > 0
),
by_side AS (
    SELECT x.ticker, x.side, COUNT(*) AS posts, COUNT(r.sentiment) AS scored_posts, AVG(r.sentiment) AS tone
    FROM sides x
    JOIN team_posts r
      ON r.team = x.team
     AND r.event_utc < x.snapshot_utc
     AND r.event_utc >= DATEADD('hour', -24, x.snapshot_utc)
    GROUP BY x.ticker, x.side
),
counts AS (
    SELECT s.ticker, s.season, s.week, c.capture_start_utc,
           DATEADD('hour', -24, s.snapshot_utc) >= c.capture_start_utc AS window_after_capture,
           COALESCE(t.posts, 0) AS team_posts, COALESCE(o.posts, 0) AS opponent_posts,
           COALESCE(t.scored_posts, 0) AS team_scored_posts, COALESCE(o.scored_posts, 0) AS opponent_scored_posts,
           t.tone AS team_tone, o.tone AS opponent_tone
    FROM mart.fact_market_snapshot s
    CROSS JOIN capture c
    LEFT JOIN by_side t ON t.ticker = s.ticker AND t.side = 'team'
    LEFT JOIN by_side o ON o.ticker = s.ticker AND o.side = 'opponent'
    WHERE s.family = 'game_winner'
)
SELECT ticker, season, week, capture_start_utc, team_posts, opponent_posts, team_scored_posts, opponent_scored_posts,
       IFF(team_scored_posts >= 5 AND opponent_scored_posts >= 5, team_tone - opponent_tone, NULL)
         AS bsky_tone_vs_opponent,
       IFF(window_after_capture, LN(1 + team_posts) - LN(1 + opponent_posts), NULL) AS bsky_volume_vs_opponent
FROM counts
ORDER BY ticker;
