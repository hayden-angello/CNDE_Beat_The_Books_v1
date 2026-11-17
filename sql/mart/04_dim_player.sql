-- dim_player: slowly changing dimension, type 2. One row per player per spell of unchanged
-- team, position and jersey number, so a fact can be joined to the player as he was that week.
--
-- History matters here: a receiver traded in October has two versions, and his September games
-- must stay with his old team. Weekly rosters are the source. A version starts when any tracked
-- attribute differs from the week before (gaps and islands), and it stays valid until the next
-- version starts, so weeks a player spends off every roster still resolve to his last version.
--   valid_from, valid_to: season * 100 + week; valid_to is exclusive, 999999 for the current version
--   last_seen: the last week this version actually appeared on a roster
CREATE OR REPLACE TABLE mart.dim_player AS
WITH flagged AS (
    SELECT r.*,
           IFF(LAG(season_week) OVER (PARTITION BY gsis_id ORDER BY season_week) IS NULL
               OR team IS DISTINCT FROM LAG(team) OVER (PARTITION BY gsis_id ORDER BY season_week)
               OR position IS DISTINCT FROM LAG(position) OVER (PARTITION BY gsis_id ORDER BY season_week)
               OR jersey_number IS DISTINCT FROM LAG(jersey_number) OVER (PARTITION BY gsis_id ORDER BY season_week),
               1, 0) AS is_change
    FROM stg.roster_week r
),
versioned AS (
    SELECT f.*,
           SUM(is_change) OVER (PARTITION BY gsis_id ORDER BY season_week
                                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS version
    FROM flagged f
),
spans AS (
    SELECT gsis_id, version,
           MAX_BY(full_name, season_week) AS full_name,
           MIN(team) AS team_abbr, MIN(position) AS position, MIN(jersey_number) AS jersey_number,
           MIN(season_week) AS valid_from, MAX(season_week) AS last_seen
    FROM versioned
    GROUP BY gsis_id, version
)
SELECT ROW_NUMBER() OVER (ORDER BY gsis_id, version) AS player_key,
       gsis_id, version, full_name, team_abbr, position, jersey_number,
       valid_from,
       COALESCE(LEAD(valid_from) OVER (PARTITION BY gsis_id ORDER BY version), 999999) AS valid_to,
       last_seen,
       version = MAX(version) OVER (PARTITION BY gsis_id) AS is_current
FROM spans;
