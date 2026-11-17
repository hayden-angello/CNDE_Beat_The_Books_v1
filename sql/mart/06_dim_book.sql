-- requires: raw.odds_quotes
-- dim_book: one row per sportsbook that has quoted a contract we collected.
CREATE OR REPLACE TABLE mart.dim_book AS
SELECT ROW_NUMBER() OVER (ORDER BY book) AS book_key, book
FROM (SELECT DISTINCT book FROM raw.odds_quotes) b;
