-- requires: raw.board_picks, raw.odds_quotes
-- How have the board's paper picks done in each game? One row per game, the newest first.
-- These are the picks pick_scorecard counts, so the games add up to it: for each player and market, the
-- last board made before kickoff that priced him, and on that board the best-priced contract per side,
-- if its edge is positive. A game still to be played, or one whose box score has not arrived, has every
-- pick in still_open and no hit rate. Hit rate is read against breakeven_needed, as on the scorecard.
WITH last_board AS (
    SELECT *
    FROM mart.fact_pick
    QUALIFY board_id = MAX(board_id) OVER (PARTITION BY game_id, gsis_id, family)
),
picks AS (
    SELECT *
    FROM last_board
    WHERE edge > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY board_id, gsis_id, family, side ORDER BY edge DESC, book, line) = 1
)
SELECT g.kickoff_utc, g.away_team || ' at ' || g.home_team AS game,
       COUNT(*) AS picks,
       COUNT_IF(k.result = 'open') AS still_open,
       COUNT_IF(k.result = 'won') AS won,
       COUNT_IF(k.result = 'lost') AS lost,
       COUNT_IF(k.result IN ('push', 'void')) AS push_or_void,
       COUNT_IF(k.result = 'won') / NULLIF(COUNT_IF(k.result IN ('won', 'lost')), 0) AS hit_rate,
       AVG(IFF(k.result IN ('won', 'lost'), k.breakeven, NULL)) AS breakeven_needed,
       SUM(k.profit_units) AS profit_units,
       SUM(k.profit_units) / NULLIF(COUNT_IF(k.result IN ('won', 'lost')), 0) AS roi
FROM picks k
JOIN mart.dim_game g ON g.game_key = k.game_key
GROUP BY g.kickoff_utc, g.away_team, g.home_team
ORDER BY g.kickoff_utc DESC, game;
