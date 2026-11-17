-- Staging: cleaned views over RAW. No joins across sources here; each view fixes one table.
CREATE SCHEMA IF NOT EXISTS stg;

-- One row per player per week.
-- nflverse lists a player twice in a week when he changes teams (about 1,800 player-weeks since 2015).
-- Keep the team that has him active, then the alphabetically first, so the result never depends
-- on file order. Rows with an empty player id (11) cannot be tied to anyone and are dropped.
CREATE OR REPLACE VIEW stg.roster_week AS
SELECT season, week, season * 100 + week AS season_week, gsis_id, full_name, team, position, jersey_number, status
FROM raw.nfl_rosters_weekly
WHERE gsis_id <> ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY gsis_id, season, week ORDER BY IFF(status = 'ACT', 0, 1), team) = 1;

-- Hourly Kalshi candles with the two derived prices every later step uses.
-- mid is the market's probability; spread is how much a round trip costs.
CREATE OR REPLACE VIEW stg.kalshi_candles AS
SELECT ticker, period_end_utc, yes_bid, yes_ask,
       (yes_bid + yes_ask) / 2 AS mid,
       yes_ask - yes_bid AS spread,
       price_close, volume, open_interest
FROM raw.kalshi_candles;

-- One row per player per game with the two flags grading needs.
-- A player with no box-score line may still have played (no targets, no carries): the snap
-- counts decide, and pipeline.features has already combined the two into `played`.
CREATE OR REPLACE VIEW stg.player_game_status AS
SELECT gsis_id, game_id, game_played, played, gameday_inactive, report_code, practice_code, depth_rank,
       p_active_friday, p_active_pregame
FROM raw.model_player_features;
