-- Snowflake only: the live streams from Cloud Storage into the warehouse. Run once, as MVM_LOADER, after
-- cloud/snowflake_setup.sql (which creates the storage integration MVM_GCS). Replace <BUCKET>.
-- Running since 17 Nov 2026 on gcs://cnde-btb-127429465661/landing/.
--
-- Two paths, chosen by size:
--   * bluesky_nfl, kalshi_quotes, kalshi_trades and kalshi_market_details are slim, one short line per
--     event. COPY INTO loads each new part once (Snowflake keeps the load history), and a task runs it
--     every 30 minutes while the capture service writes.
--   * bluesky, the whole public stream, is about 15 GB a day. It is not copied: an external table
--     reads it in place from the bucket, partitioned by day and hour, so a query that names a day
--     reads only that day's files.
USE DATABASE MARKET_VS_MODEL;
USE SCHEMA RAW;

CREATE FILE FORMAT IF NOT EXISTS JSONL_GZ TYPE = JSON COMPRESSION = GZIP;
CREATE STAGE IF NOT EXISTS STREAM_STAGE
    URL = 'gcs://<BUCKET>/landing/' STORAGE_INTEGRATION = MVM_GCS FILE_FORMAT = JSONL_GZ;

CREATE TABLE IF NOT EXISTS STREAM_BLUESKY_NFL (
    TIME_US NUMBER, DID VARCHAR, RKEY VARCHAR, OPERATION VARCHAR, CREATED_AT VARCHAR, TEXT VARCHAR,
    TEAMS VARCHAR, LANGS VARCHAR, IS_REPLY BOOLEAN, _PART VARCHAR, SENTIMENT FLOAT);
ALTER TABLE STREAM_BLUESKY_NFL ADD COLUMN IF NOT EXISTS SENTIMENT FLOAT;  -- added 17 Nov, after the first loads
CREATE TABLE IF NOT EXISTS STREAM_KALSHI_QUOTES (
    RECEIVED_UTC TIMESTAMP_NTZ, SERIES VARCHAR, TICKER VARCHAR, STATUS VARCHAR, YES_BID FLOAT, YES_ASK FLOAT,
    NO_BID FLOAT, NO_ASK FLOAT, LAST_PRICE FLOAT, YES_BID_SIZE FLOAT, YES_ASK_SIZE FLOAT, VOLUME FLOAT,
    VOLUME_24H FLOAT, OPEN_INTEREST FLOAT, _PART VARCHAR);
-- Every trade on every Kalshi market, from the public trade tape (added Dec 4, 2026). On a setup that is
-- already running, run this CREATE TABLE and the CREATE OR REPLACE PROCEDURE below; nothing else changes.
CREATE TABLE IF NOT EXISTS STREAM_KALSHI_TRADES (
    TRADE_ID VARCHAR, TICKER VARCHAR, CREATED_UTC TIMESTAMP_NTZ, RECEIVED_UTC TIMESTAMP_NTZ, YES_PRICE FLOAT,
    NO_PRICE FLOAT, CONTRACTS FLOAT, TAKER_SIDE VARCHAR, TAKER_BOOK_SIDE VARCHAR, TAKER_OUTCOME_SIDE VARCHAR,
    IS_BLOCK_TRADE BOOLEAN, _PART VARCHAR);
-- A few fields of each Kalshi market the quote capture saw (first sighting, then hourly), so dim_market can
-- name markets the hourly backfill has not listed, such as the 29 series added on 3 December (added Dec 4,
-- 2026). On a setup that is already running, run this CREATE TABLE and the CREATE OR REPLACE PROCEDURE below.
CREATE TABLE IF NOT EXISTS STREAM_KALSHI_MARKET_DETAILS (
    RECEIVED_UTC TIMESTAMP_NTZ, SERIES VARCHAR, TICKER VARCHAR, EVENT_TICKER VARCHAR, TITLE VARCHAR,
    SUBTITLE VARCHAR, STATUS VARCHAR, RESULT VARCHAR, STRIKE_TYPE VARCHAR, FLOOR_STRIKE FLOAT,
    OPEN_UTC TIMESTAMP_NTZ, CLOSE_UTC TIMESTAMP_NTZ, VOLUME FLOAT, _PART VARCHAR);
