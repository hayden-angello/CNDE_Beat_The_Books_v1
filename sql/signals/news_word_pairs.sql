-- Which words appear near which in our NFL news? This feeds word vectors (evaluation/word_vectors.py): each word
-- becomes 100 numbers, placed so that words used in similar contexts sit close together. It reads no market, no
-- price and no outcome. evaluation/word_vectors.py runs it in two parts. The words are read once, with the CTEs
-- before `centre` and a final SELECT of its own over `words` and `vocabulary`, so no POST is read. The pairs are
-- read one piece at a time, with {published_from} and {published_to} replaced by literals, so every scan of
-- raw.stream_gdelt_nfl has fixed published_utc bounds.
--
-- Corpus: English rows published from 2021-10-01 up to but not including 2025-09-01. The text model predicts games
-- from the 2025 season on, so the vectors are trained only on news from before its first predicted game; every scan
-- below holds these two bounds, whatever piece bounds are passed in. Sample: one day in six, counted from 2021-10-01
-- (UTC days), so the sampled days rotate through the weekdays.
--
-- Each row of the news table is one word of an article (NGRAM) with up to 7 words before it (PRE) and after it
-- (POST). A pair is the row's word with one word of its POST: the pair (a, b) read after a is the same pair as
-- (b, a) read before b, so PRE is not read and the module makes the counts symmetric instead. POST is split on
-- single spaces and an empty piece (two spaces in a row) is not a word, so its words are the tokens window_text
-- would hold. Words are normalised exactly as the tokens of window_text in news_player_text.sql (the expression is
-- copied from there): lower case, curly quotes and a few accents folded, every character but letters, digits,
-- spaces, hyphens and apostrophes dropped, then apostrophes dropped.
--
-- Vocabulary: every normalised word with at least 300 occurrences (rows) in the sample that holds a letter, so ''
-- (a word whose characters were all dropped) and pure numbers and scores such as 2024 or 24-17 are left out.
-- word_id numbers the vocabulary from 0, most frequent first (ties by word). Every query recomputes it from the
-- whole sample, so each returns vocabulary_words and vocabulary_checksum (a sum of hashes of word and word_id) and
-- the module refuses to combine pieces whose vocabulary differs (if rows were loaded into the range in between).
--
-- Grain of the words SELECT the module adds: one row per normalised word in the sample, with its occurrences and
-- its word_id (NULL outside the vocabulary), so the module can say what the vocabulary leaves out.
-- Grain of the final SELECT below: one row per ordered pair of vocabulary words (the row's word, a word of its
-- POST) seen at least 3 times in the piece, with that count. piece_pairs (every pair in the piece, vocabulary or
-- not), vocabulary_pairs and vocabulary_distinct_pairs (before the minimum of 3) are the piece's totals, repeated on
-- every row, so the module can say how much each rule dropped. Integer ids, not words, are downloaded for pairs.
WITH sample_words AS (
    SELECT TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(ngram), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' '))
             AS word
    FROM raw.stream_gdelt_nfl
    WHERE lang = 'en' AND published_utc >= '2021-10-01' AND published_utc < '2025-09-01'
      AND MOD(DATEDIFF('day', '2021-10-01', published_utc), 6) = 0
),
sample_days AS (
    SELECT COUNT(DISTINCT TO_DATE(published_utc)) AS days
    FROM raw.stream_gdelt_nfl
    WHERE lang = 'en' AND published_utc >= '2021-10-01' AND published_utc < '2025-09-01'
      AND MOD(DATEDIFF('day', '2021-10-01', published_utc), 6) = 0
),
words AS (
    SELECT word, COUNT(*) AS occurrences
    FROM sample_words
    GROUP BY word
),
vocabulary AS (
    SELECT word, CAST(ROW_NUMBER() OVER (ORDER BY occurrences DESC, word) - 1 AS NUMBER(18, 0)) AS word_id
    FROM words
    WHERE occurrences >= 300 AND REGEXP_REPLACE(word, '[^a-z]', '') <> ''
),
vocabulary_check AS (
    SELECT COUNT(*) AS vocabulary_words,
           CAST(SUM(MOD(HASH(word, word_id), 1000000007)) AS NUMBER(18, 0)) AS vocabulary_checksum
    FROM vocabulary
),
centre AS (
    SELECT post,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(ngram), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' '))
             AS word
    FROM raw.stream_gdelt_nfl
    WHERE lang = 'en' AND published_utc >= '2021-10-01' AND published_utc < '2025-09-01'
      AND MOD(DATEDIFF('day', '2021-10-01', published_utc), 6) = 0
      AND published_utc >= '{published_from}' AND published_utc < '{published_to}'
),
offsets AS (
    SELECT 1 AS position UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4 UNION ALL SELECT 5
    UNION ALL SELECT 6 UNION ALL SELECT 7
),
contexts AS (
    SELECT c.word,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(SPLIT_PART(c.post, ' ', o.position)), '’‘éèáíóúñ', '''''eeaioun'),
               '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' ')) AS context
    FROM centre c
    CROSS JOIN offsets o
    WHERE SPLIT_PART(c.post, ' ', o.position) <> ''
),
pairs AS (
    SELECT v.word_id, u.word_id AS context_id, COUNT(*) AS pairs
    FROM contexts x
    LEFT JOIN vocabulary v ON v.word = x.word
    LEFT JOIN vocabulary u ON u.word = x.context
    GROUP BY v.word_id, u.word_id
),
totals AS (
    SELECT CAST(SUM(pairs) AS NUMBER(18, 0)) AS piece_pairs,
           CAST(SUM(IFF(word_id IS NOT NULL AND context_id IS NOT NULL, pairs, 0)) AS NUMBER(18, 0))
             AS vocabulary_pairs,
           COUNT_IF(word_id IS NOT NULL AND context_id IS NOT NULL) AS vocabulary_distinct_pairs
    FROM pairs
)
SELECT p.word_id, p.context_id, p.pairs, t.piece_pairs, t.vocabulary_pairs, t.vocabulary_distinct_pairs,
       k.vocabulary_words, k.vocabulary_checksum
FROM pairs p
CROSS JOIN totals t
CROSS JOIN vocabulary_check k
WHERE p.word_id IS NOT NULL AND p.context_id IS NOT NULL AND p.pairs >= 3;
