-- How often does a player with each injury designation actually play?
-- One row per final report status and Friday practice status, for skill positions.
-- This is the table behind the model's chance-he-plays input, rebuilt in SQL from the injury
-- reports and the played flag, joining two nflverse sources on player and week.
SELECT COALESCE(i.report_status, 'No designation') AS report_status,
       COALESCE(i.practice_status, 'Not listed') AS practice_status,
       COUNT(*) AS player_weeks,
       AVG(IFF(s.played, 1, 0)) AS play_rate
FROM raw.nfl_injuries i
JOIN raw.model_player_features s
  ON s.gsis_id = i.gsis_id AND s.season = i.season AND s.week = i.week
WHERE s.game_played AND i.position IN ('WR', 'TE', 'RB', 'QB')
GROUP BY COALESCE(i.report_status, 'No designation'), COALESCE(i.practice_status, 'Not listed')
HAVING COUNT(*) >= 50
ORDER BY play_rate;
