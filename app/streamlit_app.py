"""Market vs. Model: the dashboard on the warehouse.

Run: streamlit run app/streamlit_app.py        (after python -m warehouse.build)

Every number on screen is a query against the warehouse: the local DuckDB file by default,
Snowflake when WAREHOUSE_TARGET=snowflake. Nothing is computed in the app that the SQL does not
already define, so the app, the reports and Claude over MCP always agree.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # so `streamlit run` finds the repo's packages from any working directory

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from oltp import store  # noqa: E402
from warehouse import DUCKDB_PATH, REPORTS, queries, whales  # noqa: E402
from warehouse.engine import Warehouse, setting  # noqa: E402

BLUE, ORANGE, AQUA, NEUTRAL = "#2a78d6", "#eb6834", "#1baf7a", "#c3c2b7"
FAMILY = {"rec_yds": "Receiving yards", "rush_yds": "Rushing yards", "game_winner": "Game winner"}
SIDES = ("over", "under")
ALL_GAMES = "All games"
TOP_PER_SIDE = 5  # how many of a market's overs, and of its unders, the edge board lists under the main table
PICK_VIEWS = ("Most recent", "Biggest hits", "Biggest misses")
EV_METHODS = {"sharp": "Pinnacle/Circa, same line", "sharp_shift": "Pinnacle/Circa, moved to this line",
              "consensus": "Our other books", "sharp_shift+consensus": "Moved sharp line and our books (stricter)",
              "none": "No fair price"}
EV_KEY = ["board_id", "book", "gsis_id", "family", "line", "side"]  # one side of one contract on one board
EV_HELP = ("Fair probability times the decimal price, minus 1: what one unit returns on average if the fair price is "
           "right. +5% means 5 cents a dollar.")
SAMPLE_PICKS = 10  # graded picks listed under the scorecard
UNITS_HELP = ("A unit is one stake of the same size on every pick. A pick that loses costs 1 unit. A pick that wins "
              "pays what its price pays on 1 unit: 0.91 at -110, 1.20 at +120. So -2.00 means that one unit on every "
              "graded pick would have lost two stakes in total.")
CENTRAL = "America/Chicago"
WHALE_HOURS = [24, 72, 168]  # the week's games fit in the longest
WHALE_SIZES = [1_000, 2_500, 5_000, 10_000, 25_000, 50_000, 100_000]
WHALE_PHASES = {"Before kickoff": "before kickoff", "After kickoff": "after kickoff", "Any time": None}
TOP_WHALE_ORDERS = 10  # single orders listed above the game cards
WHALE_RECORD_HOURS = 24 * 365  # the record of how orders ended reaches back over the whole trade tape
WHALE_PROFIT_HELP = ("What the order returns if it is held until the market settles: $1 a contract when its side is "
                     "right, nothing when it is not, minus what was paid. Before Kalshi's fee.")
# How a Kalshi NFL series reads on screen: KXNFL + an optional period + the kind of market.
MARKET_PERIODS = {"1H": "First half", "2H": "Second half", "1Q": "1st quarter", "2Q": "2nd quarter",
                  "3Q": "3rd quarter", "4Q": "4th quarter"}
MARKET_KINDS = {"GAME": "Game winner", "": "Winner", "SPREAD": "Spread", "TOTAL": "Total points",
                "TEAMTOTAL": "Team total", "TD": "Touchdown scorer", "FIRSTTD": "First touchdown",
                "REC": "Receptions", "RECYDS": "Receiving yards", "RSHYDS": "Rushing yards", "RSHATT": "Rush attempts",
                "PASSYDS": "Passing yards", "PASSTDS": "Passing touchdowns", "PASSATT": "Pass attempts",
                "PASSCOMP": "Completions"}
# Every contract on the latest board. rank_for_side = 1 marks a player's best-priced contract on a side of a
# market; the model's line for the game itself (home win probability, home margin, total points) rides along.
BOARD_SQL = """
    SELECT k.board_id, p.full_name AS player, p.position, g.away_team || ' at ' || g.home_team AS game,
           g.away_team, g.home_team, mg.model_home_prob, mg.model_margin, mg.model_total,
           ROW_NUMBER() OVER (PARTITION BY k.gsis_id, k.family, k.side
                              ORDER BY k.edge DESC, k.book, k.line) AS rank_for_side,
           k.family, k.is_alt, k.line, k.side, k.book, k.price, k.breakeven, k.model_p_side, k.edge, k.model_yards,
           k.flags, k.is_unflagged, k.is_tracked, k.result, k.actual_yards, k.profit_units, k.closing_price, k.clv,
           k.line_move_toward_pick, k.priced_utc, g.kickoff_utc, k.gsis_id,
           w.wind_mph, w.gust_mph, w.precip_mm
    FROM mart.fact_pick k
    JOIN mart.dim_player p ON p.player_key = k.player_key
    JOIN mart.dim_game g ON g.game_key = k.game_key
    LEFT JOIN mart.fact_kickoff_weather w ON w.game_key = g.game_key
    LEFT JOIN raw.model_game_predictions mg ON mg.game_id = g.game_id
    WHERE k.board_id = (SELECT MAX(board_id) FROM mart.fact_pick)
    ORDER BY k.edge DESC"""

st.set_page_config(page_title="Market vs. Model", layout="wide")


def open_warehouse():
    """The warehouse the rest of the app reads, or None when this machine has no copy yet."""
    target = setting("WAREHOUSE_TARGET", "duckdb")
    if target == "duckdb" and not DUCKDB_PATH.exists():
        return None
    try:
        return Warehouse(read_only=True)
    except (Exception, SystemExit):
        return None


@st.cache_data(ttl=300, show_spinner=False)
def run_sql(sql: str) -> pd.DataFrame:
    wh = open_warehouse()
    if wh is None:
        raise RuntimeError("No warehouse is open on this machine.")
    try:
        return wh.query(sql)
    finally:
        wh.close()


@st.cache_data(ttl=300, show_spinner=False)
def run_named(name: str) -> pd.DataFrame | None:
    """A named analysis query, or None when its source has not been collected yet."""
    wh = open_warehouse()
    if wh is None:
        return None
    try:
        return None if queries.missing_sources(wh, name) else queries.run(wh, name)
    finally:
        wh.close()


def report(name: str) -> dict | None:
    """A build report for the warehouse the app is reading: reports/snowflake/ on Snowflake, reports/ locally."""
    folder = REPORTS / "snowflake" if setting("WAREHOUSE_TARGET", "duckdb") == "snowflake" else REPORTS
    path = folder / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def percent(columns: list[str]) -> dict:
    return {c: st.column_config.NumberColumn(format="percent") for c in columns}


def line_chart(frame: pd.DataFrame, x: str, y: str, series: str, order: list[str], x_title: str, y_title: str,
               reverse_x: bool = False, y_domain: list[float] | None = None) -> alt.Chart:
    """Two or three lines in the fixed series colours, each with points and a tooltip."""
    scale = alt.Scale(domain=order, range=[BLUE, ORANGE, AQUA][:len(order)])
    return (alt.Chart(frame).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=60, filled=True))
            .encode(x=alt.X(f"{x}:Q", title=x_title, scale=alt.Scale(reverse=reverse_x)),
                    y=alt.Y(f"{y}:Q", title=y_title, scale=alt.Scale(domain=y_domain) if y_domain else alt.Scale(zero=False)),
                    color=alt.Color(f"{series}:N", scale=scale, legend=alt.Legend(title=None, orient="top")),
                    tooltip=[alt.Tooltip(f"{series}:N", title=""), alt.Tooltip(f"{x}:Q", title=x_title, format=".2f"),
                             alt.Tooltip(f"{y}:Q", title=y_title, format=".4f")])
            .properties(height=320))


def central(times: pd.Series) -> pd.Series:
    """The warehouse's UTC timestamps as Central time."""
    return pd.to_datetime(times).dt.tz_localize("UTC").dt.tz_convert(CENTRAL)


def clock(moment: pd.Timestamp) -> str:
    """A UTC moment from the warehouse as Central time, such as 'Sun Dec 6, 12:00 PM'."""
    local = pd.Timestamp(moment).tz_localize("UTC").tz_convert(CENTRAL)
    return f"{local:%a %b} {local.day}, {local.hour % 12 or 12}:{local:%M %p}"


