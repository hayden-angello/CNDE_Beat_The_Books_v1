-- fact_kickoff_weather: one row per game the forecast covers.
-- Wind, gust and precipitation are the silver summary. A dome is not zeroed here.
-- requires: raw.kickoff_weather
CREATE OR REPLACE TABLE mart.fact_kickoff_weather AS
SELECT g.game_key, w.game_id, w.wind_mph, w.gust_mph, w.precip_mm, w.hours_returned
FROM raw.kickoff_weather w
JOIN mart.dim_game g ON g.game_id = w.game_id;
