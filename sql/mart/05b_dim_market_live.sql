-- requires: raw.stream_kalshi_market_details
-- dim_market, part 2: markets only the live capture has seen. The backfill lists the 3 series the model
-- prices; since 3 December the capture quotes 32 per-game NFL series, and a market of the 3 can also open
-- between backfill runs. Without these rows their quotes in fact_live_quote had market_key -1.
--
-- Each gets a market_key after the backfilled ones and is matched to its game by the event code's date and
-- teams (Kalshi spells Jacksonville JAC and the Rams LAR). Player markets keep gsis_id empty here: player
-- matching runs in Python (pipeline/silver.py) on the 3 backfilled series, and a rushing or receiving market
-- moves to the backfilled rows, with its player, at the next Tuesday or Friday refresh.
CREATE OR REPLACE TABLE mart.dim_market_live AS
SELECT COALESCE((SELECT MAX(market_key) FROM mart.dim_market), 0)
         + ROW_NUMBER() OVER (ORDER BY l.ticker) AS market_key,
       l.ticker, l.event_ticker, l.series,
       CASE l.series WHEN 'KXNFLGAME' THEN 'game_winner' WHEN 'KXNFLRSHYDS' THEN 'rush_yds'
                     WHEN 'KXNFLRECYDS' THEN 'rec_yds'
                     ELSE LOWER(REPLACE(l.series, 'KXNFL', '')) END AS family,
       CAST(NULL AS VARCHAR) AS tier,
       l.threshold, l.strike_type,
       g.game_key, g.game_id,
       CAST(NULL AS VARCHAR) AS gsis_id, CAST(NULL AS VARCHAR) AS player_name,
       CASE WHEN l.series = 'KXNFLGAME' THEN
           CASE SPLIT_PART(l.ticker, '-', 3) WHEN 'JAC' THEN 'JAX' WHEN 'LAR' THEN 'LA'
                ELSE SPLIT_PART(l.ticker, '-', 3) END END AS side_team,
       CAST(NULL AS VARCHAR) AS match_method,
       l.open_utc, l.close_utc,
       l.open_utc < g.kickoff_utc AS opened_before_kickoff,
       l.result,
       CASE l.result WHEN 'yes' THEN 1.0 WHEN 'no' THEN 0.0 END AS outcome,
       l.lifetime_volume,
       'live_capture' AS source
FROM stg.kalshi_live_markets l
LEFT JOIN (
    SELECT g.game_key, g.game_id, g.kickoff_utc, g.date_key, a.spelling || h.spelling AS teams
    FROM mart.dim_game g
    JOIN (SELECT team_abbr AS team, team_abbr AS spelling FROM mart.dim_team
          UNION ALL SELECT 'JAX', 'JAC' UNION ALL SELECT 'LA', 'LAR') a ON a.team = g.away_team
    JOIN (SELECT team_abbr AS team, team_abbr AS spelling FROM mart.dim_team
          UNION ALL SELECT 'JAX', 'JAC' UNION ALL SELECT 'LA', 'LAR') h ON h.team = g.home_team
) g ON g.date_key = l.event_date_key AND g.teams = l.event_teams
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_market m WHERE m.ticker = l.ticker);

INSERT INTO mart.dim_market (market_key, ticker, event_ticker, series, family, tier, threshold, strike_type,
                             game_key, game_id, gsis_id, player_name, side_team, match_method, open_utc, close_utc,
                             opened_before_kickoff, result, outcome, lifetime_volume, source)
SELECT market_key, ticker, event_ticker, series, family, tier, threshold, strike_type,
       game_key, game_id, gsis_id, player_name, side_team, match_method, open_utc, close_utc,
       opened_before_kickoff, result, outcome, lifetime_volume, source
FROM mart.dim_market_live;
