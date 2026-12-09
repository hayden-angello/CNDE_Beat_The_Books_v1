-- Snowflake only: the streams of the collectors added on 8 December 2026 (docs/new_collectors.md), from Cloud
-- Storage into RAW. Run once, as MVM_LOADER, after sql/snowflake/stream_ingest.sql, which creates the stage
-- STREAM_STAGE and the file format JSONL_GZ used here. Every statement can be run again.
--
-- The existing loads are not touched: these streams have a procedure and a task of their own, so a fault in a
-- new load cannot stop the Bluesky and Kalshi loads the dashboard reads.
--
-- What is loaded, and what stays in the bucket:
--   * kalshi_trades_history, polymarket_trades, polymarket_fills, polymarket_events: every line, typed.
--   * polymarket_markets: the price and state fields of every line. The other fields (descriptions, images,
--     fee settings: about 3 KB of each 3.6 KB line) stay in the bucket.
--   * polymarket_books: every line, with the two sides of the book kept whole as arrays.
--   * gdelt_nfl: every row. One row is one word of an NFL article, about 1.2 million a day.
--   * gdelt_news, the whole feed, about 65 GB of JSON a day: read in place as an external table, like the
--     full Bluesky stream. ALWAYS filter it by DT and HR.
--
-- Two rules from docs/new_collectors.md that the views at the end keep:
--   * kalshi_trades_history holds a market's trades twice when the job read that market again: one row per
--     TRADE_ID is kept.
--   * Polymarket trade rows have no id and true repeats exist, so they are never deduplicated by content. A
--     second of a tape is in two parts only after a restart between landing a part and saving the place, and
--     then each part holds a full copy of it: the rows of one part are kept.

USE DATABASE MARKET_VS_MODEL;
USE SCHEMA RAW;

CREATE TABLE IF NOT EXISTS STREAM_KALSHI_TRADES_HISTORY (
    TRADE_ID VARCHAR, TICKER VARCHAR, CREATED_UTC TIMESTAMP_NTZ, RECEIVED_UTC TIMESTAMP_NTZ, YES_PRICE FLOAT,
    NO_PRICE FLOAT, CONTRACTS FLOAT, TAKER_SIDE VARCHAR, TAKER_BOOK_SIDE VARCHAR, TAKER_OUTCOME_SIDE VARCHAR,
    IS_BLOCK_TRADE BOOLEAN, _PART VARCHAR);
CREATE TABLE IF NOT EXISTS STREAM_POLYMARKET_TRADES (
    RECEIVED_UTC TIMESTAMP_NTZ, TRADE_UTC TIMESTAMP_NTZ, TRADE_S NUMBER, PROXY_WALLET VARCHAR, SIDE VARCHAR,
    TOKEN_ID VARCHAR, CONDITION_ID VARCHAR, SIZE FLOAT, PRICE FLOAT, TITLE VARCHAR, SLUG VARCHAR,
    EVENT_SLUG VARCHAR, OUTCOME VARCHAR, OUTCOME_INDEX NUMBER, TRANSACTION_HASH VARCHAR, _PART VARCHAR);
CREATE TABLE IF NOT EXISTS STREAM_POLYMARKET_FILLS LIKE STREAM_POLYMARKET_TRADES;
CREATE TABLE IF NOT EXISTS STREAM_POLYMARKET_EVENTS (
    RECEIVED_UTC TIMESTAMP_NTZ, EVENT_ID VARCHAR, SLUG VARCHAR, TICKER VARCHAR, TITLE VARCHAR,
    START_UTC TIMESTAMP_NTZ, END_UTC TIMESTAMP_NTZ, ACTIVE BOOLEAN, CLOSED BOOLEAN, LIQUIDITY FLOAT,
    VOLUME FLOAT, OPEN_INTEREST FLOAT, _PART VARCHAR);
-- OUTCOMES, OUTCOME_PRICES and CLOB_TOKEN_IDS are JSON lists that Polymarket sends as text, kept as sent.
CREATE TABLE IF NOT EXISTS STREAM_POLYMARKET_MARKETS (
    RECEIVED_UTC TIMESTAMP_NTZ, EVENT_ID VARCHAR, EVENT_SLUG VARCHAR, MARKET_ID VARCHAR, CONDITION_ID VARCHAR,
    SLUG VARCHAR, QUESTION VARCHAR, GROUP_ITEM_TITLE VARCHAR, OUTCOMES VARCHAR, OUTCOME_PRICES VARCHAR,
    CLOB_TOKEN_IDS VARCHAR, BEST_BID FLOAT, BEST_ASK FLOAT, LAST_TRADE_PRICE FLOAT, SPREAD FLOAT, VOLUME FLOAT,
    LIQUIDITY FLOAT, ACTIVE BOOLEAN, CLOSED BOOLEAN, ACCEPTING_ORDERS BOOLEAN, END_UTC TIMESTAMP_NTZ,
    CLOSED_TIME VARCHAR, UMA_RESOLUTION_STATUS VARCHAR, _PART VARCHAR);
