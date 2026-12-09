-- requires: raw.bluesky_firehose
-- What did the whole Bluesky network do in one day, hour by hour? One row per UTC hour of December 3, 2026:
-- every event, the main kinds (posts, likes, reposts, follows, deletions, account events), an estimate of
-- the accounts active, and events per second.
-- Snowflake only: it reads the full stream in place in Cloud Storage, about 20 GB of JSON for the day. The
-- filters on dt and hr limit the read to that day's files: every hour of it, on purpose. Each run reads 5.7 GB
-- across clouds (about $0.70 of egress) and takes about a minute; reports/firehose_volume.md records the
-- measured run. The dashboard runs a question only when its button is pressed, so choosing this one costs nothing.
SELECT dt, hr,
       COUNT(*) AS events,
       COUNT_IF(collection = 'app.bsky.feed.post' AND operation = 'create') AS posts,
       COUNT_IF(collection = 'app.bsky.feed.like' AND operation = 'create') AS likes,
       COUNT_IF(collection = 'app.bsky.feed.repost' AND operation = 'create') AS reposts,
       COUNT_IF(collection = 'app.bsky.graph.follow' AND operation = 'create') AS follows,
       COUNT_IF(operation = 'delete') AS deletions,
       COUNT_IF(kind <> 'commit') AS account_events,
       APPROX_COUNT_DISTINCT(value:did::VARCHAR) AS active_accounts,
       COUNT(*) / 3600.0 AS events_per_second
FROM raw.bluesky_firehose
WHERE dt = '2026-12-03' AND hr BETWEEN '00' AND '23'
GROUP BY dt, hr
ORDER BY hr;
