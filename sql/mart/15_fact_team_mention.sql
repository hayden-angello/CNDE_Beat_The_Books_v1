-- requires: raw.bluesky_team_mentions
-- fact_team_mention: Bluesky posts that name a team, counted per 15 minutes.
-- Grain: team x 15-minute window. This is the streaming source: posts arrive continuously and
-- are aggregated as they land.
CREATE OR REPLACE TABLE mart.fact_team_mention AS
SELECT t.team_key,
       YEAR(m.window_start) * 10000 + MONTH(m.window_start) * 100 + DAY(m.window_start) AS date_key,
       m.window_start AS window_start_utc, m.team, m.post_count, m.sentiment_score
FROM raw.bluesky_team_mentions m
LEFT JOIN mart.dim_team t ON t.team_abbr = m.team;
