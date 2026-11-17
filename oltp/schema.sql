-- The operational store, in third normal form: every fact is stored once, in one place.
-- A price lives on the quote, not on the pick that used it; a player's team lives on the player.
-- Safe to run again: every statement is IF NOT EXISTS.

CREATE TABLE IF NOT EXISTS team (
    team_id  SERIAL PRIMARY KEY,
    abbr     TEXT NOT NULL UNIQUE
);

-- Current state only. A trade overwrites team_id here; the warehouse's type 2 dimension keeps
-- the history, which is the reason to have both stores.
CREATE TABLE IF NOT EXISTS player (
    player_id   TEXT PRIMARY KEY,                     -- nflverse gsis_id
    full_name   TEXT NOT NULL,
    position    TEXT,
    team_id     INT REFERENCES team,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS game (
    game_id       TEXT PRIMARY KEY,                   -- nflverse game id, e.g. 2026_10_LAC_BAL
    season        INT NOT NULL,
    week          INT NOT NULL,
    kickoff_utc   TIMESTAMPTZ NOT NULL,
    home_team_id  INT NOT NULL REFERENCES team,
    away_team_id  INT NOT NULL REFERENCES team,
    home_score    INT,                                -- filled in when the game ends
    away_score    INT,
    CHECK (home_team_id <> away_team_id)
);

CREATE TABLE IF NOT EXISTS sportsbook (
    book_id   SERIAL PRIMARY KEY,
    book_key  TEXT NOT NULL UNIQUE                    -- draftkings, fanduel, ...
);

CREATE TABLE IF NOT EXISTS market_type (
    market_type_id  SERIAL PRIMARY KEY,
    family          TEXT NOT NULL,                    -- rec_yds, rush_yds
    is_alt          BOOLEAN NOT NULL,                 -- an alternate line rather than the main one
    UNIQUE (family, is_alt)
);

-- One collection of prices for one game at one moment.
CREATE TABLE IF NOT EXISTS odds_pull (
    pull_id     BIGSERIAL PRIMARY KEY,
    game_id     TEXT NOT NULL REFERENCES game,
    fetched_at  TIMESTAMPTZ NOT NULL,
    UNIQUE (game_id, fetched_at)
);

-- One contract as one book showed it in one pull. A side the book did not quote stays NULL.
CREATE TABLE IF NOT EXISTS prop_quote (
    quote_id        BIGSERIAL PRIMARY KEY,
    pull_id         BIGINT NOT NULL REFERENCES odds_pull ON DELETE CASCADE,
    book_id         INT NOT NULL REFERENCES sportsbook,
    market_type_id  INT NOT NULL REFERENCES market_type,
    player_id       TEXT NOT NULL REFERENCES player,
    line            NUMERIC(6, 1) NOT NULL,
    over_price      INT,                              -- American odds
    under_price     INT,
    UNIQUE (pull_id, book_id, market_type_id, player_id, line),
    CHECK (over_price IS NOT NULL OR under_price IS NOT NULL)
);

-- One run of the edge board.
CREATE TABLE IF NOT EXISTS board (
    board_id     TEXT PRIMARY KEY,                    -- board_<UTC stamp of its prices>
    priced_at    TIMESTAMPTZ NOT NULL,
    information  TEXT NOT NULL                        -- friday or pregame: what the model knew
);

-- What the model said about one quote on one board. The price is not repeated: it is the quote's.
CREATE TABLE IF NOT EXISTS board_pick (
    pick_id      BIGSERIAL PRIMARY KEY,
    board_id     TEXT NOT NULL REFERENCES board ON DELETE CASCADE,
    quote_id     BIGINT NOT NULL REFERENCES prop_quote,
    side         TEXT NOT NULL CHECK (side IN ('over', 'under')),
    model_prob   NUMERIC(6, 4) NOT NULL CHECK (model_prob BETWEEN 0 AND 1),
    edge         NUMERIC(7, 4) NOT NULL,
    model_yards  NUMERIC(6, 1),
    flags        TEXT NOT NULL DEFAULT '',
    UNIQUE (board_id, quote_id)
);

-- The picks a person decided to follow. The board suggests; this is the paper ledger.
CREATE TABLE IF NOT EXISTS tracked_pick (
    pick_id      BIGINT PRIMARY KEY REFERENCES board_pick ON DELETE CASCADE,
    tracked_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    stake_units  NUMERIC(6, 2) NOT NULL DEFAULT 1 CHECK (stake_units > 0),
    note         TEXT
);

CREATE INDEX IF NOT EXISTS prop_quote_player_idx ON prop_quote (player_id, market_type_id, line);
CREATE INDEX IF NOT EXISTS board_pick_board_idx ON board_pick (board_id);
