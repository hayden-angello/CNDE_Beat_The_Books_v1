-- What does the newest +EV board say? One row per side of each contract a book offered on it: the price, the
-- fair probability from the sharp books (Pinnacle, Circa) or our other books, the EV, and whether our yards model
-- also favours that side (high priority). Graded once the game is played.
-- requires: raw.ev_quotes
SELECT e.board_id, p.full_name AS player, p.position, g.away_team || ' at ' || g.home_team AS game,
       g.kickoff_utc, e.family, e.is_alt, e.line, e.side, e.book, e.price, e.breakeven, e.fair_p, e.fair_price,
       e.ev_pct, e.method, e.fair_books, e.fair_lines, e.threshold_pct, e.is_plus_ev, e.is_suspicious,
       e.model_p_side, e.model_edge, e.is_high_priority, e.flags, e.result, e.actual_yards, e.profit_units,
       e.priced_utc, e.gsis_id
FROM mart.fact_ev_quote e
JOIN mart.dim_player p ON p.player_key = e.player_key
JOIN mart.dim_game g ON g.game_key = e.game_key
WHERE e.board_id = (SELECT MAX(board_id) FROM mart.fact_ev_quote)
ORDER BY e.is_high_priority DESC, e.ev_pct DESC NULLS LAST
