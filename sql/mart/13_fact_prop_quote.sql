-- requires: raw.odds_quotes
-- fact_prop_quote: one row per sportsbook price we collected.
-- Grain: snapshot time x book x market x player x line. A contract keeps the exact prices the
-- book showed; a side the book did not quote stays empty and is never filled with an assumed -110.
-- Break-even is the win rate a price needs to pay for itself; no_vig_over removes the book's margin.
CREATE OR REPLACE TABLE mart.fact_prop_quote AS
WITH priced AS (
    SELECT q.*,
           IFF(over_price < 0, -over_price / (-over_price + 100), 100 / (over_price + 100)) AS over_breakeven,
           IFF(under_price < 0, -under_price / (-under_price + 100), 100 / (under_price + 100)) AS under_breakeven
    FROM raw.odds_quotes q
    WHERE q.gsis_id IS NOT NULL AND q.game_id IS NOT NULL
)
SELECT b.book_key, g.game_key,
       COALESCE(pl.player_key, -1) AS player_key,
       YEAR(p.fetched_at) * 10000 + MONTH(p.fetched_at) * 100 + DAY(p.fetched_at) AS date_key,
       p.fetched_at, p.gsis_id, p.game_id, p.book, p.family, p.is_alt, p.line,
       p.over_price, p.under_price, p.over_breakeven, p.under_breakeven,
       p.over_breakeven / (p.over_breakeven + p.under_breakeven) AS no_vig_over,
       DATEDIFF('second', p.fetched_at, g.kickoff_utc) / 60.0 AS minutes_to_kickoff,
       -- the last price each book showed for this exact contract before kickoff is its closing price
       ROW_NUMBER() OVER (PARTITION BY p.book, p.game_id, p.gsis_id, p.family, p.line
                          ORDER BY p.fetched_at DESC) = 1 AS is_latest,
       -- and the last main line each book showed for the player, wherever it had moved to
       (NOT p.is_alt AND ROW_NUMBER() OVER (PARTITION BY p.book, p.game_id, p.gsis_id, p.family, p.is_alt
                                            ORDER BY p.fetched_at DESC) = 1) AS is_closing_main
FROM priced p
JOIN mart.dim_book b ON b.book = p.book
JOIN mart.dim_game g ON g.game_id = p.game_id
LEFT JOIN mart.dim_player pl ON pl.gsis_id = p.gsis_id AND pl.is_current
WHERE p.fetched_at <= g.kickoff_utc;
