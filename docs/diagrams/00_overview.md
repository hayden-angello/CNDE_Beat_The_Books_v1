# 00. The whole system, end to end

Shapes in every diagram: square boxes are outside data sources, rounded boxes are our processes
(services, jobs, procedures), cylinders are storage (bucket prefixes, tables, files), hexagons are
triggers (timers, tasks, a person running a script). Labels on arrows are cadences or the step that moves the data.

## A. Collect: every source, its collector, and where it lands in the bucket

```mermaid
flowchart LR
    subgraph sources["Data sources"]
        sJet["Bluesky Jetstream<br/>4 hosts, us-east and us-west"]
        sRelay["Bluesky relay firehose<br/>bsky.network"]
        sKal["Kalshi REST API<br/>api.elections.kalshi.com"]
        sGd["GDELT Web News NGrams<br/>data.gdeltproject.org"]
        sPm["Polymarket Gamma, CLOB, Data API"]
        sNfl["nflverse and ffverse releases<br/>github.com"]
        sOdds["The Odds API v4"]
        sMet["Open-Meteo forecast and archive"]
    end
    subgraph collectors["Collectors on Cloud Run, and their timers"]
        cCap("mvm-capture<br/>service, always on")
        cFh("mvm-firehose<br/>service, always on")
        cNews("mvm-news<br/>service, always on")
        cHist("mvm-news-history, mvm-news-whole<br/>one-time jobs, 16 tasks each")
        cPm("mvm-polymarket<br/>service, always on")
        cKh("mvm-kalshi-history<br/>one-time job, 1 task")
        cRef("mvm-refresh<br/>job")
        tSched{{"Cloud Scheduler<br/>4 timers, Chicago time"}}
    end
    subgraph bucket["The bucket"]
        lBsky[("landing/bluesky<br/>landing/bluesky_nfl")]
        lFh[("landing/bluesky_firehose")]
        lKal[("landing/kalshi_quotes<br/>kalshi_market_details, kalshi_trades")]
        lKh[("landing/kalshi_trades_history")]
        lGd[("landing/gdelt_news<br/>landing/gdelt_nfl")]
        lPm[("landing/polymarket_events, _markets,<br/>_books, _trades, _fills")]
        lLake[("lake/landing<br/>nflverse, kalshi, odds_api, weather")]
    end

    sJet -->|"WebSocket, continuous"| cCap
    sKal -->|"quotes 15 s, trades 2 s, settled 1 h"| cCap
    sRelay -->|"WebSocket, continuous"| cFh
    sGd -->|"a pass, then 5 min rest"| cNews
    sGd -->|"one-time history"| cHist
    sPm -->|"polls 5 min, tapes 30 s"| cPm
    sKal -->|"one-time, markets closed since 2025-08-01"| cKh
    tSched -->|"board, close, full"| cRef
    sNfl --> cRef
    sOdds -->|"board and close modes"| cRef
    sMet --> cRef
    sKal -->|"full mode: markets, hourly candles"| cRef

    cCap -->|"parts every 5 min"| lBsky
    cCap -->|"parts every 5 min"| lKal
    cFh -->|"parts every 5 min"| lFh
    cNews -->|"one part per GDELT file"| lGd
    cHist -->|"one part per GDELT file"| lGd
    cPm -->|"parts every 5 min"| lPm
    cKh -->|"parts every 5 min or 64 MiB"| lKh
    cRef -->|"synced after every step"| lLake
```

