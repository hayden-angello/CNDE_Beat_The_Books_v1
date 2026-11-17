-- requires: raw.stream_bluesky_nfl, raw.stream_kalshi_quotes
-- Staging for the two live streams, as landed by the capture service (stream/).

-- Bluesky posts that name a team, after deletions. A part can be delivered twice around a
-- restart, so a (did, rkey, operation) is kept once. A post deleted at any time is dropped, which
-- is what Bluesky's developer guidelines require; the deletion carries no text, so it matches on
-- (did, rkey) alone.
CREATE OR REPLACE VIEW stg.bluesky_nfl_posts AS
WITH events AS (
    SELECT *
    FROM raw.stream_bluesky_nfl
    QUALIFY ROW_NUMBER() OVER (PARTITION BY did, rkey, operation ORDER BY time_us) = 1
),
deleted AS (
    SELECT DISTINCT did, rkey FROM events WHERE operation = 'delete'
)
SELECT e.did, e.rkey, e.time_us,
       TO_TIMESTAMP(e.time_us / 1000000) AS event_utc,
       e.text, e.teams, e.langs, e.is_reply, e.sentiment
FROM events e
LEFT JOIN deleted d ON d.did = e.did AND d.rkey = e.rkey
WHERE e.operation = 'create' AND d.did IS NULL;

-- Kalshi quotes every 15 seconds, one row per market per poll, with the derived prices.
CREATE OR REPLACE VIEW stg.kalshi_live_quotes AS
SELECT ticker, series, status,
       received_utc,
       yes_bid, yes_ask,
       (yes_bid + yes_ask) / 2 AS mid,
       yes_ask - yes_bid AS spread,
       yes_bid_size, yes_ask_size, last_price, volume, open_interest
FROM raw.stream_kalshi_quotes
QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker, received_utc ORDER BY received_utc) = 1;
