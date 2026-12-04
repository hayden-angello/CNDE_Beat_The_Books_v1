"""Load the operational store and read it back for the warehouse.

Run: python -m oltp.load      (needs OLTP_URL=postgresql://user:password@host:5432/dbname in .env)

Loading is an upsert throughout, so running it again changes nothing: reference rows are
updated in place when they differ, and quotes and picks are inserted only if they are new.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import logging
from pathlib import Path

import pandas as pd

from ingest import REPO_ROOT
from warehouse.engine import setting

log = logging.getLogger("oltp")

SCHEMA = Path(__file__).with_name("schema.sql")
SILVER = REPO_ROOT / "data" / "silver"
BOARD_HISTORY = REPO_ROOT / "data" / "board" / "history"

# what the warehouse reads: the same columns the file-based export produces
QUOTES_SQL = """
    SELECT p.fetched_at, p.game_id, b.book_key AS book, m.family, m.is_alt, q.player_id AS gsis_id,
           pl.full_name AS player_name, q.line::float8 AS line, q.over_price::float8 AS over_price,
           q.under_price::float8 AS under_price
    FROM prop_quote q
    JOIN odds_pull p USING (pull_id)
    JOIN sportsbook b USING (book_id)
    JOIN market_type m USING (market_type_id)
    JOIN player pl ON pl.player_id = q.player_id
    ORDER BY p.fetched_at, b.book_key, q.player_id, q.line"""
PICKS_SQL = """
    SELECT k.board_id, p.fetched_at, p.game_id, q.player_id AS gsis_id, b.book_key AS book, m.family, m.is_alt,
           q.line::float8 AS line, k.side,
           (CASE k.side WHEN 'over' THEN q.over_price ELSE q.under_price END)::float8 AS price,
           k.model_prob::float8 AS model_p_side,
           (CASE k.side WHEN 'over' THEN k.model_prob ELSE 1 - k.model_prob END)::float8 AS model_p_over,
           k.edge::float8 AS edge, k.flags, k.model_yards::float8 AS model_yards, bd.information,
           (t.pick_id IS NOT NULL) AS is_tracked
    FROM board_pick k
    JOIN board bd USING (board_id)
    JOIN prop_quote q USING (quote_id)
    JOIN odds_pull p USING (pull_id)
    JOIN sportsbook b USING (book_id)
    JOIN market_type m USING (market_type_id)
    LEFT JOIN tracked_pick t USING (pick_id)
    ORDER BY k.board_id, k.pick_id"""


def configured() -> bool:
    return bool(setting("OLTP_URL"))


def connect(url: str | None = None):
    import psycopg  # installed only where the operational store is used

    return psycopg.connect(url or setting("OLTP_URL"))


def apply_schema(conn) -> None:
    conn.execute(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()


def utc(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def number(value):
    return None if pd.isna(value) else int(round(float(value)))


def upsert_reference(conn, games: pd.DataFrame, rosters: pd.DataFrame) -> None:
    """Teams, games and each player's current team. A changed row is updated in place."""
    teams = sorted(set(games["home_team"]) | set(games["away_team"]) | set(rosters["team"].dropna()))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO team (abbr) VALUES (%s) ON CONFLICT (abbr) DO NOTHING", [(t,) for t in teams])
        ids = dict(cur.execute("SELECT abbr, team_id FROM team").fetchall())
        cur.executemany(
            """INSERT INTO game (game_id, season, week, kickoff_utc, home_team_id, away_team_id, home_score, away_score)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (game_id) DO UPDATE SET kickoff_utc = EXCLUDED.kickoff_utc,
                   home_score = EXCLUDED.home_score, away_score = EXCLUDED.away_score""",
            [(g.game_id, int(g.season), int(g.week), utc(g.kickoff_utc), ids[g.home_team], ids[g.away_team],
              number(g.home_score), number(g.away_score)) for g in games.itertuples()])
        latest = (rosters[rosters["gsis_id"].notna() & (rosters["gsis_id"] != "")]
                  .sort_values(["season", "week", "team"]).drop_duplicates("gsis_id", keep="last"))
        cur.executemany(
            """INSERT INTO player (player_id, full_name, position, team_id) VALUES (%s, %s, %s, %s)
               ON CONFLICT (player_id) DO UPDATE SET full_name = EXCLUDED.full_name, position = EXCLUDED.position,
                   team_id = EXCLUDED.team_id, updated_at = now()
               WHERE (player.full_name, player.position, player.team_id)
                     IS DISTINCT FROM (EXCLUDED.full_name, EXCLUDED.position, EXCLUDED.team_id)""",
            [(p.gsis_id, p.full_name, p.position, ids.get(p.team)) for p in latest.itertuples()])
    conn.commit()


