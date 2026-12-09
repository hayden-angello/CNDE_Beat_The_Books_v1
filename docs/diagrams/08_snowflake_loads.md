# 08. Snowflake: stream loads, external tables, and the batch build

All objects live in database `MARKET_VS_MODEL`, run on warehouse `MVM_WH` (XSMALL, auto-suspend 60 s), loaded as
role `MVM_LOADER` and read as `MVM_READER` (`cloud/snowflake_setup.sql`).

## A. The live streams: stages, tasks, procedures, tables, views

```mermaid
flowchart LR
    integ("storage integration MVM_GCS<br/>reads the bucket")
    stStream[("stage STREAM_STAGE<br/>bucket landing/, JSONL_GZ")]
    stDerived[("stage DERIVED_STAGE<br/>bucket derived/, JSONL_GZ")]
    tLoad{{"LOAD_STREAMS_EVERY_30_MIN"}}
    pLoad("LOAD_STREAMS: 5 COPY INTO,<br/>only .jsonl.gz files, ON_ERROR = CONTINUE")
    tColl{{"LOAD_COLLECTOR_STREAMS_EVERY_30_MIN"}}
    pColl("LOAD_COLLECTOR_STREAMS: 6 COPY INTO")
    tGdelt{{"LOAD_GDELT_NFL_EVERY_30_MIN"}}
    pGdelt("LOAD_GDELT_NFL: 1 COPY INTO,<br/>its own task: the first run copies the history")
    tFire{{"REFRESH_FIREHOSE_HOURLY"}}
    tNews{{"REFRESH_GDELT_NEWS_HOURLY"}}
    rLive[("STREAM_BLUESKY_NFL, STREAM_KALSHI_QUOTES,<br/>STREAM_KALSHI_TRADES, STREAM_KALSHI_MARKET_DETAILS")]
    rFeed[("STREAM_BLUESKY_FEED_HOURLY")]
    rColl[("STREAM_KALSHI_TRADES_HISTORY, STREAM_POLYMARKET_TRADES,<br/>_FILLS, _EVENTS, _MARKETS, _BOOKS")]
    rGdelt[("STREAM_GDELT_NFL")]
    xFire[("external table BLUESKY_FIREHOSE<br/>over landing/bluesky, the Jetstream copy;<br/>partitioned by DT, HR from the path")]
    xNews[("external table GDELT_NEWS<br/>over landing/gdelt_news; DT, HR")]
    vColl[("RAW views: KALSHI_TRADES_HISTORY one per trade_id,<br/>POLYMARKET_TRADES and _FILLS one part per second,<br/>POLYMARKET_BOOK_TOP best bid, ask, depth")]
    stg[("STG views: bluesky_nfl_posts, kalshi_live_quotes,<br/>kalshi_trades, kalshi_live_markets")]
    check("warehouse/check.py: stream checks on all 12 tables,<br/>feeds check on the hourly counts")

    integ --> stStream
    integ --> stDerived
    tLoad -->|"every 30 min"| pLoad
    tColl -->|"every 30 min"| pColl
    tGdelt -->|"every 30 min"| pGdelt
    stStream --> pLoad
    stDerived --> pLoad
    stStream --> pColl
    stStream --> pGdelt
    pLoad --> rLive
    pLoad --> rFeed
    pColl --> rColl
    pGdelt --> rGdelt
    tFire -->|"every 60 min"| xFire
    tNews -->|"every 60 min"| xNews
    stStream --> xFire
    stStream --> xNews
    rColl --> vColl
    rLive --> stg
    rLive --> check
    rColl --> check
    rGdelt --> check
    rFeed --> check
```