def top_sides(board: pd.DataFrame, disagreements: pd.DataFrame) -> None:
    """Under the board: each market's largest edges on the over and on the under, whatever their caution."""
    st.markdown(f"**The top {TOP_PER_SIDE} overs and unders in each market**")
    st.caption("The largest edges on each side, at the minimum edge, books, game and player chosen above. A side "
               "with fewer "
               f"than {TOP_PER_SIDE} disagreements lists the ones it has. The switch for established, healthy "
               "players does not apply here: every over carries a caution, because the model's overs lost in the "
               "backtest.")
    for family in [f for f in FAMILY if f in set(board["family"])]:
        for place, side in zip(st.columns(2), SIDES):
            rows = disagreements[(disagreements["family"] == family) & (disagreements["side"] == side)]
            top = rows.sort_values("edge", ascending=False).head(TOP_PER_SIDE)
            place.markdown(f"**{FAMILY[family]}: {side}s** · {len(top)} of {len(rows)} disagreements")
            if top.empty:
                place.caption(f"No {side} in this market has an edge at these settings.")
                continue
            columns = ["player", "game", "line", "model_yards", "price", "book", "edge", "result", "flags"]
            place.dataframe(top[columns], hide_index=True, use_container_width=True, column_config={
                **percent(["edge"]),
                "line": st.column_config.NumberColumn("Line", format="%g"),
                "model_yards": st.column_config.NumberColumn("Model yards", format="%.0f"),
                "price": st.column_config.NumberColumn("Price", format="%+d"),
                "flags": st.column_config.TextColumn("Caution")})


def with_bet(contracts: pd.DataFrame) -> pd.DataFrame:
    """The board's rows with the two columns the tables print: the market's name and the bet as text."""
    # built row by row: on an empty frame, string + float Series arithmetic fails on Arrow-backed strings
    bet = [f"{side} {line:g}{' (alt)' if pd.notna(alt) and bool(alt) else ''}"
           for side, line, alt in zip(contracts["side"], contracts["line"], contracts["is_alt"])]
    return contracts.assign(market=contracts["family"].map(FAMILY),
                            bet=pd.Series(bet, index=contracts.index, dtype=object))


def game_browser(contracts: pd.DataFrame, games: list[str], chosen: str) -> None:
    """Under the lists: everything the board priced for one game, whether or not the model sees an edge."""
    st.markdown("**Browse a game**")
    left, mid, right = st.columns([2, 2, 2])
    game = left.selectbox("Game to browse", games, index=games.index(chosen) if chosen in games else len(games) - 1,
                          help="Follows the game chosen at the top of the page. With all games chosen there, it "
                               "opens on the last game to kick off.")
    market = mid.radio("Market", ["Both", *[FAMILY[f] for f in FAMILY if f in set(contracts["family"])]],
                       horizontal=True)
    name = right.text_input("Player in this game", placeholder="Any player: type part of a name")
    of_game = with_bet(contracts[contracts["game"] == game])
    first = of_game.iloc[0]
    line = ""
    if pd.notna(first["model_home_prob"]):
        home_wins = float(first["model_home_prob"])
        favourite, chance = ((first["home_team"], home_wins) if home_wins >= 0.5
                             else (first["away_team"], 1 - home_wins))
        line = (f" · the model's line: {favourite} {chance:.0%} to win, by {abs(float(first['model_margin'])):.1f} "
                f"points, {float(first['model_total']):.1f} points in total")
    slate_games, slate_players = load_slate()
    if slate_games is not None and game in set(slate_games["game"]):
        line += " · " + second_model_sentence(slate_games[slate_games["game"] == game].iloc[0])
        shown_players = slate_players[slate_players["game"] == game]
    else:
        shown_players = None
    st.caption(f"{game} · kickoff {clock(first['kickoff_utc'])} Central{line}. Every contract the books priced and "
               "the model scored, with an edge or without. A negative edge means the price is better than the "
               "model's probability, so there is no bet.")
    shown = of_game if market == "Both" else of_game[of_game["market"] == market]
    if name.strip():
        shown = shown[shown["player"].str.contains(name.strip(), case=False, regex=False)]
    tiles = st.columns(4)
    tiles[0].metric("Contracts priced", f"{len(shown):,}")
    tiles[1].metric("Players", f"{shown['gsis_id'].nunique():,}")
    tiles[2].metric("With an edge", f"{int((shown['edge'] > 0).sum()):,}")
    tiles[3].metric("On established, healthy players", f"{int(shown['is_unflagged'].sum()):,}",
                    help="Unders with no caution: the kind of pick the scorecard calls an unflagged under.")
    columns = ["player", "position", "market", "bet", "book", "price", "breakeven", "model_p_side", "edge",
               "model_yards", "flags", "result", "actual_yards"]
    config = {
        **percent(["breakeven", "model_p_side", "edge"]),
        "price": st.column_config.NumberColumn("Price", format="%+d"),
        "model_p_side": st.column_config.NumberColumn("Model", format="percent"),
        "breakeven": st.column_config.NumberColumn("Break-even", format="percent"),
        "model_yards": st.column_config.NumberColumn("Model yards", format="%.0f"),
        "flags": st.column_config.TextColumn("Caution", width="medium")}
    if shown_players is not None:
        from model_v2.slate import annotate_contracts
        shown = annotate_contracts(shown, shown_players)
        columns = ["player", "position", "market", "bet", "book", "price", "breakeven", "model_p_side", "edge",
                   "model_yards", "second_p", "second_edge", "second_yards", "flags", "result", "actual_yards"]
        config["second_p"] = st.column_config.NumberColumn("Second model", format="percent")
        config["second_edge"] = st.column_config.NumberColumn("Second edge", format="percent")
        config["second_yards"] = st.column_config.NumberColumn("Second model yards", format="%.0f")
    st.dataframe(shown.sort_values(["player", "market", "line", "book"])[columns], hide_index=True,
                 use_container_width=True, height=460, column_config=config)


def board_tab() -> None:
    if run_named("pick_scorecard") is None:
        st.info("No edge board has been loaded yet. Run `python -m ingest.odds_api props`, `python -m pipeline.odds`, "
                "`python -m pipeline.board` and then `python -m warehouse.build`.")
        return
    contracts = run_sql(BOARD_SQL)
    board = contracts[(contracts["edge"] > 0) & (contracts["rank_for_side"] == 1)]  # one row per player, market, side
    priced, kickoff = board["priced_utc"].max(), board["kickoff_utc"].min()
    st.caption(f"Board {board['board_id'].iloc[0]} · prices as of {priced:%b %d, %H:%M} UTC · first kickoff "
               f"{kickoff:%b %d, %H:%M} UTC · paper tracking only: no rule here has beaten its price in a backtest.")
    left, mid, right = st.columns([2, 1, 2])
    only_clean = left.toggle("Only unders on established, healthy players", value=True,
                             help="The model's least-bad spot in backtests. Everything else carries a caution.")
    min_edge = mid.slider("Minimum edge", 0.0, 0.25, 0.0, 0.01, format="%.2f")
    books = right.multiselect("Books", sorted(board["book"].unique()), placeholder="All books")
    games = contracts.sort_values("kickoff_utc")["game"].drop_duplicates().tolist()
    game_left, game_right = st.columns([2, 3])
    game = game_left.selectbox("Game", [ALL_GAMES, *games])
    name = game_right.text_input("Player", placeholder="Any player: type part of a name")
    disagreements = board[board["edge"] >= min_edge]
    if books:
        disagreements = disagreements[disagreements["book"].isin(books)]
    if game != ALL_GAMES:
        disagreements = disagreements[disagreements["game"] == game]
    if name.strip():
        disagreements = disagreements[disagreements["player"].str.contains(name.strip(), case=False, regex=False)]
    disagreements = with_bet(disagreements)
    ev = ev_board()
    if ev is not None:  # each contract's EV against the sharp books, for the side the model picked
        disagreements = disagreements.merge(ev[[*EV_KEY, "ev_pct", "fair_price", "is_high_priority"]], on=EV_KEY,
                                            how="left")
    else:
        disagreements = disagreements.assign(ev_pct=None, fair_price=None, is_high_priority=False)
    high_priority(ev, board["board_id"].iloc[0])
    shown = disagreements[disagreements["is_unflagged"] | (not only_clean)]
    tiles = st.columns(4)
    tiles[0].metric("Disagreements shown", f"{len(shown):,}")
    tiles[1].metric("Largest edge", f"{shown['edge'].max():+.1%}" if len(shown) else "none")
    tiles[2].metric("Graded so far", f"{int(shown['result'].isin(['won', 'lost']).sum()):,}")
    tiles[3].metric("Tracked", f"{int(shown['is_tracked'].sum()):,}")
    st.markdown("**Every disagreement**")
    columns = ["player", "position", "game", "wind_mph", "gust_mph", "precip_mm", "market", "bet", "price", "book",
               "breakeven", "model_p_side", "edge", "ev_pct", "fair_price", "is_high_priority", "model_yards", "flags",
               "result", "actual_yards", "clv", "line_move_toward_pick"]
    st.dataframe(shown[columns], hide_index=True, use_container_width=True, column_config={
        **percent(["breakeven", "model_p_side", "edge", "clv"]),
        "ev_pct": st.column_config.NumberColumn("EV vs sharp", format="%+.1f%%", help=EV_HELP),
        "fair_price": st.column_config.NumberColumn("Fair price", format="%+d"),
        "is_high_priority": st.column_config.CheckboxColumn("High priority"),
        "wind_mph": st.column_config.NumberColumn("Wind (mph)", format="%.1f",
                                                  help="Max sustained wind over the kickoff hour and the next two."),
        "gust_mph": st.column_config.NumberColumn("Gust (mph)", format="%.1f"),
        "precip_mm": st.column_config.NumberColumn("Precip (mm)", format="%.1f"),
        "price": st.column_config.NumberColumn("Price", format="%+d"),
        "model_p_side": st.column_config.NumberColumn("Model", format="percent"),
        "breakeven": st.column_config.NumberColumn("Break-even", format="percent"),
        "model_yards": st.column_config.NumberColumn("Model yards", format="%.0f"),
        "flags": st.column_config.TextColumn("Caution", width="large"),
        "clv": st.column_config.NumberColumn("Closing line value", format="percent",
                                             help="Break-even of the book's last price minus the price taken."),
        "line_move_toward_pick": st.column_config.NumberColumn("Line moved toward pick (yds)", format="%+.1f")})
    top_sides(board, disagreements)
    game_browser(contracts, games, game)
    if store.configured() and len(shown):
        with st.form("track"):
            options = {f"{r.player}: {r.bet} at {r.book} ({r.price:+.0f})": r for r in shown.itertuples()}
            chosen = st.multiselect("Track picks in the paper ledger", list(options))
            note = st.text_input("Note", placeholder="Why this one?")
            if st.form_submit_button("Save to ledger") and chosen:
                conn = store.connect()
                try:
                    saved = sum(store.track_contract(conn, options[c].board_id, options[c].book, options[c].gsis_id,
                                                     options[c].family, bool(options[c].is_alt), float(options[c].line),
                                                     note=note or None) for c in chosen)
                finally:
                    conn.close()
                st.success(f"Saved {saved} pick(s) to the operational store. The scorecard picks them up on the next "
                           "warehouse build.")
    else:
        st.caption("Set OLTP_URL to track picks in the paper ledger from this page.")


