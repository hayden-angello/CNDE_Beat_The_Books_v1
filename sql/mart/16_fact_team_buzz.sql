-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- fact_team_buzz: Bluesky posts naming each team, per 15 minutes. Grain: team x 15-minute window.
-- A post naming two teams counts once for each. Built from the live stream, so it grows every
-- five minutes while the capture runs. The tone shares count unscored posts in the denominator,
-- so compare them only across windows after scoring began (scored_posts = posts).
CREATE OR REPLACE TABLE mart.fact_team_buzz AS
SELECT t.team_key,
       t.team_abbr,
       TIME_SLICE(p.event_utc, 15, 'MINUTE') AS window_start_utc,
       YEAR(p.event_utc) * 10000 + MONTH(p.event_utc) * 100 + DAY(p.event_utc) AS date_key,
       COUNT(*) AS posts,
       COUNT(DISTINCT p.did) AS authors,
       AVG(IFF(p.is_reply, 1, 0)) AS reply_share,
       -- tone, from VADER scores taken at capture (posts captured before 17 Nov evening have none)
       COUNT(p.sentiment) AS scored_posts,
       AVG(p.sentiment) AS avg_sentiment,
       AVG(IFF(p.sentiment >= 0.05, 1, 0)) AS positive_share,
       AVG(IFF(p.sentiment <= -0.05, 1, 0)) AS negative_share
FROM stg.bluesky_nfl_posts p
JOIN mart.dim_team t
  ON POSITION(',' || t.team_abbr || ',' IN ',' || p.teams || ',') > 0
WHERE t.team_abbr = t.franchise_abbr
GROUP BY t.team_key, t.team_abbr, TIME_SLICE(p.event_utc, 15, 'MINUTE'),
         YEAR(p.event_utc) * 10000 + MONTH(p.event_utc) * 100 + DAY(p.event_utc);