`COPY INTO` keeps Snowflake's own load history, so each part is loaded once; a file whose contents change (a
re-decoded hour) is loaded again, which is why the feed table carries `RUN_ID`
and `DECODED_AT`; the check keeps the rows with the newest `DECODED_AT`. Schedules are `SCHEDULE = '30 MINUTE'`
and `'60 MINUTE'` in `sql/snowflake/stream_ingest.sql` and `sql/snowflake/collector_ingest.sql`; external tables use
`AUTO_REFRESH = FALSE`, hence the hourly refresh tasks. `landing/bluesky_firehose` (CBOR) and every `_manifests/` file
are never loaded: no COPY and no external table reads those folders. The new streams have RAW views only: no STG or MART file reads them yet.

**Live on 9 December:** the diagram follows the SQL files. The `LOAD_STREAMS` procedure running in Snowflake still
had four copies and `STREAM_BLUESKY_FEED_HOURLY` had no rows; the fifth copy is applied when the file is run again.

## B. The batch build: stage files to RAW, STG and MART

```mermaid
flowchart LR
    export("warehouse.export<br/>from Silver, Gold, features, board history,<br/>or the operational store for quotes and picks")
    stage[("data/warehouse_stage/*.parquet<br/>up to 16 files")]
    loadRaw("Warehouse.load_raw: CREATE OR REPLACE TABLE,<br/>COPY from GCS_STAGE if SNOWFLAKE_STAGE is set,<br/>else PUT to the table stage")
    rawBatch[("RAW batch tables: nfl_games, nfl_stadiums, nfl_rosters_weekly,<br/>nfl_player_stats, nfl_injuries, kickoff_weather, calendar_dates,<br/>kalshi_markets, kalshi_candles, odds_quotes, board_picks,<br/>bluesky_team_mentions, model_game_features, model_player_features,<br/>model_market_predictions, model_game_predictions")]
    rawStream[("RAW stream tables<br/>from diagram A")]
    requires{"each SQL file: are the tables<br/>in its requires line loaded?"}
    stgBatch[("stg.roster_week, stg.kalshi_candles,<br/>stg.player_game_status")]
    stgStream[("stg.bluesky_nfl_posts, stg.kalshi_live_quotes,<br/>stg.kalshi_trades, stg.kalshi_live_markets")]
    dims[("MART dimensions: dim_team, dim_date, dim_game,<br/>dim_player SCD2, dim_market, dim_market_live, dim_book")]
    facts[("MART facts: fact_player_game, fact_market_price,<br/>fact_market_snapshot, fact_prop_quote, fact_pick,<br/>fact_team_mention, fact_kickoff_weather")]
    liveFacts[("MART live facts: fact_team_buzz,<br/>fact_live_quote")]
    checks("warehouse.check: source, oltp, load, stream,<br/>feeds, model, python reconciliation")
    analysis("sql/analysis: 20 named queries<br/>read by the app, MCP server and reports")
    whales("warehouse/whales.py: the whale watcher,<br/>queries on stream_kalshi_trades<br/>and stream_kalshi_market_details")

    export --> stage --> loadRaw --> rawBatch
    rawBatch --> requires
    rawStream --> requires
    requires -->|"staging layer"| stgBatch
    requires -->|"staging layer"| stgStream
    requires -->|"mart layer"| dims
    stgBatch --> dims
    stgBatch --> facts
    dims --> facts
    stgStream --> liveFacts
    dims --> liveFacts
    stgStream -->|"kalshi_live_markets"| dims
    facts --> analysis
    liveFacts --> analysis
    rawStream -->|"trade flow"| analysis
    rawStream --> whales
    facts --> checks
```

**How to read this:** the batch side is rebuilt in full on every `warehouse.build` run (every `mvm-refresh`); the
stream tables are only appended to by the tasks above and the build reads them in place. Layers run in `LAYERS`
order and files by name (`warehouse/build.py`); a file whose `-- requires:` table is missing is skipped and reported.
The stage tables are the 16 builders in `TABLES` in `warehouse/export.py` (one with no input writes no file); `load_raw` and `SNOWFLAKE_STAGE` are in `warehouse/engine.py`;
the check kinds are listed in `warehouse/check.py`; the queries are `sql/analysis/*.sql` via `warehouse/queries.py`.