def ev_board() -> pd.DataFrame | None:
    """The newest +EV board, or None before pipeline.ev has run (no OddsPapi key needed: our books' consensus)."""
    frame = run_named("ev_board")
    return None if frame is None or frame.empty else frame.assign(method_label=frame["method"].map(EV_METHODS))


def ev_columns(extra: list[str] | None = None) -> dict:
    return {**percent(["breakeven", "fair_p", "model_p_side"]),
            "price": st.column_config.NumberColumn("Price", format="%+d"),
            "fair_price": st.column_config.NumberColumn("Fair price", format="%+d",
                                                        help="The fair probability as American odds."),
            "breakeven": st.column_config.NumberColumn("Break-even", format="percent"),
            "fair_p": st.column_config.NumberColumn("Fair", format="percent"),
            "ev_pct": st.column_config.NumberColumn("EV", format="%+.1f%%", help=EV_HELP),
            "model_p_side": st.column_config.NumberColumn("Model", format="percent",
                                                          help="Our yards model's probability of this side."),
            "method_label": st.column_config.TextColumn("Fair price from", width="medium"),
            "fair_books": st.column_config.TextColumn("Books used"),
            "is_high_priority": st.column_config.CheckboxColumn("High priority"),
            "flags": st.column_config.TextColumn("Caution", width="medium"),
            **(extra or {})}


def high_priority(ev: pd.DataFrame | None, board_id: str) -> None:
    """On the edge board: the sides that are +EV against the sharp books and that the model also favours."""
    st.markdown("**High priority plays: +EV and the model agrees**")
    if ev is None:
        st.caption("No +EV board yet: `python -m pipeline.ev` prices each new edge board.")
        return
    if ev["board_id"].iloc[0] != board_id:
        st.caption(f"The newest +EV board ({ev['board_id'].iloc[0]}) is not this edge board's, so it is not shown "
                   "here: see the +EV tab.")
        return
    plays = with_bet(ev[ev["is_high_priority"]])
    st.caption("A book's price beats the fair price from the sharp books by at least 3% (5% when moved from another "
               "line or taken from our other books), and our yards model, on its own, also puts that side above its "
               "break-even. Two independent reasons, so these come first. Still paper tracking: the model's overs "
               "lost in the backtest, so an over here keeps its caution.")
    if plays.empty:
        st.caption("None on this board.")
        return
    columns = ["player", "game", "market", "bet", "book", "price", "fair_price", "ev_pct", "model_p_side",
               "method_label", "flags", "result"]
    st.dataframe(plays[columns], hide_index=True, use_container_width=True, column_config=ev_columns())


def ev_tab() -> None:
    ev = ev_board()
    if ev is None:
        st.info("No +EV board has been loaded yet. Each refresh run builds one right after the edge board "
                "(`python -m ingest.oddspapi` then `python -m pipeline.ev`), and the next warehouse build loads it.")
        return
    priced = ev[ev["method"] != "none"]
    sharp = ev["method"].str.startswith("sharp")
    st.caption(f"+EV board {ev['board_id'].iloc[0]} · prices as of {ev['priced_utc'].max():%b %d, %H:%M} UTC. "
               "Each side of each contract is priced against a fair probability: Pinnacle and Circa's price with "
               "the vig removed (the strictest of four ways), moved to the book's line when theirs differs, or "
               "else the median of our other books. A side is +EV when the price beats it by 3% (5% when moved "
               "or from our books). Fair prices come from OddsPapi's free plan.")
    tiles = st.columns(4)
    tiles[0].metric("Sides with a fair price", f"{len(priced):,} of {len(ev):,}")
    tiles[1].metric("Priced off the sharp books", f"{int(sharp.sum()):,}")
    tiles[2].metric("+EV sides", f"{int(ev['is_plus_ev'].sum()):,}")
    tiles[3].metric("High priority", f"{int(ev['is_high_priority'].sum()):,}",
                    help="+EV, and our yards model also puts the side above its break-even.")
    left, mid, right = st.columns([2, 2, 2])
    only_plus = left.toggle("Only +EV sides", value=True)
    min_ev = mid.slider("Minimum EV (%)", -10.0, 20.0, 0.0, 0.5,
                        help="Applies to every side shown, +EV or not.")
    methods = right.multiselect("Fair price from", [EV_METHODS[m] for m in EV_METHODS if m in set(ev["method"])],
                                placeholder="Any source")
    game_left, game_right, book_place = st.columns([2, 2, 2])
    games = ev.sort_values("kickoff_utc")["game"].drop_duplicates().tolist()
    game = game_left.selectbox("Game", [ALL_GAMES, *games], key="ev_game")
    name = game_right.text_input("Player", placeholder="Any player: type part of a name", key="ev_player")
    books = book_place.multiselect("Books", sorted(ev["book"].unique()), placeholder="All books", key="ev_books")
    shown = ev[ev["is_plus_ev"] | (not only_plus)]
    shown = shown[shown["ev_pct"].fillna(-1e9) >= min_ev] if min_ev > -10 else shown
    if methods:
        shown = shown[shown["method_label"].isin(methods)]
    if game != ALL_GAMES:
        shown = shown[shown["game"] == game]
    if books:
        shown = shown[shown["book"].isin(books)]
    if name.strip():
        shown = shown[shown["player"].str.contains(name.strip(), case=False, regex=False)]
    shown = with_bet(shown)
    columns = ["is_high_priority", "player", "position", "game", "market", "bet", "book", "price", "breakeven",
               "fair_p", "fair_price", "ev_pct", "method_label", "fair_books", "model_p_side", "flags", "result",
               "actual_yards"]
    st.dataframe(shown[columns], hide_index=True, use_container_width=True, height=480, column_config=ev_columns(
        {"actual_yards": st.column_config.NumberColumn("Yards", format="%.0f")}))
    if ev["is_suspicious"].any():
        st.caption(f"{int(ev['is_suspicious'].sum())} side(s) beat the fair price by more than 20%. That is almost "
                   "always a stale or mismatched price, so they are left out of +EV.")
    st.markdown("**How the +EV sides have done**")
    st.caption("Each +EV side once, from the last board before its kickoff. Hit rate against the average break-even "
               "of the prices: a side wins money over time only if it beats that. " + UNITS_HELP)
    record = run_named("ev_record")
    if record is None or record.empty:
        st.caption("Nothing graded yet.")
    else:
        st.dataframe(record, hide_index=True, use_container_width=True, column_config={
            **percent(["hit_rate", "avg_breakeven"]),
            "avg_ev_pct": st.column_config.NumberColumn("Average EV", format="%+.1f%%"),
            "units": st.column_config.NumberColumn("Units", format="%+.2f")})


