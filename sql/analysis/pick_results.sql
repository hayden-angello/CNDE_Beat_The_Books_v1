-- requires: raw.board_picks, raw.odds_quotes
-- How did each of the board's paper picks end? One row per pick, the newest game first.
-- These are the picks pick_scorecard counts, so the two always agree: for each player and market, the
-- last board made before kickoff that priced him, and on that board the best-priced contract per side,
-- if its edge is positive. minutes_before_kickoff says how long before the game that price was read.
-- margin_yards is how far the player finished on the pick's side of the line: an under at 60.5 on a
-- player who gained 40 has a margin of +20.5, and one who gained 75 has -14.5. It is empty until the
-- game is played, and for a player who did not play.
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
       COALESCE(p.full_name, k.gsis_id) AS player,
       k.family, k.side, k.line, k.book, k.price, k.breakeven, k.model_p_side, k.edge, k.model_yards,
       k.actual_yards,
       IFF(k.side = 'under', k.line - k.actual_yards, k.actual_yards - k.line) AS margin_yards,
       k.result, k.profit_units,
       IFF(k.is_unflagged, 'Unflagged under', 'Flagged: ' || k.side) AS pick_type, k.flags,
       k.board_id, k.priced_utc, DATEDIFF('minute', k.priced_utc, g.kickoff_utc) AS minutes_before_kickoff
FROM picks k
JOIN mart.dim_game g ON g.game_key = k.game_key
LEFT JOIN mart.dim_player p ON p.player_key = k.player_key
ORDER BY g.kickoff_utc DESC, k.edge DESC, k.gsis_id, k.family, k.side;
