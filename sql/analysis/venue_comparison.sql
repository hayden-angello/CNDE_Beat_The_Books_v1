-- requires: raw.odds_quotes
-- The same bet on three screens: Kalshi's price, the sportsbooks' price and the model.
-- One row per player threshold that both Kalshi and at least one sportsbook quote for the same
-- game. Kalshi's "yes" on a 49.5 rung and a book's "over 49.5" are the same event, so the
-- probabilities are directly comparable. The Kalshi price is its latest candle before kickoff.
WITH kalshi AS (
    SELECT m.game_key, m.gsis_id, m.family, m.threshold, p.mid AS kalshi_prob, p.spread AS kalshi_spread,
           p.period_end_utc AS kalshi_utc
    FROM mart.fact_market_price p
    JOIN mart.dim_market m ON m.market_key = p.market_key
    WHERE m.gsis_id IS NOT NULL AND p.minutes_to_kickoff >= 0 AND p.yes_bid > 0 AND p.yes_ask < 1
    QUALIFY ROW_NUMBER() OVER (PARTITION BY p.market_key ORDER BY p.period_end_utc DESC) = 1
),
books AS (
    SELECT game_key, gsis_id, family, line,
           AVG(no_vig_over) AS book_prob, COUNT(*) AS books, MAX(fetched_at) AS book_utc
    FROM mart.fact_prop_quote
    WHERE is_latest AND no_vig_over IS NOT NULL
    GROUP BY game_key, gsis_id, family, line
),
model AS (
    SELECT game_id, gsis_id, family, line, MAX(model_p_over) AS model_prob
    FROM raw.board_picks
    GROUP BY game_id, gsis_id, family, line
)
SELECT pl.full_name, k.family, k.threshold,
       k.kalshi_prob, b.book_prob, mo.model_prob,
       k.kalshi_prob - b.book_prob AS kalshi_minus_books,
       b.books, k.kalshi_spread,
       DATEDIFF('minute', k.kalshi_utc, b.book_utc) AS minutes_between_quotes
FROM kalshi k
JOIN books b ON b.game_key = k.game_key AND b.gsis_id = k.gsis_id AND b.family = k.family AND b.line = k.threshold
JOIN mart.dim_game g ON g.game_key = k.game_key
JOIN mart.dim_player pl ON pl.gsis_id = k.gsis_id AND pl.is_current
LEFT JOIN model mo ON mo.game_id = g.game_id AND mo.gsis_id = k.gsis_id AND mo.family = k.family AND mo.line = k.threshold
ORDER BY ABS(k.kalshi_prob - b.book_prob) DESC;