def pick_samples() -> None:
    """Under the scorecard: how individual graded picks ended, so the totals can be read against real results."""
    results = run_named("pick_results")
    if results is None or results.empty:
        return
    graded = results[results["result"].isin(["won", "lost"])]
    st.markdown("**How individual picks ended**")
    left, right = st.columns([3, 2])
    view = left.radio("Which picks to list", PICK_VIEWS, horizontal=True, label_visibility="collapsed")
    game = right.selectbox("Game", [ALL_GAMES, *results["game"].drop_duplicates()], label_visibility="collapsed",
                           help="Choose a game to list every pick on it, graded or not.")
    waiting = int((results["result"] == "open").sum())
    if game != ALL_GAMES:
        rows = results[results["game"] == game]  # every pick on the game, the largest edge first
        st.caption(f"All {len(rows)} picks on {game}, the largest edge first. A pick with no result is on a game "
                   "that is not graded yet.")
    else:
        if view == "Biggest hits":
            rows = graded[graded["result"] == "won"].sort_values("margin_yards", ascending=False)
        elif view == "Biggest misses":
            rows = graded[graded["result"] == "lost"].sort_values("margin_yards")
        else:
            rows = graded  # the query returns the newest game first
        rows = rows.head(SAMPLE_PICKS)
        st.caption(f"{len(rows)} of the {len(graded):,} graded picks the table above counts. A hit or a miss is "
                   "ranked by how many yards the player finished from the line."
                   + (f" {waiting:,} more picks are on games that are not graded yet." if waiting else ""))
    if rows.empty:
        return
    table = pd.DataFrame({
        "day": central(rows["kickoff_utc"]),
        "game": rows["game"],
        "player": rows["player"],
        "bet": rows["side"].str.capitalize() + " " + rows["line"].map("{:g}".format) + " "
               + rows["family"].map(FAMILY).str.lower(),
        "price": rows["price"],
        "book": rows["book"],
        "model_yards": rows["model_yards"],
        "actual_yards": rows["actual_yards"],
        "margin_yards": rows["margin_yards"],
        "result": rows["result"].str.capitalize(),
        "profit_units": rows["profit_units"],
        "pick_type": rows["pick_type"],
        "minutes_before_kickoff": rows["minutes_before_kickoff"],
    })
    st.dataframe(table, hide_index=True, use_container_width=True, column_config={
        "day": st.column_config.DatetimeColumn("Game day", format="ddd MMM D"),
        "game": "Game",
        "player": "Player",
        "bet": st.column_config.TextColumn("Pick", width="medium"),
        "price": st.column_config.NumberColumn("Price", format="%+d"),
        "book": "Book",
        "model_yards": st.column_config.NumberColumn("Model yards", format="%.0f"),
        "actual_yards": st.column_config.NumberColumn("Actual yards", format="%.0f"),
        "margin_yards": st.column_config.NumberColumn(
            "Margin (yds)", format="%+.1f",
            help="How far the player finished on the pick's side of the line. An under at 60.5 on a player who "
                 "gained 40 is +20.5. Negative means the pick missed by that much."),
        "result": "Result",
        "profit_units": st.column_config.NumberColumn("Units", format="%+.2f", help=UNITS_HELP),
        "pick_type": "Kind of pick",
        "minutes_before_kickoff": st.column_config.NumberColumn(
            "Price read (min before kickoff)", format="%d",
            help="How long before kickoff the last board read this price.")})


def scorecard_tab() -> None:
    card = run_named("pick_scorecard")
    if card is None:
        st.info("No picks to score yet.")
        return
    graded = int((card["won"] + card["lost"]).sum())
    tiles = st.columns(4)
    tiles[0].metric("Picks", f"{int(card['picks'].sum()):,}")
    tiles[1].metric("Graded", f"{graded:,}")
    tiles[2].metric("Units won or lost", f"{card['profit_units'].sum():+.2f}" if graded else "none yet",
                    help=UNITS_HELP)
    tiles[3].metric("Lines that moved toward the pick", f"{int(card['lines_moved_toward'].sum())} of "
                    f"{int((card['lines_moved_toward'] + card['lines_moved_against']).sum())} that moved")
    st.dataframe(card, hide_index=True, use_container_width=True, column_config={
        **percent(["hit_rate", "breakeven_needed", "roi", "avg_clv"]),
        "profit_units": st.column_config.NumberColumn("profit_units", format="%+.2f", help=UNITS_HELP)})
    st.caption("A hit rate only means something beside the break-even of the prices taken. Closing line value "
               "compares the price on the board with the same book's last price before kickoff.")
    with st.expander("What the three kinds of pick are, and which price a pick is graded at"):
        st.markdown(
            "- **Unflagged under**: an under on a player the board shows no caution for, meaning he is established "
            "and healthy. It is the one kind of pick the model was not clearly bad at in backtests.\n"
            "- **Flagged: under**: an under with a caution, such as a player on the injury report, back from a long "
            "layoff, or with few career games.\n"
            "- **Flagged: over**: every over. Each one carries a caution because the model's overs lost in the "
            "backtest.\n"
            "- **The price.** The board is saved several times before a game. A pick is graded at the price on the "
            "last board made before kickoff, and the table below shows how long before kickoff that price was read. "
            "A pick the last board no longer liked is dropped, not graded.")
    by_game = run_named("pick_scorecard_by_game")
    if by_game is not None and len(by_game):
        st.markdown("**Game by game**")
        games = by_game.assign(day=central(by_game["kickoff_utc"]))
        st.dataframe(games[["day", "game", "picks", "still_open", "won", "lost", "push_or_void", "hit_rate",
                            "breakeven_needed", "profit_units", "roi"]],
                     hide_index=True, use_container_width=True, height=320, column_config={
                         **percent(["hit_rate", "breakeven_needed", "roi"]),
                         "day": st.column_config.DatetimeColumn("Game day", format="ddd MMM D"),
                         "game": "Game",
                         "profit_units": st.column_config.NumberColumn("profit_units", format="%+.2f", help=UNITS_HELP)})
        st.caption("The same picks as the table above, split by game, the newest first. A game with every pick in "
                   "still_open has not been graded yet.")
    pick_samples()


def model_tab() -> None:
    table = run_named("model_vs_market")
    if table is None or table.empty:
        st.info("No model comparison has been loaded yet. It appears after `python -m pipeline.gold` and "
                "`python -m warehouse.build`.")
        return
    overall = table[table["season"].isna()].set_index("family")
    tiles = st.columns(3)
    for tile, family in zip(tiles, FAMILY):
        row = overall.loc[family]
        tile.metric(f"{FAMILY[family]}: model minus Kalshi (Brier)", f"{row['model_minus_kalshi']:+.4f}",
                    help=f"Kalshi {row['brier_kalshi']:.4f}, model {row['brier_model']:.4f} on {int(row['markets']):,} "
                         "liquid markets. Above zero means Kalshi priced it better.")
    st.caption("Brier score is the mean squared gap between a probability and what happened; lower is better. "
               "Kalshi is ahead on all three markets.")
    shown = table.assign(market=table["family"].map(FAMILY),
                         season=table["season"].map(lambda s: "all" if pd.isna(s) else str(int(s))))
    st.dataframe(shown[["market", "season", "markets", "games", "brier_kalshi", "brier_model", "brier_checkpoint",
                        "model_minus_kalshi", "yes_rate"]], hide_index=True, use_container_width=True,
                 column_config={c: st.column_config.NumberColumn(format="%.4f") for c in
                                ("brier_kalshi", "brier_model", "brier_checkpoint", "model_minus_kalshi")}
                 | percent(["yes_rate"]))
    family = st.radio("Market", list(FAMILY), format_func=FAMILY.get, horizontal=True)
    left, right = st.columns(2)
    calibration = run_named("calibration")
    part = calibration[calibration["family"] == family]
    diagonal = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(color=NEUTRAL, strokeWidth=1).encode(
        x="x:Q", y="y:Q")
    left.markdown("**When a forecaster says 30%, does it happen 30% of the time?**")
    left.altair_chart(diagonal + line_chart(part, "avg_predicted", "observed_rate", "forecaster", ["Kalshi", "Model"],
                                            "predicted probability", "share that happened", y_domain=[0, 1]),
                      use_container_width=True)
    path = run_named("price_path")
    path = path.assign(market=path["family"].map(FAMILY))
    right.markdown("**Kalshi gets a little sharper as kickoff approaches**")
    right.altair_chart(
        alt.Chart(path[path["family"] == family]).mark_line(strokeWidth=2, color=BLUE, point=alt.OverlayMarkDef(
            size=60, filled=True, color=BLUE)).encode(
            x=alt.X("hours_before:Q", title="hours before kickoff", scale=alt.Scale(reverse=True)),
            y=alt.Y("brier_kalshi:Q", title="Kalshi Brier score, same markets at every horizon",
                    scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("hours_before:Q", title="hours before"),
                     alt.Tooltip("brier_kalshi:Q", title="Brier", format=".4f"),
                     alt.Tooltip("avg_spread:Q", title="average spread", format=".3f"),
                     alt.Tooltip("markets:Q", title="markets", format=",")]).properties(height=320),
        use_container_width=True)
    with st.expander("The numbers behind the charts"):
        st.dataframe(part, hide_index=True, use_container_width=True)
        st.dataframe(path[path["family"] == family], hide_index=True, use_container_width=True)


