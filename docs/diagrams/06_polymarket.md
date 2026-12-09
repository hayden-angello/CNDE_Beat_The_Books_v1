# 06. Polymarket: mvm-polymarket and its five streams

Every request goes through `request_json`: a 429, a 5xx or a failed connection is waited out 1, 2, then 4 s
(or the Retry-After, up to 30 s) and asked again, 4 tries in all, 30 s timeout.

## A. The polled streams: events, markets, order books

```mermaid
flowchart TD
    gamma["gamma-api.polymarket.com/events<br/>tag nfl, 50 events a page"]
    clob["clob.polymarket.com/books<br/>POST, up to 500 token ids"]
    held{"a stream it writes has<br/>12 parts waiting to upload?"}
    openPass("open pass: closed=false,<br/>300 s after the last pass ended")
    closedPass("closed pass: closed in the last 3 days,<br/>newest first, every 3600 s")
    pages("page by offset until an empty page;<br/>fails past 400 pages or if the offset is ignored")
    accept{"listed at least half the events<br/>of the last accepted pass?"}
    tokens("book tokens: the first outcome token<br/>of each market with an open book")
    changed{"event or market new, or its<br/>fingerprint changed since written?"}
    booksPass("books pass every 300 s, after the first open pass:<br/>batches of 500, 0.2 s apart")
    failedPass("a failed pass is logged and<br/>tried again after 30 s")
    wEvents("PartWriter polymarket_events")
    wMarkets("PartWriter polymarket_markets")
    wBooks("PartWriter polymarket_books")
    lEvents[("landing/polymarket_events<br/>received_at, event without its markets")]
    lMarkets[("landing/polymarket_markets<br/>received_at, event_id, event_slug, market: whole")]
    lBooks[("landing/polymarket_books<br/>received_at, book: bids, asks as returned")]

    held -->|"no"| openPass
    held -->|"no"| closedPass
    held -->|"no"| booksPass
    gamma --> pages
    openPass --> pages
    closedPass --> pages
    pages -->|"open: every event and market"| wEvents
    pages -->|"open"| wMarkets
    pages -->|"open, at the end of the list"| accept
    accept -->|"yes"| tokens
    accept -->|"no: keep the old tokens, believed on the 3rd such pass"| tokens
    pages -->|"closed"| changed
    changed -->|"yes"| wEvents
    changed -->|"yes"| wMarkets
    tokens --> booksPass
    clob --> booksPass --> wBooks
    pages -.-> failedPass
    wEvents --> lEvents
    wMarkets --> lMarkets
    wBooks --> lBooks
```

`TAG`, `EVENTS_PER_PAGE` 50, `MAX_PAGES_PER_PASS` 400, `MARKETS_EVERY_SECONDS` 300, `CLOSED_EVERY_SECONDS` 3600,
`CLOSED_LOOKBACK_SECONDS` 3 days, `BOOKS_EVERY_SECONDS` 300, `BOOKS_PER_REQUEST` 500, `BOOKS_PAUSE_SECONDS` 0.2,
`RETRY_SECONDS` 30, `SHORT_PASSES_REFUSED_IN_A_ROW` 2 and `MAX_PARTS_WAITING` 12 are in `stream/polymarket.py`.
The hourly pass over closed events also stops at the first event that closed before the 3-day window. A market
line joins its event line on `event_id, received_at`. Polymarket's CDN keeps each page 300 s, so a pass
can show prices up to 5 minutes old.

## B. The two trade tapes: polymarket_trades and polymarket_fills

```mermaid
flowchart TD
    data["data-api.polymarket.com/v2/trades<br/>newest 1000 rows and a cursor to older ones"]
    views("two followers: takerOnly=true is trades,<br/>takerOnly=false is fills, one row per wallet")
    position[("_state/polymarket_trades_position<br/>_state/polymarket_fills_position")]
    start("start: a position saved? wait 120 s handover,<br/>read it again; none or in the future: 600 s back")
    held{"12 parts of this tape<br/>waiting to upload?"}
    walk("every 30 s: walk back from the newest row,<br/>pages 0.2 s apart, to the saved second;<br/>at most 1000 pages")
    order{"a page begins later than the one before ended,<br/>or the same cursor came back?"}
    discard("nothing from this read is written;<br/>retried from the same second")
    ended{"tape ended before the saved second?<br/>believed only on the 3rd read in a row"}
    settle("keep whole seconds after the saved one and<br/>at least 60 s behind the newest row or the clock;<br/>each row filed under the median of its neighbours' seconds")
    fields("line: received_at and 14 KEPT_TRADE_FIELDS;<br/>profile fields dropped, unknown fields counted")
    writer("PartWriter, written oldest first;<br/>a part closes only between two seconds")
    flush("flush every 2 s, one at a time: close at 300 s or 64 MiB,<br/>upload each stream's parts oldest first")
    save("save position: newest landed second,<br/>never moved back if a later one is stored")
    landed[("landing/polymarket_trades, landing/polymarket_fills<br/>proxy_wallet, side, token_id, condition_id, size, price,<br/>timestamp, title, slug, icon, event_slug, outcome,<br/>outcome_index, transaction_hash")]
    load("LOAD_COLLECTOR_STREAMS every 30 min;<br/>views keep one part per tape second")

    position --> start --> held
    held -->|"no"| walk
    data --> views --> walk
    walk --> order
    order -->|"yes"| discard
    order -->|"no"| ended
    ended -->|"not yet believed"| discard
    ended -->|"reached the position, or believed"| settle
    settle --> fields --> writer --> flush
    flush --> landed
    flush --> save --> position
    landed --> load
```

**How to read this:** a read that reaches the 1,000-page cap before the saved second is still written and the
position moves on; the trades between are not captured and the gap is logged. Rows have no id and true repeats exist, so no second is ever read for writing twice; if a
restart writes a second into two parts, each part holds a full copy and the Snowflake views `POLYMARKET_TRADES` and
`POLYMARKET_FILLS` keep the rows of one part. Constants in `stream/polymarket.py`: `PAGE_SIZE` 1000,
`PAGE_PAUSE_SECONDS` 0.2, `TRADES_POLL_SECONDS` 30, `SETTLE_SECONDS` 60, `FIRST_READ_SECONDS` 600, `HANDOVER_SECONDS`
120, `MAX_CATCH_UP_PAGES` 1000, `ENDS_REFUSED_IN_A_ROW` 2, `CLOCK_SLACK_SECONDS` 120, `FLUSH_EVERY_SECONDS` 2,
`KEPT_TRADE_FIELDS`, `PROFILE_FIELDS`. Part limits come from `PART_SECONDS=300` (`cloud/deploy.sh polymarket`) and
`stream/sink.py`; the views are in `sql/snowflake/collector_ingest.sql`.
