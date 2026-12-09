# 03. Kalshi inside mvm-capture: quotes, market details and settlements, the trade tape

```mermaid
flowchart TD
    api["Kalshi REST API, public, no key<br/>api.elections.kalshi.com/trade-api/v2"]
    get("kalshi.get: on HTTP 429 wait 1, 2, 4, 8, 16 s;<br/>5 tries, 15 s timeout")
    subgraph quotes["Loop 1: quote poll"]
        poll("every 15 s, for each of 32 series:<br/>GET /markets status=open, 1000 a page")
        quoteLine("one slim line per market per poll")
        stale{"this ticker's details<br/>last written 1 h ago or more?"}
    end
    subgraph settle["Loop 2: settlements"]
        settled("every 1 h, for each series:<br/>GET /markets status=settled, min_settled_ts;<br/>first ask 8 days back, later asks from the last ask minus 2 h;<br/>1 s pause between series")
        fresh{"ticker already written<br/>since this start?"}
    end
    subgraph tape["Loop 3: trade tape"]
        start("start: resume from the saved position,<br/>at most 24 h back; none saved: now")
        tradesRead("every 2 s: GET /markets/trades, every market,<br/>min_ts from position minus 2 s, window at most 60 s,<br/>1000 a page, follow the cursor")
        dedup("drop trade_ids already written;<br/>write the rest oldest first")
    end
    position[("_state/kalshi_trades_position<br/>newest trade time in the last landed part")]
    wQuotes("PartWriter kalshi_quotes")
    wDetails("PartWriter kalshi_market_details")
    wTrades("PartWriter kalshi_trades")
    flush("flusher every 2 s: close a part at 300 s or 64 MiB;<br/>each stream's parts upload oldest first, part then manifest;<br/>a failed upload stays first in line")
    lQuotes[("landing/kalshi_quotes<br/>received_at, series, ticker, status, updated_time,<br/>yes_bid, yes_ask, no_bid, no_ask, last_price,<br/>yes_bid_size, yes_ask_size, volume, volume_24h, open_interest")]
    lDetails[("landing/kalshi_market_details<br/>received_at, series, market: the full object,<br/>result filled in once settled")]
    lTrades[("landing/kalshi_trades<br/>received_at, trade_id, ticker, created_time, taker_side,<br/>taker_book_side, taker_outcome_side, is_block_trade,<br/>yes_price, no_price, contracts")]
    load("Snowflake LOAD_STREAMS every 30 min: STREAM_KALSHI_QUOTES,<br/>STREAM_KALSHI_MARKET_DETAILS, STREAM_KALSHI_TRADES")

    api --- get
    get --> poll
    get --> settled
    get --> tradesRead
    poll --> quoteLine --> wQuotes
    poll --> stale
    stale -->|"yes: full object"| wDetails
    settled --> fresh
    fresh -->|"no: full object"| wDetails
    position --> start --> tradesRead --> dedup --> wTrades
    wQuotes --> flush
    wDetails --> flush
    wTrades --> flush
    flush --> lQuotes
    flush --> lDetails
    flush --> lTrades
    flush -->|"after a kalshi_trades part lands"| position
    lQuotes --> load
    lDetails --> load
    lTrades --> load
```

**How to read this:** three independent loops share one HTTP helper and one flusher. A failed poll or read is
logged and the loop carries on: the quote poll skips that series until the next sweep, the tape re-reads from the
same point, the settlement loop asks that series again next hour from the same point.

The 32 series are `DEFAULT_SERIES` and the 15 s is `KALSHI_INTERVAL` in `stream/service.py`. `QUOTE_FIELDS`,
`DETAILS_EVERY_SECONDS` 3600, `SETTLED_EVERY_SECONDS` 3600, `SETTLED_LOOKBACK_SECONDS` 8 days,
`SETTLED_OVERLAP_SECONDS` 2 h, `SETTLED_PAUSE_SECONDS` 1.0 and the backoff in `get` are in `stream/kalshi.py`.
`POLL_SECONDS` 2.0, `OVERLAP_SECONDS` 2, `WINDOW_SECONDS` 60, `MAX_CATCH_UP_SECONDS` 24 h, `PAGE_SIZE` 1000 and
`POSITION_KEY` are in `stream/kalshi_trades.py`. The settled set lives in memory only, so a restart writes the last
8 days of results again; `stg.kalshi_trades` keeps one row per `trade_id`.
