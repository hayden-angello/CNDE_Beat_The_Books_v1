-- How well does recent form predict the next game?
-- One row per position. For every player-game the window takes his previous four games, never
-- the game itself (ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING), which is the rule that keeps a
-- feature from seeing its own outcome. Then: how closely does that average track what he did next?
WITH form AS (
    SELECT f.gsis_id, f.game_key, p.position, f.season,
           f.receiving_yards, f.rushing_yards,
           AVG(f.receiving_yards) OVER (PARTITION BY f.gsis_id ORDER BY g.kickoff_utc
                                        ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING) AS rec_yards_last4,
           AVG(f.rushing_yards) OVER (PARTITION BY f.gsis_id ORDER BY g.kickoff_utc
                                      ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING) AS rush_yards_last4,
           COUNT(*) OVER (PARTITION BY f.gsis_id ORDER BY g.kickoff_utc
                          ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING) AS games_in_window
    FROM mart.fact_player_game f
    JOIN mart.dim_game g ON g.game_key = f.game_key
    JOIN mart.dim_player p ON p.player_key = f.player_key
)
SELECT position,
       COUNT(*) AS player_games,
       AVG(receiving_yards) AS avg_rec_yards,
       CORR(rec_yards_last4, receiving_yards) AS rec_corr_with_last4,
       AVG(ABS(receiving_yards - rec_yards_last4)) AS rec_mae_using_last4,
       AVG(rushing_yards) AS avg_rush_yards,
       CORR(rush_yards_last4, rushing_yards) AS rush_corr_with_last4,
       AVG(ABS(rushing_yards - rush_yards_last4)) AS rush_mae_using_last4
FROM form
WHERE games_in_window = 4 AND position IN ('WR', 'TE', 'RB', 'QB')
GROUP BY position
ORDER BY player_games DESC;
