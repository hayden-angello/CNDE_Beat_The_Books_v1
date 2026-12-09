# 04. A season of Kalshi trades: the one-time job mvm-kalshi-history

```mermaid
flowchart TD
    trigger{{"cloud/deploy.sh kalshi-history [since]<br/>1 task, 2 GiB, 24 h timeout, 3 retries"}}
    args("series KXNFLGAME, KXNFLRSHYDS, KXNFLRECYDS;<br/>settled markets closed on or after 2025-08-01")
    api["Kalshi REST API<br/>/markets, /historical/markets,<br/>/markets/trades, /historical/trades"]
    client("Client: one call at a time, 25% of the 200 tokens/s refill,<br/>at most 4 calls/s; /markets/trades and lists 50 tokens,<br/>/historical/trades 10; waits longer under 300 tokens left")
    retry("429, 5xx, network: wait 5, 10, 20, 40, 80, then 120 s,<br/>12 tries, Retry-After up to 300 s; other 4xx: 3 tries")
    saved{"a list saved for<br/>these arguments?"}
    listing("list each tier: /markets status=settled and<br/>/historical/markets, 1000 a page; drop markets never traded")
    twice{"second read, 999 a page,<br/>names every market of the first?"}
    skipSeries("series not read, exit code 1;<br/>the next series is still read")
    pinned[("_state/kalshi_trades_history/series.markets<br/>the pinned list of markets")]
    progress[("_state/kalshi_trades_history/series<br/>finished index, failed list, failed_times, counts")]
    market("next market after the finished index")
    tier("page its trades from the tier that lists it,<br/>1000 a page, cursor; cap set by its volume")
    adds{"contracts add up to volume_fp,<br/>within 0.01?"}
    other("read the other tier too,<br/>skipping trade_ids already written")
    short{"still more than 1% short?"}
    failed("on the failed list; after 3 counted failures<br/>left for a person and named in the summary")
    part("PartWriter kalshi_trades_history<br/>the same line builder as kalshi_trades")
    checkpoint("checkpoint when a part is due or a market fails:<br/>land the part, then save progress")
    landed[("landing/kalshi_trades_history/dt=/hr=/*.jsonl.gz<br/>plus manifest; filed under the day it was read")]
    stop("5 failures in a row: stop with exit 1,<br/>the next run resumes from progress")
    again("after the pass: read failed markets again;<br/>exit 0 only when none is left")
    load("Snowflake LOAD_COLLECTOR_STREAMS every 30 min;<br/>view KALSHI_TRADES_HISTORY keeps one row per trade_id")

    trigger --> args --> saved
    saved -->|"yes: reuse it"| pinned
    saved -->|"no"| listing
    api --- client
    client --- retry
    client --> listing
    listing --> twice
    twice -->|"yes: saved"| pinned
    twice -->|"no"| skipSeries
    pinned --> market
    progress --> market
    market --> tier
    client --> tier
    tier --> part
    tier --> adds
    adds -->|"yes"| market
    adds -->|"no"| other --> short
    short -->|"no: counted as read, gap noted"| market
    short -->|"yes"| failed
    failed --> checkpoint
    failed -.-> stop
    part --> checkpoint
    checkpoint --> landed
    checkpoint --> progress
    market -->|"list finished"| again
    landed --> load
```

**How to read this:** progress is saved only after the part holding its trades has landed, so a stop can repeat
trades but never skip them; a re-read market lands its trades twice, which the Snowflake view removes.

All numbers are constants in `ingest/kalshi_trades_history.py`: `BUCKET_TOKENS` 600, `REFILL_PER_SECOND` 200,
`BUDGET_SHARE` 0.25, `MAX_CALLS_PER_SECOND` 4, `LOW_WATER` 300, `PATH_COST`, `MAX_ATTEMPTS` 12, `REFUSED_ATTEMPTS` 3,
`BACKOFF_FIRST_SECONDS` 5, `BACKOFF_MAX_SECONDS` 120, `RETRY_AFTER_MAX_SECONDS` 300, `FAILURES_IN_A_ROW_TO_STOP` 5,
`MARKET_FAILURES_TO_LEAVE` 3, `VOLUME_TOLERANCE` 0.01, `SHORT_SHARE` 0.01, `LISTING_PAGE_SIZE` 1000 and
`SECOND_LISTING_PAGE_SIZE` 999. The series default is `SERIES` in `ingest/kalshi_backfill.py`; the job settings are
the `kalshi-history` step in `cloud/deploy.sh`; the view is in `sql/snowflake/collector_ingest.sql`.
