-- requires: raw.stream_kalshi_trades
-- How much trades on Kalshi, and how fast? One row per UTC hour, over every trade on every market from the
-- live trade tape: trades, contracts (a contract pays $1, so also dollars at stake), the NFL share, and
-- trades per second averaged over the hour and at its busiest minute.
WITH minutes AS (
    SELECT DATE_TRUNC('minute', created_utc) AS minute_utc,
           COUNT(*) AS trades,
           SUM(contracts) AS contracts,
           SUM(CASE WHEN is_nfl THEN 1 ELSE 0 END) AS nfl_trades,
           SUM(CASE WHEN is_nfl THEN contracts ELSE 0 END) AS nfl_contracts
    FROM stg.kalshi_trades
    GROUP BY 1
)
SELECT DATE_TRUNC('hour', minute_utc) AS hour_utc,
       SUM(trades) AS trades,
       SUM(contracts) AS contracts,
       SUM(nfl_trades) AS nfl_trades,
       SUM(nfl_contracts) AS nfl_contracts,
       SUM(nfl_trades) * 1.0 / SUM(trades) AS nfl_share_of_trades,
       SUM(trades) / (COUNT(*) * 60.0) AS mean_trades_per_second,
       MAX(trades) / 60.0 AS peak_trades_per_second,
       COUNT(*) AS minutes_with_trades
FROM minutes
GROUP BY DATE_TRUNC('hour', minute_utc)
ORDER BY hour_utc DESC;