-- The full firehose and Jetstream, decoded and counted by UTC hour, collection and action
-- (stream/firehose_decode.py, run as the job mvm-firehose-decode; added Dec 8, 2026). Its output is written
-- under derived/, outside landing/, so the landed-bytes total counts nothing twice. Counts only, no account IDs.
-- On a setup that is already running, run this CREATE STAGE, this CREATE TABLE, the two ALTER TABLEs and the
-- CREATE OR REPLACE PROCEDURE below; nothing else changes. Decoding an hour again (an hour first decoded
-- incomplete, or a run with --force) rewrites its file under the same name with new contents, and COPY loads a
-- changed file again, so the table holds such an hour once per decode. Every row carries its decode's RUN_ID and
-- DECODED_AT, and warehouse/check.py compares only the latest decode of each feed and hour. Rows loaded before
-- those columns existed have neither, and the check leaves them out.
CREATE STAGE IF NOT EXISTS DERIVED_STAGE
    URL = 'gcs://<BUCKET>/derived/' STORAGE_INTEGRATION = MVM_GCS FILE_FORMAT = JSONL_GZ;
CREATE TABLE IF NOT EXISTS STREAM_BLUESKY_FEED_HOURLY (
    FEED VARCHAR, HOUR_UTC TIMESTAMP_NTZ, EVENT_TYPE VARCHAR, COLLECTION VARCHAR, ACTION VARCHAR,
    EVENTS NUMBER, BYTES NUMBER, DISTINCT_DIDS NUMBER, COMPLETE BOOLEAN, _PART VARCHAR, RUN_ID VARCHAR,
    DECODED_AT TIMESTAMP_NTZ);
-- added Dec 8 after review, for a table created from the first version without them
ALTER TABLE STREAM_BLUESKY_FEED_HOURLY ADD COLUMN IF NOT EXISTS RUN_ID VARCHAR;
ALTER TABLE STREAM_BLUESKY_FEED_HOURLY ADD COLUMN IF NOT EXISTS DECODED_AT TIMESTAMP_NTZ;

