-- requires: raw.odds_quotes
-- Where do the sportsbooks disagree with each other right now?
-- One row per player, market and line quoted by at least two books in their latest prices.
-- no_vig_over removes each book's margin, so the range is real disagreement about the player,
-- not a difference in how much each book charges.
SELECT p.full_name, q.family, q.line,
       COUNT(*) AS books,
       MIN(q.no_vig_over) AS lowest_over_prob,
       MAX(q.no_vig_over) AS highest_over_prob,
       MAX(q.no_vig_over) - MIN(q.no_vig_over) AS prob_range,
       MIN_BY(q.book, q.no_vig_over) AS lowest_book,
       MAX_BY(q.book, q.no_vig_over) AS highest_book,
       MAX(q.fetched_at) AS priced_utc
FROM mart.fact_prop_quote q
JOIN mart.dim_player p ON p.player_key = q.player_key
WHERE q.is_latest AND NOT q.is_alt AND q.no_vig_over IS NOT NULL
GROUP BY p.full_name, q.family, q.line
HAVING COUNT(*) >= 2
ORDER BY prob_range DESC
LIMIT 50;