def load_quotes(conn, props: pd.DataFrame) -> int:
    """Insert sportsbook quotes that are not stored yet and return how many were new."""
    matched = props["gsis_id"].notna() & props["game_id"].notna()
    if not matched.all():
        log.info("%d of %d sportsbook quotes left out of the store: not matched to a player or a game",
                 int((~matched).sum()), len(props))
    props = props[matched]
    with conn.cursor() as cur:
        before = cur.execute("SELECT COUNT(*) FROM prop_quote").fetchone()[0]
        cur.executemany("INSERT INTO sportsbook (book_key) VALUES (%s) ON CONFLICT DO NOTHING",
                        [(b,) for b in sorted(props["book"].unique())])
        cur.executemany("INSERT INTO market_type (family, is_alt) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        [(f, bool(a)) for f, a in props[["family", "is_alt"]].drop_duplicates().itertuples(index=False)])
        cur.executemany("INSERT INTO odds_pull (game_id, fetched_at) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        [(g, utc(t)) for g, t in props[["game_id", "fetched_at"]].drop_duplicates().itertuples(index=False)])
        cur.executemany(
            """INSERT INTO prop_quote (pull_id, book_id, market_type_id, player_id, line, over_price, under_price)
               SELECT p.pull_id, b.book_id, m.market_type_id, %(player)s, %(line)s, %(over)s, %(under)s
               FROM odds_pull p, sportsbook b, market_type m
               WHERE p.game_id = %(game)s AND p.fetched_at = %(at)s AND b.book_key = %(book)s
                 AND m.family = %(family)s AND m.is_alt = %(alt)s
                 AND EXISTS (SELECT 1 FROM player WHERE player_id = %(player)s)
               ON CONFLICT DO NOTHING""",
            [{"player": r.gsis_id, "line": float(r.line), "over": number(r.over_price), "under": number(r.under_price),
              "game": r.game_id, "at": utc(r.fetched_at), "book": r.book, "family": r.family, "alt": bool(r.is_alt)}
             for r in props.itertuples()])
        after = cur.execute("SELECT COUNT(*) FROM prop_quote").fetchone()[0]
    conn.commit()
    return after - before


def load_boards(conn, picks: pd.DataFrame) -> int:
    """Insert each saved board and the model's read on every quote it priced; return the new picks."""
    with conn.cursor() as cur:
        before = cur.execute("SELECT COUNT(*) FROM board_pick").fetchone()[0]
        boards = picks.groupby("board_id").agg(priced_at=("fetched_at", "max"), information=("information", "first"))
        cur.executemany("INSERT INTO board (board_id, priced_at, information) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        [(board_id, utc(b.priced_at), b.information) for board_id, b in boards.iterrows()])
        cur.executemany(
            """INSERT INTO board_pick (board_id, quote_id, side, model_prob, edge, model_yards, flags)
               SELECT %(board)s, q.quote_id, %(side)s, %(prob)s, %(edge)s, %(yards)s, %(flags)s
               FROM prop_quote q
               JOIN odds_pull p USING (pull_id) JOIN sportsbook b USING (book_id) JOIN market_type m USING (market_type_id)
               WHERE p.game_id = %(game)s AND p.fetched_at = %(at)s AND b.book_key = %(book)s
                 AND m.family = %(family)s AND m.is_alt = %(alt)s AND q.player_id = %(player)s AND q.line = %(line)s
               ON CONFLICT DO NOTHING""",
            [{"board": r.board_id, "side": r.side, "prob": round(float(r.model_p_side), 4),
              "edge": round(float(r.edge), 4), "yards": None if pd.isna(r.model_yards) else round(float(r.model_yards), 1),
              "flags": "" if pd.isna(r.flags) else r.flags, "game": r.game_id, "at": utc(r.fetched_at), "book": r.book,
              "family": r.family, "alt": bool(r.is_alt), "player": r.gsis_id, "line": float(r.line)}
             for r in picks.itertuples()])
        after = cur.execute("SELECT COUNT(*) FROM board_pick").fetchone()[0]
    conn.commit()
    return after - before


def track(conn, pick_id: int, stake_units: float = 1.0, note: str | None = None) -> None:
    """Add a board pick to the paper ledger, or update its stake and note if it is already there."""
    conn.execute("""INSERT INTO tracked_pick (pick_id, stake_units, note) VALUES (%s, %s, %s)
                    ON CONFLICT (pick_id) DO UPDATE SET stake_units = EXCLUDED.stake_units, note = EXCLUDED.note""",
                 (pick_id, stake_units, note))
    conn.commit()


def track_contract(conn, board_id: str, book: str, player_id: str, family: str, is_alt: bool, line: float,
                   stake_units: float = 1.0, note: str | None = None) -> int:
    """Track a pick named the way the board shows it (book, player, market, line). Returns 1 if it was found."""
    found = conn.execute(
        """SELECT k.pick_id FROM board_pick k
           JOIN prop_quote q USING (quote_id) JOIN sportsbook b USING (book_id) JOIN market_type m USING (market_type_id)
           WHERE k.board_id = %s AND b.book_key = %s AND q.player_id = %s AND m.family = %s AND m.is_alt = %s
             AND q.line = %s""", (board_id, book, player_id, family, is_alt, line)).fetchone()
    if not found:
        return 0
    track(conn, found[0], stake_units, note)
    return 1


def untrack(conn, pick_id: int) -> None:
    conn.execute("DELETE FROM tracked_pick WHERE pick_id = %s", (pick_id,))
    conn.commit()


def read(conn, sql: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql)
        return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])


def extract_quotes(conn=None) -> pd.DataFrame:
    return _extract(QUOTES_SQL, conn)


def extract_picks(conn=None) -> pd.DataFrame:
    return _extract(PICKS_SQL, conn)


def _extract(sql: str, conn) -> pd.DataFrame:
    own = conn is None
    conn = conn or connect()
    try:
        return read(conn, sql)
    finally:
        if own:
            conn.close()


def counts(conn) -> dict[str, int]:
    tables = ("team", "player", "game", "sportsbook", "market_type", "odds_pull", "prop_quote", "board", "board_pick",
              "tracked_pick")
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}