@st.cache_data(ttl=300, show_spinner=False)
def whale_results(hours: int, minimum_dollars: float, price_below: float | None, phase: str | None) -> dict | None:
    """The whale watcher's results for one window of NFL trades, or None when the live trades are not in this warehouse."""
    wh = open_warehouse()
    if wh is None:
        return None
    try:
        newest = None if whales.missing_sources(wh) else whales.newest_trade(wh)
        if newest is None:
            return None
        window = whales.Window(newest, hours, minimum_dollars, "KXNFL", price_below)
        whole_tape = whales.Window(newest, WHALE_RECORD_HOURS, minimum_dollars, "KXNFL", price_below)
        return {"until": newest, "summary": whales.summary(wh, window),
                "picks": whales.picks_by_game(wh, window, phase), "largest": whales.largest(wh, window, phase=phase),
                "record": whales.record(wh, whole_tape, phase),
                "record_by_game": whales.record_by_game(wh, whole_tape, phase)}
    finally:
        wh.close()


def hours_label(hours: int) -> str:
    return f"last {hours} hours" if hours < 72 else f"last {hours // 24} days"


def amount(value) -> float:
    """A total from the warehouse as a number. A sum over no rows comes back empty and counts as zero."""
    return 0.0 if pd.isna(value) else float(value)


def market_kind(series: str) -> str:
    """A Kalshi NFL series as a reader would name it: KXNFL1HSPREAD is 'First half spread'."""
    code = series.removeprefix("KXNFL")
    for period, name in MARKET_PERIODS.items():
        if code.startswith(period):
            kind = MARKET_KINDS.get(code[len(period):], code[len(period):].lower())
            return f"{name} {kind.lower()}"
    return MARKET_KINDS.get(code, code.lower())


def whale_orders_table(largest: pd.DataFrame, height: int | None = None) -> None:
    """Single whale orders, one row each, in the order the query returned them."""
    orders = pd.DataFrame({
        "order": largest["taker_side"].str.capitalize() + " on " + largest["title"].fillna(largest["ticker"]),
        "market": largest["series"].map(market_kind),
        "game": largest["game"],
        "paid": largest["dollars"],
        "price": largest["average_price"],
        "ended": largest["outcome"].astype("string").str.capitalize(),
        "profit": largest["profit"],
        "time": central(largest["traded_utc"]),
        "when": largest["phase"].str.capitalize(),
        "trades": largest["prints"],
        "following": largest["following_dollars"],
        "ticker": largest["ticker"],
    })
    st.dataframe(orders, hide_index=True, use_container_width=True, height=height or "auto", column_config={
        "order": st.column_config.TextColumn("Order", width="large"),
        "market": "Market",
        "game": "Game",
        "paid": st.column_config.NumberColumn("Paid", format="dollar", help="Contracts times the price paid."),
        "price": st.column_config.NumberColumn("Price paid", format="$%.2f",
                                               help="The average price of the side taken. A contract pays $1 if "
                                                    "that side is right."),
        "ended": st.column_config.TextColumn("Ended", help="Won or lost once Kalshi has settled the market. Empty "
                                                           "until then."),
        "profit": st.column_config.NumberColumn("Profit", format="dollar", help=WHALE_PROFIT_HELP),
        "time": st.column_config.DatetimeColumn("Time (Central)", format="ddd h:mm:ss a"),
        "when": "When",
        "trades": st.column_config.NumberColumn("Trades", help="How many trades the order printed as."),
        "following": st.column_config.NumberColumn(
            f"Same side, next {whales.CONTEXT_SECONDS} s", format="dollar",
            help=f"What the same side went on to take on this market in the {whales.CONTEXT_SECONDS} seconds "
                 "after the order. A large figure means the buying kept going."),
        "ticker": "Kalshi ticker"})


def whale_game_card(place, game: str, picks: pd.DataFrame, placed: str) -> None:
    """One game: its kickoff, its whale money, and its largest picks."""
    first = picks.iloc[0]
    orders, listed = int(amount(first["game_orders"])), int(amount(first["game_picks"]))
    more = "" if listed <= len(picks) else f" · the {len(picks)} largest of {listed} picks"
    place.markdown(f"**{game}** · kickoff {clock(first['kickoff_utc'])}")
    place.caption(f"${amount(first['game_dollars']):,.0f} in {orders:,} whale order{'s' if orders != 1 else ''} "
                  f"{placed}{more}")
    table = pd.DataFrame({
        "pick": picks["pick_side"].str.capitalize() + " on " + picks["title"].fillna(picks["ticker"]),
        "market": picks["series"].map(market_kind),
        "dollars": picks["dollars"],
        "orders": picks["orders"],
        "price": picks["average_price"],
        "ended": picks["outcome"].astype("string").str.capitalize(),
    })
    place.dataframe(table, hide_index=True, use_container_width=True, column_config={
        "pick": st.column_config.TextColumn("Pick", width="large"),
        "market": "Market",
        "dollars": st.column_config.NumberColumn("Whale dollars", format="dollar",
                                                 help="Every whale order on this pick, added up."),
        "orders": st.column_config.NumberColumn("Orders"),
        "price": st.column_config.NumberColumn("Avg price", format="$%.2f",
                                               help="What a $1 contract cost on average. 73¢ means the buyers "
                                                    "paid as if the pick were 73% likely."),
        "ended": st.column_config.TextColumn("Ended", help="Won or lost once Kalshi has settled the market.")})


