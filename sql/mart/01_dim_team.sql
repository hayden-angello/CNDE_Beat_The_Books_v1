-- dim_team: one row per team abbreviation that appears in the schedule.
-- franchise_abbr ties a relocated team to its current name, so a franchise's history is one series.
CREATE SCHEMA IF NOT EXISTS mart;

CREATE OR REPLACE TABLE mart.dim_team AS
WITH teams AS (
    SELECT home_team AS team_abbr FROM raw.nfl_games
    UNION
    SELECT away_team FROM raw.nfl_games
)
SELECT ROW_NUMBER() OVER (ORDER BY team_abbr) AS team_key,
       team_abbr,
       CASE team_abbr WHEN 'OAK' THEN 'LV' WHEN 'SD' THEN 'LAC' WHEN 'STL' THEN 'LA' ELSE team_abbr END AS franchise_abbr
FROM teams;
