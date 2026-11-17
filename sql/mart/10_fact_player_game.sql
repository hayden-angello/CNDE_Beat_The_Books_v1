-- fact_player_game: one row per player per game he recorded a stat in.
-- Grain: player x game. Measures are additive counts and yards.
-- player_key is the version of the player that was valid that week (point-in-time join to the
-- type 2 dimension); -1 means he never appeared on a weekly roster.
CREATE OR REPLACE TABLE mart.fact_player_game AS
SELECT g.game_key,
       COALESCE(p.player_key, -1) AS player_key,
       t.team_key, o.team_key AS opponent_team_key,
       g.date_key,
       s.gsis_id, s.game_id, s.season, s.week,
       s.carries, s.rushing_yards, s.rushing_epa,
       s.targets, s.receptions, s.receiving_yards, s.receiving_epa,
       s.attempts, s.passing_yards
FROM raw.nfl_player_stats s
JOIN mart.dim_game g ON g.game_id = s.game_id
LEFT JOIN mart.dim_player p
       ON p.gsis_id = s.gsis_id
      AND s.season * 100 + s.week >= p.valid_from
      AND s.season * 100 + s.week < p.valid_to
LEFT JOIN mart.dim_team t ON t.team_abbr = s.team
LEFT JOIN mart.dim_team o ON o.team_abbr = s.opponent_team;
