-- requires: raw.ev_quotes
-- fact_ev_quote: the +EV board. One row per side of every contract on a saved edge board, priced against a
-- fair probability from the sharp books (Pinnacle, Circa via OddsPapi) or, failing that, our other books
-- (pipeline/ev.py). Grain: board x book x player x market x line x side.
--
-- is_plus_ev: the price beats the fair probability by its method's threshold (3% on an exact sharp line,
-- 5% otherwise) without being implausibly large. is_high_priority: +EV and the yards model also puts the side
-- above its break-even. Graded the same way as fact_pick: void if the player did not play, a push on the line.
CREATE OR REPLACE TABLE mart.fact_ev_quote AS
WITH quotes AS (
    SELECT q.*,
           IFF(q.family = 'rec_yds', s.receiving_yards, s.rushing_yards) AS stat_yards,
           st.played, st.game_played
    FROM raw.ev_quotes q
    LEFT JOIN raw.nfl_player_stats s ON s.gsis_id = q.gsis_id AND s.game_id = q.game_id
    LEFT JOIN stg.player_game_status st ON st.gsis_id = q.gsis_id AND st.game_id = q.game_id
),
graded AS (
    SELECT q.*,
           IFF(q.played, COALESCE(q.stat_yards, 0), NULL) AS actual_yards,
           CASE WHEN NOT COALESCE(q.game_played, FALSE) THEN 'open'
                WHEN NOT COALESCE(q.played, FALSE) THEN 'void'
                WHEN COALESCE(q.stat_yards, 0) = q.line THEN 'push'
                WHEN (q.side = 'over' AND COALESCE(q.stat_yards, 0) > q.line)
                  OR (q.side = 'under' AND COALESCE(q.stat_yards, 0) < q.line) THEN 'won'
                ELSE 'lost' END AS result
    FROM quotes q
)
SELECT g.board_id, dg.game_key,
       COALESCE(pl.player_key, -1) AS player_key,
       b.book_key,
       g.fetched_at AS priced_utc, g.gsis_id, g.game_id, g.book, g.family, g.is_alt, g.line, g.side,
       g.price, g.breakeven, g.fair_p, g.fair_price, g.ev_pct, g.method, g.fair_books, g.fair_lines,
       g.threshold_pct, g.is_plus_ev, g.is_suspicious, g.model_p_side, g.model_edge, g.is_high_priority, g.flags,
       g.actual_yards, g.result,
       -- profit on a one-unit stake at the price on the board
       CASE g.result WHEN 'won' THEN IFF(g.price < 0, 100 / -g.price, g.price / 100)
                     WHEN 'lost' THEN -1
                     WHEN 'open' THEN NULL
                     ELSE 0 END AS profit_units
FROM graded g
JOIN mart.dim_game dg ON dg.game_id = g.game_id
JOIN mart.dim_book b ON b.book = g.book
LEFT JOIN mart.dim_player pl ON pl.gsis_id = g.gsis_id AND pl.is_current;
