-- requires: raw.stream_kalshi_trades
-- Every trade on every Kalshi market, from the public trade tape (stream/kalshi_trades.py). In its own
-- file so the other streams' views still build where the trade stream has not been loaded.

-- The capture reads a couple of seconds of tape twice on every poll and after a restart, and drops the
-- ids it has already written; a part delivered twice around a restart can still repeat a trade, so each
-- trade_id is kept once. A contract pays $1, so contracts are also the dollars at stake on both sides.
-- The window is split by created_utc as well: a repeated trade carries the same created_utc (checked on 9
-- December 2026: no trade_id in 106 million rows has two), so the rows kept are the same, and a filter on
-- created_utc can now skip files (198 of 957 partitions read for one day; all 957 before).
CREATE OR REPLACE VIEW stg.kalshi_trades AS
SELECT trade_id, ticker,
       SPLIT_PART(ticker, '-', 1) AS series,
       ticker LIKE 'KXNFL%' AS is_nfl,
       created_utc, received_utc,
       yes_price, no_price, contracts,
       taker_side, taker_book_side, taker_outcome_side, is_block_trade
FROM raw.stream_kalshi_trades
QUALIFY ROW_NUMBER() OVER (PARTITION BY trade_id, created_utc ORDER BY received_utc) = 1;
