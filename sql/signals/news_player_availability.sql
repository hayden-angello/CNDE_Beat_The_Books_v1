-- Is a player's availability in the news before his yardage markets' price? One row per yardage market (rec_yds,
-- rush_yds) in mart.fact_market_snapshot. Features are built per player and game, so every rung of a ladder (and
-- both families) gets the same values, from English GDELT rows (raw.stream_gdelt_nfl) published strictly before
-- the cutoff: the earliest snapshot_utc among that player's yardage markets in that game, so no market sees a row
-- published at or after its own price.
--
-- A mention is one occurrence of the player's full name. Text is normalised the same way on both sides: lower case,
-- curly quotes and a few accents folded, every character but letters, digits, spaces, hyphens and apostrophes
-- dropped (so A.J. and AJ, D.K. and DK, St. and St match), then apostrophes dropped, after a possessive 's is cut
-- from the word. A trailing Jr, Sr, II, III, IV or V is cut from the roster name, so it is optional in the text.
-- A row is a mention when its word is the name's last word and its preceding words end with the rest of the name:
-- every word of an article is a row whose window holds its neighbours, so anchoring on the last word counts each
-- occurrence once. Identical windows in one article count once. A player whose normalised name belongs to another
-- player on a roster since 2024 (or is a single word) is name_ambiguous: no mention is counted and every feature
-- is NULL, because the text cannot tell the two apart.
--
-- A mention's window is its row's PRE, word and POST: up to 15 words around the last name. The word lists below
-- were fixed by reading matched windows, before any outcome was looked at. Bare "out" (stood out, worked out) and
-- bare "returns" or "returned" (kick returns, returned to form) were read and left out as mostly not availability.
--   doubt: doubtful, questionable, limited, injury, injuries, injured, inactive, ruled, sidelined, ir,
--          did not practice, didnt practice, dnp, day-to-day, week-to-week, concussion, hamstring, ankle, knee,
--          sat out, sit out, sits out, sitting out, is out, be out, was out, remains out, out indefinitely,
--          out for the season
--   return: return from, returns from, returned from, returning from, returns after, returned after,
--           returns to practice, returned to practice, back at practice, back to practice, activated, cleared,
--           full participant, fully participated, full practice, no injury designation
--
-- Recent is the 72 hours before the cutoff; usual is the 28 days before that (31 to 3 days before the cutoff).
--   news_log_mentions_72h: ln(1 + recent mentions).
--   news_log_articles_72h: ln(1 + distinct recent articles, by URL).
--   news_articles_vs_usual: news_log_articles_72h minus ln(1 + usual articles * 3 / 28), the usual window scaled
--     to 72 hours; above 0 means more coverage than this player normally gets.
--   news_doubt_share_72h: share of recent mentions whose window holds a doubt word; NULL with no recent mention.
--   news_return_share_72h: the same for return words.
--   news_doubt_share_vs_usual: news_doubt_share_72h minus the same share over the usual window; NULL unless both
--     windows have a mention, so a player always written about as injured does not read as news.
WITH yardage_markets AS (
    SELECT s.ticker, s.family, s.season, s.week, s.game_key, s.snapshot_utc, p.gsis_id, p.full_name
    FROM mart.fact_market_snapshot s
    JOIN mart.dim_player p ON p.player_key = s.player_key
    WHERE s.family IN ('rec_yds', 'rush_yds')
),
player_games AS (
    SELECT gsis_id, game_key, MIN(snapshot_utc) AS cutoff_utc
    FROM yardage_markets
    GROUP BY gsis_id, game_key
),
roster_names AS (
    SELECT DISTINCT gsis_id, last_seen >= 202401 AS recent_roster,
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
market_names AS (
    SELECT DISTINCT gsis_id, base_name,
           REGEXP_SUBSTR(base_name, '[^ ]+$') AS last_word,
           REGEXP_REPLACE(base_name, ' [^ ]+$', '') AS first_words,
           base_name IN (SELECT base_name FROM shared_names) OR base_name NOT LIKE '% %' AS name_ambiguous
    FROM roster_names
    WHERE gsis_id IN (SELECT gsis_id FROM yardage_markets)
),
player_names AS (
    SELECT gsis_id, MAX(IFF(name_ambiguous, 1, 0)) = 1 AS name_ambiguous
    FROM market_names
    GROUP BY gsis_id
),
news AS (
    SELECT url, published_utc, pre, ngram, post,
           REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(ngram), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''s?$', ''), '''', '')
             AS word
    FROM raw.stream_gdelt_nfl
    WHERE published_utc >= '2025-08-01' AND lang = 'en'
),
name_hits AS (
    SELECT n.gsis_id, n.base_name, n.first_words, w.url, w.published_utc,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(w.pre), '’‘éèáíóúñ', '''''eeaioun'), '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' '))
             AS words_before,
           TRIM(REGEXP_REPLACE(REPLACE(REGEXP_REPLACE(
               TRANSLATE(LOWER(w.pre || ' ' || w.ngram || ' ' || w.post), '’‘éèáíóúñ', '''''eeaioun'),
               '[^a-z0-9 ''-]', ''), '''', ''), ' +', ' ')) AS window_text
    FROM news w
    JOIN market_names n ON n.last_word = w.word AND NOT n.name_ambiguous
),
mentions AS (
    SELECT DISTINCT gsis_id, base_name, url, published_utc, window_text,
           REGEXP_LIKE(' ' || window_text || ' ',
                       '.* (doubtful|questionable|limited|injury|injuries|injured|inactive|ruled|sidelined|ir'
                       || '|did not practice|didnt practice|dnp|day-to-day|week-to-week|concussion|hamstring|ankle'
                       || '|knee|sat out|sit out|sits out|sitting out|is out|be out|was out|remains out'
                       || '|out indefinitely|out for the season) .*') AS has_doubt,
           REGEXP_LIKE(' ' || window_text || ' ',
                       '.* (return from|returns from|returned from|returning from|returns after|returned after'
                       || '|returns to practice|returned to practice|back at practice|back to practice|activated'
                       || '|cleared|full participant|fully participated|full practice|no injury designation) .*')
             AS has_return
    FROM name_hits
    WHERE ENDSWITH(' ' || words_before, ' ' || first_words)
),
game_mentions AS (
    SELECT g.gsis_id, g.game_key, m.base_name, m.url, m.published_utc, m.window_text, m.has_doubt, m.has_return,
           m.published_utc >= DATEADD('hour', -72, g.cutoff_utc) AS is_recent
    FROM player_games g
    JOIN mentions m ON m.gsis_id = g.gsis_id AND m.published_utc < g.cutoff_utc
                   AND m.published_utc >= DATEADD('day', -31, g.cutoff_utc)
),
by_game AS (
    SELECT gsis_id, game_key,
           COUNT_IF(is_recent) AS recent_mentions,
           COUNT(DISTINCT IFF(is_recent, url, NULL)) AS recent_articles,
           COUNT_IF(is_recent AND has_doubt) AS recent_doubt,
           COUNT_IF(is_recent AND has_return) AS recent_return,
           COUNT_IF(NOT is_recent) AS usual_mentions,
           COUNT(DISTINCT IFF(is_recent, NULL, url)) AS usual_articles,
           COUNT_IF(NOT is_recent AND has_doubt) AS usual_doubt
    FROM game_mentions
    GROUP BY gsis_id, game_key
),
counts AS (
    SELECT g.gsis_id, g.game_key,
           COALESCE(b.recent_mentions, 0) AS recent_mentions, COALESCE(b.recent_articles, 0) AS recent_articles,
           COALESCE(b.recent_doubt, 0) AS recent_doubt, COALESCE(b.recent_return, 0) AS recent_return,
           COALESCE(b.usual_mentions, 0) AS usual_mentions, COALESCE(b.usual_articles, 0) AS usual_articles,
           COALESCE(b.usual_doubt, 0) AS usual_doubt
    FROM player_games g
    JOIN player_names n ON n.gsis_id = g.gsis_id AND NOT n.name_ambiguous
    LEFT JOIN by_game b ON b.gsis_id = g.gsis_id AND b.game_key = g.game_key
)
SELECT y.ticker, y.family, y.season, y.week, y.gsis_id, y.full_name, n.name_ambiguous,
       c.recent_mentions, c.usual_mentions, c.recent_articles, c.usual_articles,
       LN(1 + c.recent_mentions) AS news_log_mentions_72h,
       LN(1 + c.recent_articles) AS news_log_articles_72h,
       LN(1 + c.recent_articles) - LN(1 + c.usual_articles * 3 / 28) AS news_articles_vs_usual,
       c.recent_doubt / NULLIF(c.recent_mentions, 0) AS news_doubt_share_72h,
       c.recent_return / NULLIF(c.recent_mentions, 0) AS news_return_share_72h,
       c.recent_doubt / NULLIF(c.recent_mentions, 0) - c.usual_doubt / NULLIF(c.usual_mentions, 0)
         AS news_doubt_share_vs_usual
FROM yardage_markets y
JOIN player_names n ON n.gsis_id = y.gsis_id
LEFT JOIN counts c ON c.gsis_id = y.gsis_id AND c.game_key = y.game_key
ORDER BY y.ticker;