-- BIDS and ASKS are the book's levels as sent: arrays of {"price", "size"}, both text.
CREATE TABLE IF NOT EXISTS STREAM_POLYMARKET_BOOKS (
    RECEIVED_UTC TIMESTAMP_NTZ, CONDITION_ID VARCHAR, TOKEN_ID VARCHAR, BOOK_MS NUMBER, BIDS VARIANT,
    ASKS VARIANT, LAST_TRADE_PRICE FLOAT, TICK_SIZE FLOAT, MIN_ORDER_SIZE FLOAT, _PART VARCHAR);
-- PUBLISHED_UTC is the minute GDELT saw the article; FILE is the GDELT file the row came from.
CREATE TABLE IF NOT EXISTS STREAM_GDELT_NFL (
    PUBLISHED_UTC TIMESTAMP_NTZ, NGRAM VARCHAR, LANG VARCHAR, TYPE NUMBER, POS NUMBER, PRE VARCHAR,
    POST VARCHAR, URL VARCHAR, FILE VARCHAR, WHY VARCHAR, TEAMS VARCHAR, SENTIMENT FLOAT, _PART VARCHAR);

-- The market streams, as one procedure so the task and a person run the same thing.
CREATE OR REPLACE PROCEDURE LOAD_COLLECTOR_STREAMS()
RETURNS VARCHAR LANGUAGE SQL AS
$$
BEGIN
    COPY INTO STREAM_KALSHI_TRADES_HISTORY FROM (
        SELECT $1:trade_id::VARCHAR, $1:ticker::VARCHAR,
               CONVERT_TIMEZONE('UTC', $1:created_time::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:yes_price::FLOAT, $1:no_price::FLOAT, $1:contracts::FLOAT, $1:taker_side::VARCHAR,
               $1:taker_book_side::VARCHAR, $1:taker_outcome_side::VARCHAR, $1:is_block_trade::BOOLEAN,
               METADATA$FILENAME
        FROM @STREAM_STAGE/kalshi_trades_history/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_POLYMARKET_TRADES FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               TO_TIMESTAMP_NTZ($1:timestamp::NUMBER), $1:timestamp::NUMBER, $1:proxy_wallet::VARCHAR,
               $1:side::VARCHAR, $1:token_id::VARCHAR, $1:condition_id::VARCHAR, $1:size::FLOAT, $1:price::FLOAT,
               $1:title::VARCHAR, $1:slug::VARCHAR, $1:event_slug::VARCHAR, $1:outcome::VARCHAR,
               $1:outcome_index::NUMBER, $1:transaction_hash::VARCHAR, METADATA$FILENAME
        FROM @STREAM_STAGE/polymarket_trades/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_POLYMARKET_FILLS FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               TO_TIMESTAMP_NTZ($1:timestamp::NUMBER), $1:timestamp::NUMBER, $1:proxy_wallet::VARCHAR,
               $1:side::VARCHAR, $1:token_id::VARCHAR, $1:condition_id::VARCHAR, $1:size::FLOAT, $1:price::FLOAT,
               $1:title::VARCHAR, $1:slug::VARCHAR, $1:event_slug::VARCHAR, $1:outcome::VARCHAR,
               $1:outcome_index::NUMBER, $1:transaction_hash::VARCHAR, METADATA$FILENAME
        FROM @STREAM_STAGE/polymarket_fills/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_POLYMARKET_EVENTS FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:event:id::VARCHAR,
               $1:event:slug::VARCHAR, $1:event:ticker::VARCHAR, $1:event:title::VARCHAR,
               CONVERT_TIMEZONE('UTC', $1:event:startDate::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               CONVERT_TIMEZONE('UTC', $1:event:endDate::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:event:active::BOOLEAN, $1:event:closed::BOOLEAN, $1:event:liquidity::FLOAT,
               $1:event:volume::FLOAT, $1:event:openInterest::FLOAT, METADATA$FILENAME
        FROM @STREAM_STAGE/polymarket_events/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_POLYMARKET_MARKETS FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:event_id::VARCHAR,
               $1:event_slug::VARCHAR, $1:market:id::VARCHAR, $1:market:conditionId::VARCHAR,
               $1:market:slug::VARCHAR, $1:market:question::VARCHAR, $1:market:groupItemTitle::VARCHAR,
               $1:market:outcomes::VARCHAR, $1:market:outcomePrices::VARCHAR, $1:market:clobTokenIds::VARCHAR,
               $1:market:bestBid::FLOAT, $1:market:bestAsk::FLOAT, $1:market:lastTradePrice::FLOAT,
               $1:market:spread::FLOAT, NULLIF($1:market:volume::VARCHAR, '')::FLOAT, $1:market:liquidityNum::FLOAT,
               $1:market:active::BOOLEAN, $1:market:closed::BOOLEAN, $1:market:acceptingOrders::BOOLEAN,
               CONVERT_TIMEZONE('UTC', $1:market:endDate::TIMESTAMP_TZ)::TIMESTAMP_NTZ,
               $1:market:closedTime::VARCHAR, $1:market:umaResolutionStatus::VARCHAR, METADATA$FILENAME
        FROM @STREAM_STAGE/polymarket_markets/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    COPY INTO STREAM_POLYMARKET_BOOKS FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:received_at::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:book:market::VARCHAR,
               $1:book:asset_id::VARCHAR, $1:book:timestamp::NUMBER, $1:book:bids, $1:book:asks,
               NULLIF($1:book:last_trade_price::VARCHAR, '')::FLOAT, NULLIF($1:book:tick_size::VARCHAR, '')::FLOAT,
               NULLIF($1:book:min_order_size::VARCHAR, '')::FLOAT,  -- a book that never traded sends ""
               METADATA$FILENAME
        FROM @STREAM_STAGE/polymarket_books/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    RETURN 'loaded';
END;
$$;

-- The news rows, on their own: the first run copies the whole history (about 100,000 files) and must not
-- hold up the market loads.
CREATE OR REPLACE PROCEDURE LOAD_GDELT_NFL()
RETURNS VARCHAR LANGUAGE SQL AS
$$
BEGIN
    COPY INTO STREAM_GDELT_NFL FROM (
        SELECT CONVERT_TIMEZONE('UTC', $1:date::TIMESTAMP_TZ)::TIMESTAMP_NTZ, $1:ngram::VARCHAR, $1:lang::VARCHAR,
               $1:type::NUMBER, $1:pos::NUMBER, $1:pre::VARCHAR, $1:post::VARCHAR, $1:url::VARCHAR,
               $1:file::VARCHAR, ARRAY_TO_STRING(STRIP_NULL_VALUE($1:why), ','),
               ARRAY_TO_STRING(STRIP_NULL_VALUE($1:teams), ','), $1:sentiment::FLOAT, METADATA$FILENAME
        FROM @STREAM_STAGE/gdelt_nfl/)
    PATTERN = '.*[.]jsonl[.]gz' ON_ERROR = CONTINUE;
    RETURN 'loaded';
END;
$$;

CREATE TASK IF NOT EXISTS LOAD_COLLECTOR_STREAMS_EVERY_30_MIN
    WAREHOUSE = MVM_WH SCHEDULE = '30 MINUTE'
    AS CALL LOAD_COLLECTOR_STREAMS();
CREATE TASK IF NOT EXISTS LOAD_GDELT_NFL_EVERY_30_MIN
    WAREHOUSE = MVM_WH SCHEDULE = '30 MINUTE'
    AS CALL LOAD_GDELT_NFL();

-- The whole news feed, in place. dt and hr come from the file path (gdelt_news/dt=YYYY-MM-DD/hr=HH/...).
CREATE EXTERNAL TABLE IF NOT EXISTS GDELT_NEWS (
    DT DATE AS TO_DATE(SPLIT_PART(SPLIT_PART(METADATA$FILENAME, 'dt=', 2), '/', 1)),
    HR NUMBER AS TO_NUMBER(SPLIT_PART(SPLIT_PART(METADATA$FILENAME, 'hr=', 2), '/', 1)),
    NGRAM VARCHAR AS (VALUE:ngram::VARCHAR),
    LANG VARCHAR AS (VALUE:lang::VARCHAR),
    POS NUMBER AS (VALUE:pos::NUMBER),
    URL VARCHAR AS (VALUE:url::VARCHAR))
    PARTITION BY (DT, HR)
    LOCATION = @STREAM_STAGE/gdelt_news/
    AUTO_REFRESH = FALSE
    FILE_FORMAT = JSONL_GZ;
-- The setup's future grants cover tables and views, not external tables, so the read-only role is given this
-- one by name (run 9 December 2026).
GRANT SELECT ON EXTERNAL TABLE GDELT_NEWS TO ROLE MVM_READER;
CREATE TASK IF NOT EXISTS REFRESH_GDELT_NEWS_HOURLY
    WAREHOUSE = MVM_WH SCHEDULE = '60 MINUTE'
    AS ALTER EXTERNAL TABLE GDELT_NEWS REFRESH;

-- One row per Kalshi trade of the history.
CREATE OR REPLACE VIEW KALSHI_TRADES_HISTORY AS
SELECT * FROM STREAM_KALSHI_TRADES_HISTORY
QUALIFY TRADE_ID IS NULL OR ROW_NUMBER() OVER (PARTITION BY TRADE_ID ORDER BY RECEIVED_UTC, _PART) = 1;
-- Each second of a Polymarket tape from one part: the first that held it.
CREATE OR REPLACE VIEW POLYMARKET_TRADES AS
SELECT * FROM STREAM_POLYMARKET_TRADES
QUALIFY _PART = MIN(_PART) OVER (PARTITION BY TRADE_S);
CREATE OR REPLACE VIEW POLYMARKET_FILLS AS
SELECT * FROM STREAM_POLYMARKET_FILLS
QUALIFY _PART = MIN(_PART) OVER (PARTITION BY TRADE_S);
-- The top of each book and how much rests on each side. A token has one book in a pass, so RECEIVED_UTC and
-- TOKEN_ID name a book.
CREATE OR REPLACE VIEW POLYMARKET_BOOK_TOP AS
WITH levels AS (
    SELECT RECEIVED_UTC, TOKEN_ID, 'bid' AS SIDE, level.value:price::FLOAT AS PRICE, level.value:size::FLOAT AS SIZE
    FROM STREAM_POLYMARKET_BOOKS, LATERAL FLATTEN(BIDS) level
    UNION ALL
    SELECT RECEIVED_UTC, TOKEN_ID, 'ask', level.value:price::FLOAT, level.value:size::FLOAT
    FROM STREAM_POLYMARKET_BOOKS, LATERAL FLATTEN(ASKS) level),
sides AS (
    SELECT RECEIVED_UTC, TOKEN_ID,
           MAX(IFF(SIDE = 'bid', PRICE, NULL)) AS BEST_BID, MIN(IFF(SIDE = 'ask', PRICE, NULL)) AS BEST_ASK,
           SUM(IFF(SIDE = 'bid', SIZE, 0)) AS BID_SIZE, SUM(IFF(SIDE = 'ask', SIZE, 0)) AS ASK_SIZE,
           COUNT_IF(SIDE = 'bid') AS BID_LEVELS, COUNT_IF(SIDE = 'ask') AS ASK_LEVELS
    FROM levels GROUP BY RECEIVED_UTC, TOKEN_ID)
SELECT b.RECEIVED_UTC, b.CONDITION_ID, b.TOKEN_ID, b.BOOK_MS, b.LAST_TRADE_PRICE, s.BEST_BID, s.BEST_ASK,
       COALESCE(s.BID_SIZE, 0) AS BID_SIZE, COALESCE(s.ASK_SIZE, 0) AS ASK_SIZE,
       COALESCE(s.BID_LEVELS, 0) AS BID_LEVELS, COALESCE(s.ASK_LEVELS, 0) AS ASK_LEVELS
FROM STREAM_POLYMARKET_BOOKS b LEFT JOIN sides s ON s.RECEIVED_UTC = b.RECEIVED_UTC AND s.TOKEN_ID = b.TOKEN_ID;

-- Start the loads. The GDELT task's first run copies the whole history and takes a while; start it through the
-- task and not with a CALL beside it, because two copies running at once can load a file twice.
ALTER TASK LOAD_COLLECTOR_STREAMS_EVERY_30_MIN RESUME;
ALTER TASK LOAD_GDELT_NFL_EVERY_30_MIN RESUME;
ALTER TASK REFRESH_GDELT_NEWS_HOURLY RESUME;
CALL LOAD_COLLECTOR_STREAMS();
EXECUTE TASK LOAD_GDELT_NFL_EVERY_30_MIN;
ALTER EXTERNAL TABLE GDELT_NEWS REFRESH;