def whale_record(record: pd.DataFrame, by_game: pd.DataFrame, placed: str, sized: str) -> None:
    """Under the game cards: how every whale order on the tape ended, by kind of market and by game."""
    st.markdown(f"**How the whales' orders ended** (orders placed {placed}, since the tape began)")
    if record.empty or not amount(record["all_orders"].iloc[0]):
        st.info("No whale order is on a market with a result loaded yet. The capture records how a market settled "
                "within about an hour of its game ending.")
        return
    totals = record.iloc[0]
    tiles = st.columns(4)
    tiles[0].metric("Settled whale orders", f"{int(amount(totals['all_orders'])):,}",
                    help=f"{int(amount(totals['all_won'])):,} won and {int(amount(totals['all_lost'])):,} lost "
                         f"({amount(totals['all_win_rate']):.0%} of orders, whatever their size). "
                         f"{int(amount(totals['all_not_settled'])):,} more have no yes or no result yet.")
    tiles[1].metric("Contracts that paid out", f"{amount(totals['all_paid_out_rate']):.1%}",
                    help="Of every contract these orders bought, the share that paid its $1. A large order counts "
                         "for more than a small one, as it does in the profit.")
    tiles[2].metric("Average price paid", f"{amount(totals['all_break_even']):.1%}",
                    help="Per contract, so it is the share that has to pay out to break even. The orders made "
                         "money only if the tile to the left is higher.")
    profit = amount(totals["all_profit"])
    tiles[3].metric("Profit", f"{'-' if profit < 0 else '+'}${abs(profit):,.0f}",
                    help=f"On ${amount(totals['all_dollars_paid']):,.0f} paid, a return of "
                         f"{amount(totals['all_return_on_dollars']):+.1%}. " + WHALE_PROFIT_HELP)
    table = pd.DataFrame({
        "market": record["series"].map(market_kind),
        "orders": record["orders"],
        "won": record["won"],
        "lost": record["lost"],
        "paid_out_rate": record["paid_out_rate"],
        "break_even": record["break_even"],
        "dollars_paid": record["dollars_paid"],
        "profit": record["profit"],
        "return_on_dollars": record["return_on_dollars"],
        "not_settled": record["not_settled"],
    })
    columns = {
        **percent(["paid_out_rate", "break_even", "return_on_dollars"]),
        "market": "Market",
        "day": st.column_config.DatetimeColumn("Game day", format="ddd MMM D"),
        "game": "Game",
        "orders": st.column_config.NumberColumn("Settled orders"),
        "won": "Won",
        "lost": "Lost",
        "paid_out_rate": st.column_config.NumberColumn(
            "Contracts that paid out", format="percent",
            help="The share of the contracts bought that paid $1. It is counted per contract, like the price."),
        "break_even": st.column_config.NumberColumn(
            "Average price paid", format="percent",
            help="Per contract: the share that has to pay out to break even."),
        "dollars_paid": st.column_config.NumberColumn("Dollars paid", format="dollar"),
        "profit": st.column_config.NumberColumn("Profit", format="dollar", help=WHALE_PROFIT_HELP),
        "return_on_dollars": st.column_config.NumberColumn("Return", format="percent"),
        "not_settled": st.column_config.NumberColumn(
            "No yes or no result", help="Orders on a game still to be played, on a result not loaded yet, or on "
                                        "a market Kalshi settled as neither yes nor no.")}
    st.dataframe(table, hide_index=True, use_container_width=True, column_config=columns)
    st.caption(f"Every order of {sized} from {clock(totals['first_order_utc'])} to "
               f"{clock(totals['last_order_utc'])} Central, whatever the window above. An outcome is what the order "
               "returns if it is held until the market settles. The tape does not say whether an order opened a "
               "position or closed one, so this is not any one trader's profit. Won and lost count orders; the "
               "two percentages count contracts, so a few very large orders can turn a winning count into a loss.")
    played = by_game[by_game["orders"] > 0]
    st.markdown(f"**The same orders, game by game** ({len(played)} games with a settled order)")
    st.dataframe(by_game.assign(day=central(by_game["kickoff_utc"]))[
                     ["day", "game", "orders", "won", "lost", "paid_out_rate", "break_even", "dollars_paid", "profit",
                      "return_on_dollars", "not_settled"]],
                 hide_index=True, use_container_width=True, height=320, column_config=columns)
    st.caption("Orders on one game win or lose together: the winner, the spread and the total all turn on the same "
               f"score. So the sample here is {len(played)} games, not {int(amount(totals['all_orders'])):,} orders, "
               "and one game can decide the total. Too few to say large orders beat their prices or do not.")


def whale_tab() -> None:
    left, mid, right, far = st.columns([2, 3, 3, 3])
    hours = left.selectbox("Window", WHALE_HOURS, index=len(WHALE_HOURS) - 1, format_func=hours_label)
    minimum = mid.select_slider("A whale is an order of at least", WHALE_SIZES, value=10_000,
                                format_func="${:,.0f}".format)
    placed = right.radio("Orders placed", list(WHALE_PHASES), horizontal=True,
                         help="An order before kickoff is a view on the game. An order after kickoff also reacts to "
                              "what has happened on the field.")
    near_certain = f"{whales.NEAR_CERTAIN_PRICE * 100:.0f}¢"
    hide_certain = far.toggle(f"Hide orders priced {near_certain} or more", value=True,
                              help=f"Paying {near_certain} or more for a contract that pays $1 buys an outcome that is "
                                   "nearly settled, such as the winner late in a game. These orders are large in "
                                   "dollars and say little that is new.")
    results = whale_results(hours, float(minimum), whales.NEAR_CERTAIN_PRICE if hide_certain else None,
                            WHALE_PHASES[placed])
    if results is None:
        st.info("The live Kalshi trade stream is not loaded in this warehouse, so there are no orders to show. "
                "The cloud warehouse loads it every 30 minutes.")
        return
    totals, picks, largest = results["summary"], results["picks"], results["largest"]
    sized = f"${minimum:,.0f} or more" + (f" priced under {near_certain}" if hide_certain else "")
    st.caption(f"Kalshi's NFL markets, {hours_label(hours)} up to the newest trade loaded "
               f"({clock(results['until'])} Central): {int(amount(totals['trades'])):,} trades and "
               f"${amount(totals['dollars']):,.0f} paid by the side that took each trade. Orders of {sized} "
               f"were {amount(totals['whale_share_of_dollars']):.0%} of those dollars. A whale here is an "
               "order, never a person: Kalshi's public tape names no trader.")
    when = {"Before kickoff": "before kickoff", "After kickoff": "after kickoff", "Any time": "at any time"}[placed]
    if picks.empty:
        st.info(f"No order of ${minimum:,.0f} or more was placed {when} on a game's markets in this window.")
    else:
        first, top = picks.iloc[0], picks.loc[picks["dollars"].idxmax()]
        tiles = st.columns(4)
        tiles[0].metric("Games with a whale order", f"{int(amount(first['all_games'])):,}")
        tiles[1].metric("Whale orders", f"{int(amount(first['all_orders'])):,}")
        tiles[2].metric("Dollars in whale orders", f"${amount(first['all_dollars']):,.0f}")
        tiles[3].metric("Biggest pick", f"${amount(top['dollars']):,.0f}",
                        help=f"{top['pick_side'].capitalize()} on {top['title'] or top['ticker']}, {top['game']}")
        st.markdown(f"**The {min(TOP_WHALE_ORDERS, len(largest))} largest whale orders** (placed {when})")
        st.caption("Each row is one order: every trade on that market and side in one second. The game cards "
                   "under it add up every whale order on the same pick.")
        whale_orders_table(largest.head(TOP_WHALE_ORDERS))
        st.markdown(f"**What the whales took, game by game** (orders placed {when}, newest kickoff first)")
        names = picks["game"].drop_duplicates().tolist()
        for row_start in range(0, len(names), 2):
            for place, game in zip(st.columns(2), names[row_start:row_start + 2]):
                whale_game_card(place, game, picks[picks["game"] == game], when)
    whale_record(results["record"], results["record_by_game"], when, sized)
    with st.expander(f"The {len(largest)} largest whale orders placed {when}"):
        whale_orders_table(largest, height=420)
        st.caption("With \"Any time\" chosen this list also holds orders on NFL markets that have no game, such as "
                   "a season award. An order placed before or after kickoff is always on a game.")
    with st.expander("How to read this"):
        st.markdown(
            "- **A pick** is a market and the side taken on it: Yes on \"Green Bay wins\", or No on a player's "
            "\"50+ receiving yards\". Whale dollars adds up every whale order on that pick.\n"
            "- **One order, several trades.** An order that takes several resting offers prints as several trades. "
            "Trades on the same market, on the same side, in the same second are counted as one order. Several "
            "traders taking the same side in the same second are counted as one order too, which is likelier "
            "during a game, when a score moves everyone at once.\n"
            "- **Dollars** are the number of contracts times the price of the side taken. A contract pays $1 if "
            "that side is right, so an order at 73¢ risks 73¢ to win 27¢.\n"
            "- **Game winners.** Each game has a market for each team, so No on one team is counted as a pick on "
            "the other. They are the same bet unless the game ends in a tie.\n"
            f"- **Near-certain orders.** An order priced {near_certain} or more is left out unless the switch above "
            "is off.\n"
            "- **How an order ended.** Once Kalshi settles a market, an order on the side that was right won and "
            "is paid $1 a contract. The record under the game cards adds these up and reads the share of "
            "contracts that paid out against the price paid. A pick shows how it ended only when every order on "
            "it has settled.\n"
            "- **A market listed since the last refresh** has no game here until the next one, so an order on it "
            "appears only with \"Any time\" chosen.\n"
            "- **Big money is not smart money.** This page shows where large orders went and how those orders "
            "ended. It covers few games, the orders on one game win or lose together, and Kalshi's fee is not "
            "taken off, so it does not show that large orders beat their prices.")


