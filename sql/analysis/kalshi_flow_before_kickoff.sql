-- requires: raw.kalshi_trades_history
-- What did order flow look like before the price the model is compared with? One row per settled market in
-- mart.fact_market_snapshot with at least one trade strictly before its snapshot_utc; only those trades are
-- used, because a bet is placed at the snapshot's price. Late means the 3 hours before the snapshot (it is 0 to
-- 60 minutes before kickoff, so the window holds the inactives news). A large trade is 500 contracts or more,
-- about the 95th percentile of trade size before the snapshot in every family. Features, NULL when their window
-- has no trades: flow_trades and flow_log_contracts (ln of 1 + contracts) measure activity; flow_net_taker is
-- contracts takers bought on yes minus on no, over all contracts (-1 to 1), and flow_net_taker_late the same
-- over late trades; flow_net_large the same over large trades; flow_late_drift is the last traded yes price
-- minus the contract-weighted price of trades before the late window (needs trades on both sides of its
-- start); flow_last_vs_mid is the last traded yes price minus the snapshot's mid (market_prob).
WITH trades AS (
    SELECT s.ticker, t.trade_id, t.created_utc, t.yes_price, t.contracts,
           IFF(t.taker_side = 'yes', t.contracts, -t.contracts) AS signed_contracts,
           t.created_utc >= DATEADD('hour', -3, s.snapshot_utc) AS is_late
    FROM mart.fact_market_snapshot s
    JOIN raw.kalshi_trades_history t ON t.ticker = s.ticker AND t.created_utc < s.snapshot_utc
),
last_trade AS (
    SELECT ticker, yes_price AS last_price
    FROM trades
    QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY created_utc DESC, trade_id DESC) = 1
),
by_market AS (
    SELECT ticker,
           COUNT(*) AS flow_trades,
           LN(1 + SUM(contracts)) AS flow_log_contracts,
           SUM(signed_contracts) / NULLIF(SUM(contracts), 0) AS flow_net_taker,
           SUM(IFF(is_late, signed_contracts, NULL)) / NULLIF(SUM(IFF(is_late, contracts, NULL)), 0)
             AS flow_net_taker_late,
           SUM(IFF(contracts >= 500, signed_contracts, NULL)) / NULLIF(SUM(IFF(contracts >= 500, contracts, NULL)), 0)
             AS flow_net_large,
           SUM(IFF(is_late, NULL, yes_price * contracts)) / NULLIF(SUM(IFF(is_late, NULL, contracts)), 0)
             AS early_vwap,
           MAX(IFF(is_late, 1, 0)) AS has_late_trade
    FROM trades
    GROUP BY ticker
)
SELECT s.ticker, s.family, s.season, s.week, s.liquid,
       b.flow_trades, b.flow_log_contracts, b.flow_net_taker, b.flow_net_taker_late, b.flow_net_large,
       IFF(b.has_late_trade = 1, l.last_price - b.early_vwap, NULL) AS flow_late_drift,
       l.last_price - s.market_prob AS flow_last_vs_mid
FROM by_market b
JOIN last_trade l ON l.ticker = b.ticker
JOIN mart.fact_market_snapshot s ON s.ticker = b.ticker
ORDER BY s.ticker;
