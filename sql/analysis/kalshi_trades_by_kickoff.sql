-- requires: raw.stream_kalshi_trades
-- When do NFL Kalshi trades happen, relative to kickoff? One row per 15-minute window from 24 hours before
-- kickoff to 4 hours after, averaged per game: trades and contracts (a contract pays $1, so also dollars at
-- stake) on every NFL market with a known game. Only games the trade tape covers from end to end count, so
-- every window averages over the same games.
WITH covered AS (
    SELECT g.game_key, g.kickoff_utc
    FROM mart.dim_game g
    WHERE g.kickoff_utc >= (SELECT DATEADD('hour', 24, MIN(created_utc)) FROM stg.kalshi_trades)
      AND g.kickoff_utc <= (SELECT DATEADD('hour', -4, MAX(created_utc)) FROM stg.kalshi_trades)
),
trades AS (
    SELECT c.game_key, t.contracts,
           CAST(FLOOR(DATEDIFF('second', c.kickoff_utc, t.created_utc) / 900.0) AS INT) * 15 AS minutes_from_kickoff
    FROM stg.kalshi_trades t
    JOIN mart.dim_market m ON m.ticker = t.ticker
    JOIN covered c ON c.game_key = m.game_key
    WHERE t.is_nfl
      AND DATEDIFF('second', c.kickoff_utc, t.created_utc) BETWEEN -24 * 3600 AND 4 * 3600 - 1
)
SELECT minutes_from_kickoff,
       (SELECT COUNT(*) FROM covered) AS games,
       COUNT(*) * 1.0 / (SELECT COUNT(*) FROM covered) AS trades_per_game,
       SUM(contracts) / (SELECT COUNT(*) FROM covered) AS contracts_per_game
FROM trades
GROUP BY minutes_from_kickoff
ORDER BY minutes_from_kickoff;
