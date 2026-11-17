-- requires: raw.board_picks, raw.odds_quotes
-- fact_pick: the paper ledger. One row per contract on a saved edge board, graded once the game
-- is played. Grain: board x book x player x market x line.
--
-- Grading follows the books' rules: the bet is void if the player did not play, a push if he
-- lands exactly on the line, otherwise it wins or loses at the exact price shown on the board.
-- Closing line value compares the break-even of the price we took with the break-even of the
-- last price the same book showed for the same contract and side before kickoff. Positive means
-- the price moved our way after the board was made. If the book moved its main line instead,
-- line_move_toward_pick says by how many yards and in whose favour.
CREATE OR REPLACE TABLE mart.fact_pick AS
WITH picks AS (
    SELECT k.*,
           IFF(k.price < 0, -k.price / (-k.price + 100), 100 / (k.price + 100)) AS breakeven,
           IFF(k.family = 'rec_yds', s.receiving_yards, s.rushing_yards) AS stat_yards,
           st.played, st.game_played
    FROM raw.board_picks k
    LEFT JOIN raw.nfl_player_stats s ON s.gsis_id = k.gsis_id AND s.game_id = k.game_id
    LEFT JOIN stg.player_game_status st ON st.gsis_id = k.gsis_id AND st.game_id = k.game_id
),
graded AS (
    SELECT p.*,
           -- a player who played but has no box-score line gained nothing
           IFF(p.played, COALESCE(p.stat_yards, 0), NULL) AS actual_yards,
           CASE WHEN NOT COALESCE(p.game_played, FALSE) THEN 'open'
                WHEN NOT COALESCE(p.played, FALSE) THEN 'void'
                WHEN COALESCE(p.stat_yards, 0) = p.line THEN 'push'
                WHEN (p.side = 'over' AND COALESCE(p.stat_yards, 0) > p.line)
                  OR (p.side = 'under' AND COALESCE(p.stat_yards, 0) < p.line) THEN 'won'
                ELSE 'lost' END AS result
    FROM picks p
)
SELECT g.board_id, dg.game_key,
       COALESCE(pl.player_key, -1) AS player_key,
       b.book_key,
       g.fetched_at AS priced_utc, g.gsis_id, g.game_id, g.book, g.family, g.is_alt, g.line, g.side,
       g.price, g.breakeven, g.model_p_side, g.edge, g.flags, g.model_yards, g.information,
       g.flags = '' AS is_unflagged,
       g.is_tracked,
       g.actual_yards, g.result,
       -- profit on a one-unit stake at the price on the board
       CASE g.result WHEN 'won' THEN IFF(g.price < 0, 100 / -g.price, g.price / 100)
                     WHEN 'lost' THEN -1
                     WHEN 'open' THEN NULL
                     ELSE 0 END AS profit_units,
       IFF(g.side = 'over', c.over_price, c.under_price) AS closing_price,
       IFF(g.side = 'over', c.over_breakeven, c.under_breakeven) AS closing_breakeven,
       IFF(g.side = 'over', c.over_breakeven, c.under_breakeven) - g.breakeven AS clv,
       -- when the book moved its main line the exact contract is gone, so the move itself is the evidence:
       -- a line that fell after an under, or rose after an over, moved toward the pick
       cm.line AS closing_main_line,
       cm.line - g.line AS line_move,
       IFF(g.is_alt OR cm.line IS NULL, NULL,
           IFF(g.side = 'under', g.line - cm.line, cm.line - g.line)) AS line_move_toward_pick
FROM graded g
JOIN mart.dim_game dg ON dg.game_id = g.game_id
JOIN mart.dim_book b ON b.book = g.book
LEFT JOIN mart.dim_player pl ON pl.gsis_id = g.gsis_id AND pl.is_current
LEFT JOIN mart.fact_prop_quote c
       ON c.book = g.book AND c.game_id = g.game_id AND c.gsis_id = g.gsis_id
      AND c.family = g.family AND c.line = g.line
      AND c.is_latest AND c.fetched_at > g.fetched_at
LEFT JOIN mart.fact_prop_quote cm
       ON cm.book = g.book AND cm.game_id = g.game_id AND cm.gsis_id = g.gsis_id
      AND cm.family = g.family AND cm.is_closing_main AND cm.fetched_at > g.fetched_at;
