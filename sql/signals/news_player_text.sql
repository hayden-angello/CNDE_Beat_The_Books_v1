-- What did the news say about a player in the 72 hours before his game? This feeds a text model
-- (evaluation/news_text.py) that asks whether those passages predict his yards against his own recent average. It
-- reads no market price and no outcome. evaluation/news_text_extract.py runs it in two parts. The player-games and
-- the yardage markets are read from the CTEs before `news`, each with its own final SELECT, so no news is scanned.
-- The passages below are read once per season, with {season}, {published_from} and {published_to} replaced by
-- literals, so every scan of raw.stream_gdelt_nfl has fixed published_utc bounds.
--
-- Grain of the final SELECT: one row per player, game and distinct normalised window naming the player.
--
-- Player-games: every row of mart.fact_player_game from the 2021 season on with at least one carry or target (2021
-- is there only so the model has earlier games to average over), plus every player and game with a Kalshi yardage
-- market (rec_yds, rush_yds), with or without a stat line. full_name and base_name are the player's current version
-- in mart.dim_player; matching uses every name any of his versions has had. The cutoff is 60 minutes before kickoff,
-- or the earliest snapshot_utc among the player's yardage markets in that game if that is earlier, so no passage
-- published at or after any of his prices is used. A passage counts for a player-game from the 2022 season on when
-- cutoff_utc - 72 hours <= published_utc < cutoff_utc.
--
-- The name rule is news_player_availability.sql's, unchanged (hand-checked there at 40 of 40 passages). Text is
-- normalised the same way on both sides: lower case, curly quotes and a few accents folded, every character but
-- letters, digits, spaces, hyphens and apostrophes dropped (so A.J. and AJ match), then apostrophes dropped, after a
-- possessive 's is cut from the word. A trailing Jr, Sr, II, III, IV or V is cut from the roster name, so it is
-- optional in the text. A row is a mention when its word is the name's last word and its preceding words end with
-- the rest of the name: every word of an article is a row whose window holds its neighbours, so anchoring on the
-- last word counts each occurrence once. English rows only. A player is name_ambiguous when one of his normalised
-- names belongs to another player on a roster since 2021 (last_seen >= 202101), or is a single word: he gets no
-- passage, because the text cannot tell the two apart.
--
-- window_text is the row's PRE, word and POST, normalised: up to 15 words around the last name. Identical windows
-- for one player-game count once, so syndicated copies of a story do not repeat: the earliest is kept (then the
-- smallest URL), and `copies` says how many distinct passages (URL and time) had that window.
WITH yardage_markets AS (
    SELECT s.ticker, s.family, s.season, s.week, s.game_key, s.snapshot_utc, p.gsis_id
    FROM mart.fact_market_snapshot s
    JOIN mart.dim_player p ON p.player_key = s.player_key
    WHERE s.family IN ('rec_yds', 'rush_yds')
),
market_games AS (
    SELECT gsis_id, game_key, MIN(snapshot_utc) AS first_snapshot_utc
    FROM yardage_markets
    GROUP BY gsis_id, game_key
),
player_game_keys AS (
    SELECT gsis_id, game_key
    FROM mart.fact_player_game
    WHERE season >= 2021 AND (carries > 0 OR targets > 0)
    UNION
    SELECT gsis_id, game_key
    FROM market_games
),
roster_names AS (
    SELECT DISTINCT gsis_id, full_name, is_current, last_seen >= 202101 AS recent_roster,
           TRIM(REGEXP_REPLACE(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(full_name), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''', ''),
               ' +', ' '), ' (jr|sr|ii|iii|iv|v)$', '')) AS base_name
    FROM mart.dim_player
),
shared_names AS (
    SELECT base_name
    FROM roster_names
    WHERE recent_roster
    GROUP BY base_name
    HAVING COUNT(DISTINCT gsis_id) > 1
),
match_names AS (
    SELECT DISTINCT gsis_id, base_name,
           REGEXP_SUBSTR(base_name, '[^ ]+$') AS last_word,
           REGEXP_REPLACE(base_name, ' [^ ]+$', '') AS first_words,
           base_name IN (SELECT base_name FROM shared_names) OR base_name NOT LIKE '% %' AS name_ambiguous
    FROM roster_names
    WHERE gsis_id IN (SELECT gsis_id FROM player_game_keys)
),
player_names AS (
    SELECT gsis_id, MAX(IFF(name_ambiguous, 1, 0)) = 1 AS name_ambiguous
    FROM match_names
    GROUP BY gsis_id
),
player_games AS (
    SELECT k.gsis_id, k.game_key, g.game_id, g.season, g.week, g.kickoff_utc,
           LEAST(DATEADD('minute', -60, g.kickoff_utc),
                 COALESCE(m.first_snapshot_utc, DATEADD('minute', -60, g.kickoff_utc))) AS cutoff_utc,
           c.full_name, c.base_name, n.name_ambiguous,
           f.carries, f.rushing_yards, f.targets, f.receiving_yards,
           m.gsis_id IS NOT NULL AS has_market
    FROM player_game_keys k
    LEFT JOIN mart.dim_game g ON g.game_key = k.game_key
    LEFT JOIN roster_names c ON c.gsis_id = k.gsis_id AND c.is_current
    LEFT JOIN player_names n ON n.gsis_id = k.gsis_id
    LEFT JOIN mart.fact_player_game f ON f.gsis_id = k.gsis_id AND f.game_key = k.game_key
    LEFT JOIN market_games m ON m.gsis_id = k.gsis_id AND m.game_key = k.game_key
),
news AS (
    SELECT url, published_utc, pre, ngram, post,
           REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(ngram), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''s?$', ''), '''', '')
             AS word
    FROM raw.stream_gdelt_nfl
    WHERE published_utc >= '{published_from}' AND published_utc < '{published_to}' AND lang = 'en'
),
season_names AS (
    SELECT gsis_id, base_name, last_word, first_words
    FROM match_names
    WHERE NOT name_ambiguous AND gsis_id IN (SELECT gsis_id FROM player_games WHERE season = {season})
),
name_hits AS (
    SELECT n.gsis_id, n.first_words, w.url, w.published_utc,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(w.pre), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' '))
             AS words_before,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(w.pre || ' ' || w.ngram || ' ' || w.post), '’‘éèáíóúñ', '''''eeaioun'),
               '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' ')) AS window_text
    FROM news w
    JOIN season_names n ON n.last_word = w.word
),
game_mentions AS (
    SELECT DISTINCT g.gsis_id, g.game_key, h.published_utc, h.url, h.window_text
    FROM player_games g
    JOIN name_hits h ON h.gsis_id = g.gsis_id AND h.published_utc < g.cutoff_utc
                    AND h.published_utc >= DATEADD('hour', -72, g.cutoff_utc)
    WHERE g.season = {season} AND NOT g.name_ambiguous AND ENDSWITH(' ' || h.words_before, ' ' || h.first_words)
)
SELECT gsis_id, game_key, published_utc, url, window_text,
       COUNT(*) OVER (PARTITION BY gsis_id, game_key, window_text) AS copies
FROM game_mentions
QUALIFY ROW_NUMBER() OVER (PARTITION BY gsis_id, game_key, window_text ORDER BY published_utc, url) = 1
ORDER BY gsis_id, game_key, published_utc, url;