-- The five loads, as one procedure so the task and a person run the same thing.
CREATE OR REPLACE PROCEDURE LOAD_STREAMS()
RETURNS VARCHAR LANGUAGE SQL AS
$$
BEGIN
    COPY INTO STREAM_BLUESKY_NFL (TIME_US, DID, RKEY, OPERATION, CREATED_AT, TEXT, TEAMS, LANGS, IS_REPLY,
                                  _PART, SENTIMENT) FROM (
        SELECT $1:time_us::NUMBER, $1:did::VARCHAR, $1:rkey::VARCHAR, $1:operation::VARCHAR,
               $1:created_at::VARCHAR, $1:text::VARCHAR, ARRAY_TO_STRING($1:teams, ','),
               -- a post with no language set arrives as "langs": null, and ARRAY_TO_STRING rejects a JSON null
               ARRAY_TO_STRING(STRIP_NULL_VALUE($1:langs), ','),
               $1:is_reply::BOOLEAN, METADATA$FILENAME, $1:sentiment::FLOAT
        FROM @STREAM_STAGE/bluesky_nfl/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_KALSHI_QUOTES FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:series::VARCHAR,
               $1:ticker::VARCHAR, $1:status::VARCHAR, $1:yes_bid::FLOAT, $1:yes_ask::FLOAT, $1:no_bid::FLOAT,
               $1:no_ask::FLOAT, $1:last_price::FLOAT, $1:yes_bid_size::FLOAT, $1:yes_ask_size::FLOAT,
               $1:volume::FLOAT, $1:volume_24h::FLOAT, $1:open_interest::FLOAT, METADATA$FILENAME
        FROM @STREAM_STAGE/kalshi_quotes/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_KALSHI_TRADES FROM (
        SELECT $1:trade_id::VARCHAR, $1:ticker::VARCHAR,
               CONVERT_TIMEZONE('UTC', $1:created_time::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:yes_price::FLOAT, $1:no_price::FLOAT, $1:contracts::FLOAT, $1:taker_side::VARCHAR,
               $1:taker_book_side::VARCHAR, $1:taker_outcome_side::VARCHAR, $1:is_block_trade::BOOLEAN,
               METADATA$FILENAME
        FROM @STREAM_STAGE/kalshi_trades/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_KALSHI_MARKET_DETAILS FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:series::VARCHAR,
               $1:market:ticker::VARCHAR, $1:market:event_ticker::VARCHAR, $1:market:title::VARCHAR,
               $1:market:yes_sub_title::VARCHAR, $1:market:status::VARCHAR, $1:market:result::VARCHAR,
               $1:market:strike_type::VARCHAR, $1:market:floor_strike::FLOAT,
               CONVERT_TIMEZONE('UTC', $1:market:open_time::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               CONVERT_TIMEZONE('UTC', $1:market:close_time::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:market:volume_fp::FLOAT, METADATA$FILENAME
        FROM @STREAM_STAGE/kalshi_market_details/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_BLUESKY_FEED_HOURLY (FEED, HOUR_UTC, EVENT_TYPE, COLLECTION, ACTION, EVENTS, BYTES,
                                          DISTINCT_DIDS, COMPLETE, _PART, RUN_ID, DECODED_AT) FROM (
        SELECT $1:feed::VARCHAR, CONVERT_TIMEZONE('UTC', $1:hour_utc::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:event_type::VARCHAR, $1:collection::VARCHAR, $1:action::VARCHAR, $1:events::NUMBER,
               $1:bytes::NUMBER, $1:distinct_dids::NUMBER, $1:complete::BOOLEAN, METADATA$FILENAME,
               $1:run_id::VARCHAR, CONVERT_TIMEZONE('UTC', $1:decoded_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ
        FROM @DERIVED_STAGE/bluesky_feed_hourly/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    RETURN 'loaded';
END;
$$;

CREATE TASK IF NOT EXISTS LOAD_STREAMS_EVERY_30_MIN
    WAREHOUSE = MVM_WH SCHEDULE = '30 MINUTE'
    AS CALL LOAD_STREAMS();
ALTER TASK LOAD_STREAMS_EVERY_30_MIN RESUME;

-- One-time repair, for a setup that loaded NFL posts before December 4, 2026. Until then the load rejected every
-- post with no language set (ON_ERROR = CONTINUE skipped the row): 49,458 of the 4,244,950 events landed from
-- November 17 to December 3, about one team-naming post in ten. COPY never re-reads a file it has loaded, so
-- insert the skipped rows from the parts already in the table. Run it between suspending and resuming the task,
-- after replacing the procedure above, then check each day's rows against the manifests' events.
-- Run on the team's warehouse on December 4 (52,206 rows with that day's); do not run it there again.
-- ALTER TASK LOAD_STREAMS_EVERY_30_MIN SUSPEND;
-- INSERT INTO STREAM_BLUESKY_NFL (TIME_US, DID, RKEY, OPERATION, CREATED_AT, TEXT, TEAMS, LANGS, IS_REPLY, _PART, SENTIMENT)
-- SELECT $1:time_us::NUMBER, $1:did::VARCHAR, $1:rkey::VARCHAR, $1:operation::VARCHAR, $1:created_at::VARCHAR,
--        $1:text::VARCHAR, ARRAY_TO_STRING($1:teams, ','), NULL, $1:is_reply::BOOLEAN, METADATA$FILENAME,
--        $1:sentiment::FLOAT
-- FROM @STREAM_STAGE/bluesky_nfl/ (FILE_FORMAT => 'JSONL_GZ', PATTERN => '.*[.]jsonl[.]gz')
-- WHERE IS_NULL_VALUE($1:langs) AND METADATA$FILENAME IN (SELECT DISTINCT _PART FROM STREAM_BLUESKY_NFL);
-- CALL LOAD_STREAMS();
-- ALTER TASK LOAD_STREAMS_EVERY_30_MIN RESUME;

-- The full stream, in place. dt and hr come from the file path (bluesky/dt=YYYY-MM-DD/hr=HH/...).
CREATE OR REPLACE EXTERNAL TABLE BLUESKY_FIREHOSE (
    DT DATE AS TO_DATE(SPLIT_PART(SPLIT_PART(METADATA$FILENAME, 'dt=', 2), '/', 1)),
    HR NUMBER AS TO_NUMBER(SPLIT_PART(SPLIT_PART(METADATA$FILENAME, 'hr=', 2), '/', 1)),
    TIME_US NUMBER AS (VALUE:time_us::NUMBER),
    KIND VARCHAR AS (VALUE:kind::VARCHAR),
    COLLECTION VARCHAR AS (VALUE:commit:collection::VARCHAR),
    OPERATION VARCHAR AS (VALUE:commit:operation::VARCHAR))
    PARTITION BY (DT, HR)
    LOCATION = @STREAM_STAGE/bluesky/
    AUTO_REFRESH = FALSE
    FILE_FORMAT = JSONL_GZ;
-- AUTO_REFRESH needs a Pub/Sub notification integration; until one is set up, refresh on a schedule.
CREATE TASK IF NOT EXISTS REFRESH_FIREHOSE_HOURLY
    WAREHOUSE = MVM_WH SCHEDULE = '60 MINUTE'
    AS ALTER EXTERNAL TABLE BLUESKY_FIREHOSE REFRESH;
ALTER TASK REFRESH_FIREHOSE_HOURLY RESUME;

CALL LOAD_STREAMS();
ALTER EXTERNAL TABLE BLUESKY_FIREHOSE REFRESH;

-- What the whole network did, by hour and kind of record: the query a laptop cannot run.
-- SELECT dt, hr, collection, operation, COUNT(*) AS events
-- FROM BLUESKY_FIREHOSE WHERE dt >= CURRENT_DATE - 1
-- GROUP BY dt, hr, collection, operation ORDER BY dt, hr, events DESC;