def pipeline_tab() -> None:
    recon, build = report("reconciliation.json"), report("warehouse_build.json")
    target = setting("WAREHOUSE_TARGET", "duckdb")
    tiles = st.columns(4)
    tiles[0].metric("Warehouse", "Snowflake" if target == "snowflake" else "DuckDB (local)")
    if recon:
        tiles[1].metric("Reconciliation checks passed", f"{recon['passed']} of {recon['passed'] + recon['failed']}")
        tiles[2].metric("Failed", recon["failed"])
        tiles[3].metric("Skipped", recon["skipped"])
    st.markdown("**Kickoff forecast**")
    st.caption("One row per game the forecast file covers. Wind is the max sustained speed, gust the max gust, "
               "and precipitation the total over the kickoff hour and the next two. A dome is not zeroed here. "
               "[Weather data by Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0).")
    forecast = run_named("kickoff_weather")
    if forecast is None or forecast.empty:
        st.info("No kickoff forecast has been loaded yet.")
    else:
        st.dataframe(forecast, hide_index=True, use_container_width=True, height=320, column_config={
            "wind_mph": st.column_config.NumberColumn("Wind (mph)", format="%.1f"),
            "gust_mph": st.column_config.NumberColumn("Gust (mph)", format="%.1f"),
            "precip_mm": st.column_config.NumberColumn("Precip (mm)", format="%.1f"),
            "hours_returned": st.column_config.NumberColumn("Hours", format="%.0f")})
    st.markdown("**What is in the warehouse**")
    st.dataframe(run_named("data_profile"), hide_index=True, use_container_width=True,
                 column_config={"row_count": st.column_config.NumberColumn("Rows", format="localized")})
    if recon:
        st.markdown("**Do the numbers tie out from source to warehouse?**")
        checks = pd.DataFrame(recon["checks"])
        checks["result"] = checks.apply(lambda r: "skipped" if r.get("skipped") else ("ok" if r["passed"] else "FAILED"),
                                        axis=1)
        st.dataframe(checks[["kind", "check", "expected", "actual", "result"]].astype(str), hide_index=True,
                     use_container_width=True, height=320)
    if build:
        with st.expander("Build steps: rows and seconds per SQL file"):
            st.dataframe(pd.DataFrame(build["steps"]), hide_index=True, use_container_width=True)
    st.markdown("**What the data looks like** (full profile in `reports/eda.md`)")
    figures = [("eda_yards_distribution.png", "Yards per game are skewed, with a spike at zero."),
               ("eda_spread_by_hours.png", "Player markets get cheaper to trade as kickoff approaches."),
               ("eda_volume_concentration.png", "A few markets carry most of the trading."),
               ("eda_play_rate_by_designation.png", "What an injury designation means for playing."),
               ("eda_missing_values.png", "Where values are missing.")]
    for column, (name, caption) in zip(st.columns(2) + st.columns(2) + st.columns(2), figures):
        if (REPORTS / "figures" / name).exists():
            column.image(str(REPORTS / "figures" / name), caption=caption)


def ask_tab() -> None:
    name = st.selectbox("A question the warehouse already knows how to answer", queries.names(),
                        format_func=lambda n: n.replace("_", " ").capitalize())
    st.write(queries.question(name))
    # a question runs only when asked for: some read gigabytes across clouds, and a tab renders on every page load
    if st.button("Run this question", key="ask_run"):
        st.session_state["asked_question"] = name
    if st.session_state.get("asked_question") != name:
        st.caption("Press the button to run it against the warehouse.")
    else:
        result = run_named(name)
        if result is None:
            st.info("This question needs a source that has not been collected yet.")
        else:
            st.dataframe(result, hide_index=True, use_container_width=True)
    with st.expander("The SQL"):
        st.code(queries.sql(name), language="sql")
    st.caption("Claude can ask these and write its own SQL through the MCP server: `python -m mcp_server.server`.")


def second_model_table(name: str) -> pd.DataFrame | None:
    """One of the raw.model_v2_* tables model_v2.refresh loads, or None until a refresh has loaded it."""
    try:
        return run_sql(f"SELECT * FROM raw.model_v2_{name}")
    except Exception:
        return None


def load_slate() -> tuple[pd.DataFrame | None, pd.DataFrame | None]:
    """Pregame projections for games with no final, or nothing until `python -m model_v2.refresh` has run."""
    games, players = second_model_table("slate_games"), second_model_table("slate_players")
    if games is None or players is None:
        return None, None
    return games, players


def second_model_report(name: str) -> dict | None:
    """The layer-1 or layer-2 report as model_v2.refresh last loaded it."""
    reports = second_model_table("reports")
    if reports is None or reports.empty or name not in set(reports["name"]):
        return None
    return json.loads(reports.loc[reports["name"] == name, "body"].iloc[0])


def _naive_utc(moment) -> pd.Timestamp:
    ts = pd.Timestamp(moment)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def second_model_sentence(row: pd.Series) -> str:
    """The same game line the original model prints, from the second model's margin, total and win probability."""
    home_wins = float(row["proj_home_prob"])
    favourite, chance = ((row["home_team"], home_wins) if home_wins >= 0.5
                         else (row["away_team"], 1 - home_wins))
    sentence = (f"the second model's line: {favourite} {chance:.0%} to win, "
                f"by {abs(float(row['proj_margin'])):.1f} points, {float(row['proj_total']):.1f} points in total")
    posted = []
    if pd.notna(row["spread_line"]):
        posted.append(f"{row['home_team']} {float(row['spread_line']):+.1f}")
    if pd.notna(row["total_line"]):
        posted.append(f"total {float(row['total_line']):.1f}")
    if posted:
        sentence += ". Schedule line: " + ", ".join(posted)
    return sentence


@st.cache_data(ttl=300, show_spinner=False)
def posted_line(game_id: str) -> tuple[float | None, float | None] | None:
    """The spread and total on the warehouse's game row, or None when that row is not there.

    spread_line is the home team's number, the same sign as the schedule file.
    """
    if not game_id.replace("_", "").isalnum():
        return None
    wh = open_warehouse()
    if wh is None:
        return None
    try:
        frame = wh.query(
            "SELECT spread_line, total_line FROM mart.dim_game "
            f"WHERE game_id = '{game_id}'")
    except (Exception, SystemExit):
        return None
    finally:
        wh.close()
    if frame is None or frame.empty:
        return None
    spread, total = frame.iloc[0]["spread_line"], frame.iloc[0]["total_line"]
    return (None if pd.isna(spread) else float(spread), None if pd.isna(total) else float(total))


@st.cache_data(ttl=300, show_spinner=False)
def latest_book_lines(game_id: str) -> pd.DataFrame | None:
    """The latest pre-kickoff price each book has for this game, or None when the warehouse is not open."""
    if not game_id.replace("_", "").isalnum():
        return None
    wh = open_warehouse()
    if wh is None:
        return None
    sql = f"""
        SELECT q.game_id, q.gsis_id, p.full_name AS player, p.position,
               q.family, q.line, q.is_alt, q.book,
               q.over_price, q.under_price, q.over_breakeven, q.under_breakeven, q.fetched_at
        FROM mart.fact_prop_quote q
        LEFT JOIN mart.dim_player p ON p.gsis_id = q.gsis_id AND p.is_current
        WHERE q.is_latest AND q.minutes_to_kickoff >= 0
          AND q.over_price IS NOT NULL AND q.under_price IS NOT NULL
          AND q.game_id = '{game_id}'
    """
    try:
        return wh.query(sql)
    except (Exception, SystemExit):
        return None
    finally:
        wh.close()


