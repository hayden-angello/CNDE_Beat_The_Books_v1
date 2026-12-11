-- The game-winner markets test 8 (Polymarket gap) prices: one row per game-winner market in
-- mart.fact_market_snapshot, with its snapshot time, the team its YES side backs and the game's teams and kickoff.
-- evaluation/polymarket_gap.py matches each game to a Polymarket event and reads Polymarket's last trade on the
-- side team strictly before snapshot_utc.
SELECT s.ticker, s.snapshot_utc, s.season, s.week, s.game_key, m.side_team, g.home_team, g.away_team, g.kickoff_utc
FROM mart.fact_market_snapshot s
JOIN mart.dim_market m ON m.ticker = s.ticker
JOIN mart.dim_game g ON g.game_key = s.game_key
WHERE s.family = 'game_winner'
ORDER BY s.ticker;