Every collector writes gzip parts under `landing/<stream>/dt=/hr=/` and one manifest per part under
`landing/_manifests/<stream>/dt=/`. Parts are JSON lines, with two exceptions: the firehose's `.frames.gz` (a 4-byte
length, then the CBOR message) and `gdelt_news` (GDELT's published file, byte for byte). `mvm-capture`,
`mvm-firehose` and `mvm-polymarket` close a part at 300 s (`PART_SECONDS=300` in `cloud/deploy.sh`) or 64 MiB
(`part_seconds`, `part_bytes` in `PartWriter`, `stream/sink.py`); `mvm-kalshi-history` uses the same limits from
`PartWriter`'s defaults; the GDELT collectors land one part per GDELT file.
Cadences: `KALSHI_INTERVAL` 15 s (`stream/service.py`), `POLL_SECONDS` 2 s (`stream/kalshi_trades.py`),
`SETTLED_EVERY_SECONDS` 3600 (`stream/kalshi.py`), `LIVE_POLL_SECONDS` 300 (`stream/gdelt.py`),
`MARKETS_EVERY_SECONDS`/`BOOKS_EVERY_SECONDS` 300 and `TRADES_POLL_SECONDS` 30 (`stream/polymarket.py`).
The four timers and their modes are the `JOBS` list in `cloud/deploy.sh schedule` (detail in `07_batch_ingest.md`).

## B. Process and serve: from the bucket to Snowflake, the lake pipeline, the dashboard

```mermaid
flowchart LR
    subgraph bucket["The bucket"]
        bSlim[("landing slim streams<br/>bluesky_nfl, kalshi_quotes,<br/>kalshi_trades, kalshi_market_details")]
        bJet[("landing/bluesky")]
        bNews[("landing/gdelt_news")]
        bNew[("landing new streams<br/>polymarket_*, gdelt_nfl, kalshi_trades_history")]
        bFh[("landing/bluesky_firehose")]
        bDer[("derived/bluesky_feed_hourly")]
        bLake[("lake/landing, lake/data")]
    end
    jDec("mvm-firehose-decode job<br/>run by hand")
    jScan("mvm-player-scan job<br/>run by hand")
    subgraph tasks["Snowflake tasks"]
        tLs{{"LOAD_STREAMS<br/>every 30 min"}}
        tLc{{"LOAD_COLLECTOR_STREAMS, LOAD_GDELT_NFL<br/>every 30 min"}}
        tExt{{"external table refresh<br/>every 60 min"}}
    end
    subgraph lake["Lake pipeline inside mvm-refresh"]
        pSil("pipeline.silver, pipeline.odds<br/>Silver parquet")
        pMod("pipeline.features, pipeline.gold<br/>game and yards models")
        pBoard("pipeline.board<br/>edge board")
        pExp("warehouse.export<br/>up to 16 stage parquet files")
    end
    legacy("capture.py and pipeline.bluesky<br/>laptop, legacy")
    pg[("Cloud SQL<br/>operational store")]
    subgraph sf["Snowflake MARKET_VS_MODEL"]
        sfRaw[("RAW")]
        sfStg[("STG views")]
        sfMart[("MART star schema")]
    end
    duck[("local DuckDB<br/>data/warehouse.duckdb")]
    app("Streamlit mvm-app: Edge board, Scorecard,<br/>Model vs. market, Whale watcher,<br/>Data and pipeline, Ask the warehouse")
    mcp("MCP server, read-only<br/>list_tables, describe_table, list_questions,<br/>ask, edge_board, run_sql")
    rep("reports<br/>pipeline.results, evaluation/*")

    bFh --> jDec
    bJet --> jDec
    jDec --> bDer
    bJet --> jScan
    bSlim --> tLs
    bDer --> tLs
    bNew --> tLc
    bJet --> tExt
    bNews --> tExt
    tLs -->|"COPY INTO"| sfRaw
    tLc -->|"COPY INTO"| sfRaw
    tExt -->|"read in place"| sfRaw
    bLake --> pSil --> pMod --> pBoard
    pSil --> pExp
    pMod --> pExp
    legacy -.-> pExp
    pBoard -->|"oltp.load, at the end of every run"| pg
    pg -->|"quotes and picks"| pExp
    pExp -->|"warehouse.build, every refresh"| sfRaw
    sfRaw --> sfStg --> sfMart
    sfMart --> app
    sfMart --> mcp
    pMod -->|"Gold and Silver parquet"| rep
    sfMart -->|"tone and trade-flow reports only"| rep
    sfRaw -->|"whale watcher, trade tape"| app
    sfRaw -->|"run_sql"| mcp
    app -.->|"track a pick"| pg
    pExp -.->|"local build"| duck
    bSlim -.->|"warehouse.stream_load"| duck
```

Snowflake copies the slim streams on 30-minute tasks and reads the two largest in place as external tables refreshed
hourly (`SCHEDULE` in `sql/snowflake/stream_ingest.sql` and `collector_ingest.sql`); the raw firehose is never loaded,
only its decoded hourly counts (in the SQL file; not yet live on 9 December, see `08_snowflake_loads.md`). Every `mvm-refresh` run rebuilds the batch side in full: up to 16 stage files (the builders in `TABLES` in
`warehouse/export.py`) replace RAW, then `sql/staging` and `sql/mart` run (`LAYERS` in `warehouse/build.py`). The same
SQL runs on local DuckDB through sqlglot (`warehouse/engine.py`): the app and the MCP server take the target from `WAREHOUSE_TARGET`, `warehouse.build` from
`--target`. `oltp.load` runs only when `OLTP_URL` is set. The market, yardage and game reports read the lake's
parquet files; only the tone and trade-flow reports query the warehouse. Tabs: the `st.tabs`
list in `app/streamlit_app.py`; MCP tools: the functions in `mcp_server/server.py`.