def games_section() -> None:
    """One game at a time: the second model's line, its player projections, and the current book prices."""
    st.markdown("**Games**")
    games, players = load_slate()
    if games is None or games.empty:
        st.info("No upcoming games have been scored yet. The refresh job loads them; locally, run "
                "`python -m model_v2.refresh` after `python -m warehouse.build`. "
                "The book prices below come from the warehouse and refresh with this page, so a new line does not "
                "need another fit.")
        return
    games = games.sort_values("kickoff_utc").reset_index(drop=True)
    kick = pd.to_datetime(games["kickoff_utc"], utc=True)
    closest = int((kick - pd.Timestamp.now(tz="UTC")).abs().to_numpy().argmin())
    game = st.selectbox("Game", games["game"].tolist(), index=closest, key="second_model_game")
    row = games[games["game"] == game].iloc[0].copy()
    posted = posted_line(str(row["game_id"]))
    if posted is not None:
        if posted[0] is not None:
            row["spread_line"] = posted[0]
        if posted[1] is not None:
            row["total_line"] = posted[1]
    st.caption(f"{game} · kickoff {clock(_naive_utc(row['kickoff_utc']))} Central · {second_model_sentence(row)}. "
               f"Starters on the schedule: {row['away_qb_name']} and {row['home_qb_name']}. "
               "A yard total is what the model expects if he plays.")
    of_game = players[players["game_id"] == row["game_id"]]
    show = of_game[(of_game["p_plays"] >= 0.5) & (
        (of_game["rec_if_plays"].fillna(0) >= 15) | (of_game["rush_if_plays"].fillna(0) >= 15)
        | (of_game["is_qb1"] == 1))]
    show = show.sort_values(["team", "p_plays"], ascending=[True, False])
    if show.empty:
        st.caption("The weekly roster for this game is not in the file yet, so there is no player list. "
                   "The game line above still stands.")
    else:
        table = pd.DataFrame({
            "Player": show["full_name"], "Pos": show["position"], "Team": show["team"],
            "Chance he plays": show["p_plays"], "Receiving if he plays": show["rec_if_plays"],
            "Rushing if he plays": show["rush_if_plays"], "Report": show["report_status"],
        })
        st.dataframe(table, hide_index=True, use_container_width=True, column_config={
            "Chance he plays": st.column_config.NumberColumn(format="percent"),
            "Receiving if he plays": st.column_config.NumberColumn(format="%.0f"),
            "Rushing if he plays": st.column_config.NumberColumn(format="%.0f")})
    st.markdown("**Book lines for this game**")
    lines = latest_book_lines(str(row["game_id"]))
    if lines is None:
        st.caption("No warehouse is open on this machine, so the book prices are not on this page yet. "
                   "When mart.fact_prop_quote is loaded, this table is each book's latest pre-kickoff price, "
                   "rescored by the second model, and it refreshes every few minutes.")
        return
    if lines.empty:
        st.caption("The warehouse has no pre-kickoff price for this game yet.")
        return
    from model_v2.slate import score_book_lines
    scored = with_bet(score_book_lines(lines, of_game))
    if scored.empty:
        st.caption("The books have prices, and none of them match a player on this slate.")
        return
    priced = pd.to_datetime(scored["fetched_at"]).max()
    st.caption(f"Prices as of {priced}. The edge is the second model's probability of the side it takes, minus "
               "that price's break-even. A negative edge means the price is better than the model's probability, "
               "so there is no bet.")
    columns = ["player", "position", "market", "bet", "book", "price", "breakeven", "model_p_side", "edge",
               "model_yards", "p_plays"]
    st.dataframe(scored.sort_values("edge", ascending=False)[columns], hide_index=True, use_container_width=True,
                 height=460, column_config={
                     **percent(["breakeven", "model_p_side", "edge", "p_plays"]),
                     "price": st.column_config.NumberColumn("Price", format="%+d"),
                     "model_p_side": st.column_config.NumberColumn("Second model", format="percent"),
                     "breakeven": st.column_config.NumberColumn("Break-even", format="percent"),
                     "model_yards": st.column_config.NumberColumn("Yards if he plays", format="%.0f"),
                     "p_plays": st.column_config.NumberColumn("Chance he plays", format="percent")})


def second_model_tab() -> None:
    """The model in model_v2/, read from the raw.model_v2_* tables its refresh loads. It does not refit anything."""
    st.caption("This tab is the second model. The Model vs. market tab is the original one. "
               "Nothing here is refit when the page loads: the refresh job fits it on the warehouse, "
               "Kalshi's live stream included, and loads the results back. Book prices refresh from the warehouse.")
    games_section()
    first, second = second_model_report("layer1"), second_model_report("layer2")
    if first is None and second is None:
        st.info("No second-model report in the warehouse yet. The refresh job loads one; locally, run "
                "`python -m model_v2.refresh`.")
        return
    if first is not None:
        st.markdown("**Layer 1, on the finished 2026 games in the warehouse**")
        game, avail = first["game"], first["availability"]
        tiles = st.columns(4)
        tiles[0].metric("Margin, average error", f"{game['margin_mae']} pts")
        tiles[1].metric("Total, average error", f"{game['total_mae']} pts")
        tiles[2].metric("Winner called", f"{game['winner_hits']} of {game['winner_n']}")
        tiles[3].metric("Play rate", f"{avail['mean_p_plays']:.0%} / {avail['actual_play_rate']:.0%}",
                        help="Mean predicted chance he plays, then the share who played.")
        yards = pd.DataFrame(first["yardage"])
        st.dataframe(yards, hide_index=True, use_container_width=True, column_config={
            "family": "Market", "n": "Players", "mean_actual": "Mean actual yards",
            "mean_predicted": "Mean predicted", "mae": "Average error", "median_ae": "Median error"})
    if second is None:
        st.info("Layer 2 is not in the warehouse yet: `python -m model_v2.refresh`.")
        return
    quotes = second.get("quotes", {})
    if quotes.get("with_candle"):
        st.caption(f"{quotes['with_candle']:,} Kalshi markets had a quote before kickoff; "
                   f"{quotes.get('from_stream', 0):,} of those prices came from the live stream's 15-second "
                   "quotes, the rest from hourly candles.")
    st.markdown("**Layer 2. The fee rule is unchanged. The extra cutoffs are slices of that same list.**")
    st.caption(second["weight_sentence"])
    block = second.get("vs_kalshi", second)
    st.markdown("**Layer 1 against Kalshi**")
    early, later = block.get("early", {}), block.get("later", {})
    if early or later:
        tiles = st.columns(2)
        tiles[0].metric("Weeks 1–2, cents per dollar",
                        "none" if not early.get("bets") else f"{early['roi'] * 100:+.1f}")
        tiles[1].metric("Weeks 3 onward, cents per dollar",
                        "none" if not later.get("bets") else f"{later['roi'] * 100:+.1f}")
    if block.get("cutoffs"):
        st.dataframe(pd.DataFrame(block["cutoffs"])[["cutoff", "bets", "games", "win_rate", "roi"]],
                     hide_index=True, use_container_width=True, column_config={
                         "cutoff": "Edge after the fee",
                         "win_rate": st.column_config.NumberColumn("Settled our way", format="percent"),
                         "roi": st.column_config.NumberColumn("Return on stake", format="percent")})
    families = pd.DataFrame(block["families"])
    families.loc[families["family"] == "all", ["mean_actual_yards", "mean_line", "mean_points"]] = None
    show = families.rename(columns={"family": "Market", "bets": "Bets", "games": "Games", "roi": "Cents per dollar",
                                    "win_rate": "Settled our way", "mean_price": "Average price",
                                    "mean_actual_yards": "Mean yards", "mean_line": "Mean line",
                                    "mean_points": "Mean points"})
    show["Cents per dollar"] = (pd.to_numeric(show["Cents per dollar"], errors="coerce") * 100).round(1)
    st.dataframe(show[["Market", "Bets", "Games", "Settled our way", "Cents per dollar", "Average price",
                       "Mean yards", "Mean line", "Mean points"]],
                 hide_index=True, use_container_width=True, column_config={
                     "Settled our way": st.column_config.NumberColumn(format="percent"),
                     "Cents per dollar": st.column_config.NumberColumn(format="%+.1f"),
                     "Average price": st.column_config.NumberColumn(format="%.3f"),
                     "Mean yards": st.column_config.NumberColumn(format="%.1f"),
                     "Mean line": st.column_config.NumberColumn(format="%.1f"),
                     "Mean points": st.column_config.NumberColumn(format="%+.2f")})
    if block.get("coverage"):
        st.markdown("**Hit rate as more of the ranked list is included**")
        cover = pd.DataFrame(block["coverage"])
        st.dataframe(cover[["coverage", "bets", "win_rate", "roi"]], hide_index=True, use_container_width=True,
                     column_config={
                         "coverage": st.column_config.NumberColumn("Coverage", format="percent"),
                         "win_rate": st.column_config.NumberColumn("Settled our way", format="percent"),
                         "roi": st.column_config.NumberColumn("Return on stake", format="percent")})
    if block.get("weekly"):
        st.markdown("**Week by week, profit per contract. Weeks 1 and 2 are missing most of their Kalshi candles.**")
        st.dataframe(pd.DataFrame(block["weekly"]), hide_index=True, use_container_width=True, height=528,
                     column_config={
            "win_rate": st.column_config.NumberColumn("Settled our way", format="percent"),
            "pnl": st.column_config.NumberColumn("This week", format="%+.2f"),
            "cumulative_pnl": st.column_config.NumberColumn("Cumulative", format="%+.2f")})
    if second.get("lists_match", True):
        st.caption("Layer 1 against the consensus matches the Kalshi list on this run: no sportsbook had 30 "
                   "settled pre-kickoff prices in the warehouse before a week, so the consensus is Kalshi's price.")
    with st.expander("What this run did not have"):
        for gap in second["gaps"]:
            st.markdown(f"- {gap}")


st.title("Market vs. Model")
st.caption("Does a model built from public NFL stats price player and game outcomes as well as the market does, "
           "and where do the two disagree?")
tabs = st.tabs(["Edge board", "+EV", "Scorecard", "Model vs. market", "Second model", "Whale watcher",
                "Data and pipeline", "Ask the warehouse"])
for tab, render in zip(tabs, (board_tab, ev_tab, scorecard_tab, model_tab, second_model_tab, whale_tab,
                              pipeline_tab, ask_tab)):
    with tab:
        render()
