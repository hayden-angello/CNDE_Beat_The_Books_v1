-- What happens to a player's production when he changes teams in season?
-- One row per position. This is the question the type 2 player dimension exists for: each stat
-- line is tied to the version of the player valid that week, so "his last four games with the old
-- team" and "his first four with the new one" are a join, not a guess.
WITH moves AS (
    -- a move is two consecutive versions of one player with different teams in the same season
    SELECT cur.gsis_id, cur.player_key AS new_key, prev.player_key AS old_key,
           cur.position, cur.valid_from AS moved_week
    FROM mart.dim_player cur
    JOIN mart.dim_player prev ON prev.gsis_id = cur.gsis_id AND prev.version = cur.version - 1
    WHERE cur.team_abbr <> prev.team_abbr
      AND FLOOR(cur.valid_from / 100) = FLOOR(prev.last_seen / 100)
      AND cur.position IN ('WR', 'TE', 'RB')
),
games AS (
    SELECT m.gsis_id, m.position, m.moved_week,
           IFF(f.player_key = m.old_key, 'before', 'after') AS period,
           f.receiving_yards + f.rushing_yards AS scrimmage_yards,
           ROW_NUMBER() OVER (PARTITION BY m.gsis_id, m.moved_week, f.player_key
                              ORDER BY IFF(f.player_key = m.old_key, -1, 1) * (f.season * 100 + f.week)) AS nth
    FROM moves m
    JOIN mart.fact_player_game f ON f.player_key IN (m.old_key, m.new_key)
),
per_move AS (
    SELECT gsis_id, moved_week, position,
           AVG(IFF(period = 'before', scrimmage_yards, NULL)) AS yards_before,
           AVG(IFF(period = 'after', scrimmage_yards, NULL)) AS yards_after,
           COUNT_IF(period = 'before') AS games_before, COUNT_IF(period = 'after') AS games_after
    FROM games
    WHERE nth <= 4
    GROUP BY gsis_id, moved_week, position
)
SELECT position,
       COUNT(*) AS moves,
       AVG(yards_before) AS avg_yards_last4_old_team,
       AVG(yards_after) AS avg_yards_first4_new_team,
       AVG(yards_after - yards_before) AS avg_change,
       AVG(IFF(yards_after < yards_before, 1, 0)) AS share_who_dropped
FROM per_move
WHERE games_before >= 2 AND games_after >= 2
GROUP BY position
ORDER BY moves DESC;
