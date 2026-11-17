-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- How fast do the live streams arrive? One row per stream per hour (UTC).
-- Events per second averaged over the hour and at the busiest minute in it.
WITH minutes AS (
    SELECT 'bluesky_nfl' AS stream, DATE_TRUNC('minute', event_utc) AS minute_utc, COUNT(*) AS events
    FROM stg.bluesky_nfl_posts GROUP BY 1, 2
    UNION ALL
    SELECT 'kalshi_quotes', DATE_TRUNC('minute', received_utc), COUNT(*)
    FROM stg.kalshi_live_quotes GROUP BY 1, 2
)
SELECT stream, DATE_TRUNC('hour', minute_utc) AS hour_utc,
       SUM(events) AS events,
       SUM(events) / (COUNT(*) * 60.0) AS mean_per_second,
       MAX(events) / 60.0 AS peak_per_second,
       COUNT(*) AS minutes_with_data
FROM minutes
GROUP BY stream, DATE_TRUNC('hour', minute_utc)
ORDER BY hour_utc DESC, stream;
