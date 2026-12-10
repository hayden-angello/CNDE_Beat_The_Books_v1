-- How much was written about each side of a game-winner market, and in what tone, before its price? One row per
-- game-winner market in mart.fact_market_snapshot, describing the market's own team and its opponent from the
-- English rows of raw.stream_gdelt_nfl published strictly before the market's snapshot_utc (a bet is placed at
-- that price, so nothing later may be seen). Each row of the news table is one word of an article with a
-- 15-word window around it; TEAMS lists the teams that window names, comma-separated, and SENTIMENT is VADER's
-- tone of the window.
-- An article is about a team when any of its windows names the team; a window naming several teams counts for
-- each of them in volume, but its tone is left out of every team's tone, because one score cannot be split
-- between the teams it names. An article's tone for a team is the mean SENTIMENT of its windows naming that
-- team alone; a side's tone is the mean over its articles (so a long article or one GDELT saw twice counts
-- once). An article is placed in the window of its first appearance before the snapshot.
-- Recent means the 72 hours before the snapshot; usual means the 28 days before that (four whole weeks, so
-- every weekday is equally represented). Volume is distinct articles: ln(1 + recent articles), and the usual
-- level is the 28-day count scaled to 72 hours (x 3 / 28).
-- Features (tone ones are NULL when a window they need has no single-team window):
--   teamnews_tone_vs_opponent: team's recent tone minus the opponent's recent tone.
--   teamnews_tone_vs_usual: team's recent tone minus its usual tone.
--   teamnews_opponent_tone_vs_usual: the same for the opponent.
--   teamnews_volume_vs_opponent: ln(1 + team's recent articles) minus ln(1 + opponent's).
--   teamnews_volume_vs_usual: ln(1 + team's recent articles) minus ln(1 + its usual count per 72 hours).
--   teamnews_opponent_volume_vs_usual: the same for the opponent.
-- team_articles and opponent_articles (recent counts) are returned for coverage; they are not features.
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
tagged AS (
    -- the markets start in September 2025, so nothing before August 2025 is read
    SELECT published_utc, url, teams, COUNT(sentiment) AS scored_windows, SUM(sentiment) AS sentiment_sum
    FROM raw.stream_gdelt_nfl
    WHERE published_utc >= '2025-08-01' AND lang = 'en' AND teams <> ''
    GROUP BY published_utc, url, teams
),
team_rows AS (
    SELECT c.team, t.published_utc, t.url,
           IFF(t.teams = c.team, t.scored_windows, 0) AS solo_windows,
           IFF(t.teams = c.team, t.sentiment_sum, 0) AS solo_sentiment_sum
    FROM tagged t
    JOIN team_codes c ON CONTAINS(',' || t.teams || ',', ',' || c.team || ',')
),
articles AS (
    SELECT x.ticker, x.side, r.url,
           MIN(r.published_utc) >= DATEADD('hour', -72, x.snapshot_utc) AS is_recent,
           SUM(r.solo_sentiment_sum) / NULLIF(SUM(r.solo_windows), 0) AS tone
    FROM sides x
    JOIN team_rows r
      ON r.team = x.team
     AND r.published_utc < x.snapshot_utc
     AND r.published_utc >= DATEADD('hour', -72 - 28 * 24, x.snapshot_utc)
    GROUP BY x.ticker, x.side, x.snapshot_utc, r.url
),
by_side AS (
    SELECT ticker, side,
           SUM(IFF(is_recent, 1, 0)) AS recent_articles,
           SUM(IFF(is_recent, 0, 1)) AS usual_articles,
           AVG(IFF(is_recent, tone, NULL)) AS recent_tone,
           AVG(IFF(is_recent, NULL, tone)) AS usual_tone
    FROM articles
    GROUP BY ticker, side
),
counts AS (
    SELECT s.ticker, s.season, s.week,
           COALESCE(t.recent_articles, 0) AS team_articles, COALESCE(o.recent_articles, 0) AS opponent_articles,
           COALESCE(t.usual_articles, 0) AS team_usual_articles,
           COALESCE(o.usual_articles, 0) AS opponent_usual_articles,
           t.recent_tone AS team_tone, t.usual_tone AS team_usual_tone,
           o.recent_tone AS opponent_tone, o.usual_tone AS opponent_usual_tone
    FROM mart.fact_market_snapshot s
    LEFT JOIN by_side t ON t.ticker = s.ticker AND t.side = 'team'
    LEFT JOIN by_side o ON o.ticker = s.ticker AND o.side = 'opponent'
    WHERE s.family = 'game_winner'
)
SELECT ticker, season, week, team_articles, opponent_articles,
       team_tone - opponent_tone AS teamnews_tone_vs_opponent,
       team_tone - team_usual_tone AS teamnews_tone_vs_usual,
       opponent_tone - opponent_usual_tone AS teamnews_opponent_tone_vs_usual,
       LN(1 + team_articles) - LN(1 + opponent_articles) AS teamnews_volume_vs_opponent,
       LN(1 + team_articles) - LN(1 + team_usual_articles * 3 / 28) AS teamnews_volume_vs_usual,
       LN(1 + opponent_articles) - LN(1 + opponent_usual_articles * 3 / 28) AS teamnews_opponent_volume_vs_usual
FROM counts
ORDER BY ticker;