def load_from_stage(conn, stage_dir) -> dict[str, int]:
    """Bring the store up to date from the warehouse stage files: what a cloud job has without the lake."""
    stage_dir = Path(stage_dir)
    apply_schema(conn)
    games = pd.read_parquet(stage_dir / "nfl_games.parquet")
    rosters = pd.read_parquet(stage_dir / "nfl_rosters_weekly.parquet")
    upsert_reference(conn, games, rosters[rosters["season"] == rosters["season"].max()])
    quotes = stage_dir / "odds_quotes.parquet"
    if quotes.exists():
        load_quotes(conn, pd.read_parquet(quotes))
    picks = stage_dir / "board_picks.parquet"
    if picks.exists():
        frame = pd.read_parquet(picks)
        for board_id, board in frame.groupby("board_id"):
            load_boards(conn, board)
    log.info("operational store from %s: %s", stage_dir, counts(conn))
    return counts(conn)


def load_all(conn) -> dict[str, int]:
    """Bring the store up to date from the files the collectors and the board have written."""
    from pipeline import silver
    from warehouse import export

    apply_schema(conn)
    rosters = silver.read_seasons("weekly_rosters")
    rosters = rosters[rosters["season"] == rosters["season"].max()]
    upsert_reference(conn, export.nfl_games(), rosters)
    new_quotes = load_quotes(conn, pd.read_parquet(SILVER / "sportsbook_props.parquet")) \
        if (SILVER / "sportsbook_props.parquet").exists() else 0
    files = sorted(BOARD_HISTORY.glob("board_*.csv")) if BOARD_HISTORY.exists() else []
    new_picks = sum(load_boards(conn, pd.read_csv(f, parse_dates=["fetched_at"]).assign(board_id=f.stem))
                    for f in files)
    log.info("operational store: %d new quotes, %d new board picks; now %s", new_quotes, new_picks, counts(conn))
    return counts(conn)
