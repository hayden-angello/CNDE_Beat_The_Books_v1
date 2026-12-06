-- requires: raw.kickoff_weather
-- The forecast at kickoff for each game the file covers: max sustained wind, max gust, and total
-- precipitation over the kickoff hour and the next two. A dome is not zeroed in this table.
SELECT g.game_id, g.season, g.week, g.away_team || ' at ' || g.home_team AS game,
       g.stadium, g.roof, g.kickoff_utc, w.wind_mph, w.gust_mph, w.precip_mm, w.hours_returned
FROM mart.fact_kickoff_weather w
JOIN mart.dim_game g ON g.game_key = w.game_key
ORDER BY g.kickoff_utc DESC
