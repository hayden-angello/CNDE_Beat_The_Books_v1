-- dim_game: one row per NFL game, played or scheduled.
-- date_key is the local game day (a Sunday night game is Monday in UTC, but it is a Sunday game).
-- The schedule flags match pipeline.games.add_schedule_flags. They are not margin-model inputs.
CREATE OR REPLACE TABLE mart.dim_game AS
WITH neutral_site AS (
    SELECT game_id, latitude, longitude
    FROM (
        SELECT g.game_id, n.latitude, n.longitude,
               ROW_NUMBER() OVER (PARTITION BY g.game_id ORDER BY n.match_name) AS rn
        FROM raw.nfl_games g
        JOIN raw.nfl_stadiums n
          ON n.site = 'neutral' AND CONTAINS(LOWER(COALESCE(g.stadium, '')), n.match_name)
    ) ranked
    WHERE rn = 1
),
home_ground AS (
    SELECT g.game_id, h.latitude, h.longitude
    FROM raw.nfl_games g
    JOIN raw.nfl_stadiums h
      ON h.site = 'home' AND h.team = g.home_team AND g.season BETWEEN h.first_season AND h.last_season
),
away_ground AS (
    SELECT g.game_id, h.longitude
    FROM raw.nfl_games g
    JOIN raw.nfl_stadiums h
      ON h.site = 'home' AND h.team = g.away_team AND g.season BETWEEN h.first_season AND h.last_season
),
coach_change AS (
    SELECT game_id,
           MAX(IFF(previous IS NOT NULL AND coach IS NOT NULL AND coach <> previous, 1, 0)) AS new_hc
    FROM (
        SELECT game_id, TRIM(coach) AS coach,
               LAG(TRIM(coach)) OVER (PARTITION BY franchise ORDER BY kickoff_utc, game_id) AS previous
        FROM (
            SELECT g.game_id, g.kickoff_utc, ht.franchise_abbr AS franchise, g.home_coach AS coach
            FROM raw.nfl_games g JOIN mart.dim_team ht ON ht.team_abbr = g.home_team
            UNION ALL
            SELECT g.game_id, g.kickoff_utc, at.franchise_abbr, g.away_coach
            FROM raw.nfl_games g JOIN mart.dim_team at ON at.team_abbr = g.away_team
        ) appearances
    ) ordered
    GROUP BY game_id
)
SELECT ROW_NUMBER() OVER (ORDER BY g.game_id) AS game_key,
       g.game_id, g.season, g.week, g.game_type, g.kickoff_utc,
       d.date_key,
       ht.team_key AS home_team_key, awt.team_key AS away_team_key,
       g.home_team, g.away_team,
       g.home_score, g.away_score,
       g.result AS home_margin, g.total AS total_points,
       g.spread_line, g.total_line, g.vegas_home_prob,
       g.roof, g.div_game,
       g.home_coach, g.away_coach, g.weekday, g.gametime, g.location, g.stadium,
       IFF(COALESCE(g.home_rest, 0) >= 13, 1, 0) - IFF(COALESCE(g.away_rest, 0) >= 13, 1, 0) AS bye_diff,
       IFF(COALESCE(g.location, '') <> 'Neutral'
           AND g.gametime <= '13:00'
           AND site_zone.zone IS NOT NULL AND away_zone.zone IS NOT NULL
           AND away_zone.zone - site_zone.zone >= 2, 1, 0) AS west_to_east_early,
       coach_change.new_hc,
       g.home_score IS NOT NULL AS is_played
FROM raw.nfl_games g
JOIN mart.dim_team ht ON ht.team_abbr = g.home_team
JOIN mart.dim_team awt ON awt.team_abbr = g.away_team
LEFT JOIN mart.dim_date d ON d.calendar_date = CAST(g.gameday AS DATE)
LEFT JOIN coach_change ON coach_change.game_id = g.game_id
LEFT JOIN neutral_site ON neutral_site.game_id = g.game_id
LEFT JOIN home_ground ON home_ground.game_id = g.game_id
LEFT JOIN away_ground ON away_ground.game_id = g.game_id
LEFT JOIN (
    SELECT game_id,
           CASE WHEN longitude <= -115 THEN 3 WHEN longitude <= -102 THEN 2
                WHEN longitude <= -86.5 THEN 1 WHEN longitude <= -66 THEN 0 END AS zone
    FROM (
        SELECT g.game_id, COALESCE(neutral_site.longitude, home_ground.longitude) AS longitude
        FROM raw.nfl_games g
        LEFT JOIN neutral_site ON neutral_site.game_id = g.game_id
        LEFT JOIN home_ground ON home_ground.game_id = g.game_id
    ) points
) site_zone ON site_zone.game_id = g.game_id
LEFT JOIN (
    SELECT game_id,
           CASE WHEN longitude <= -115 THEN 3 WHEN longitude <= -102 THEN 2
                WHEN longitude <= -86.5 THEN 1 WHEN longitude <= -66 THEN 0 END AS zone
    FROM away_ground
) away_zone ON away_zone.game_id = g.game_id;
