-- dim_game: one row per NFL game, played or scheduled.
-- date_key is the local game day (a Sunday night game is Monday in UTC, but it is a Sunday game).
CREATE OR REPLACE TABLE mart.dim_game AS
SELECT ROW_NUMBER() OVER (ORDER BY g.game_id) AS game_key,
       g.game_id, g.season, g.week, g.game_type, g.kickoff_utc,
       d.date_key,
       ht.team_key AS home_team_key, awt.team_key AS away_team_key,
       g.home_team, g.away_team,
       g.home_score, g.away_score,
       g.result AS home_margin, g.total AS total_points,
       g.spread_line, g.total_line, g.vegas_home_prob,
       g.roof, g.div_game,
       g.home_score IS NOT NULL AS is_played
FROM raw.nfl_games g
JOIN mart.dim_team ht ON ht.team_abbr = g.home_team
JOIN mart.dim_team awt ON awt.team_abbr = g.away_team
LEFT JOIN mart.dim_date d ON d.calendar_date = CAST(g.gameday AS DATE);
