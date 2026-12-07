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
from warehouse import REPORTS, queries, whales  # noqa: E402
from warehouse.engine import Warehouse, setting  # noqa: E402

BLUE, ORANGE, AQUA, NEUTRAL = "#2a78d6", "#eb6834", "#1baf7a", "#c3c2b7"
FAMILY = {"rec_yds": "Receiving yards", "rush_yds": "Rushing yards", "game_winner": "Game winner"}
CENTRAL = "America/Chicago"
WHALE_MARKETS = {"NFL": "KXNFL", "Every Kalshi market": ""}  # label -> ticker prefix
# Hours on offer for each prefix, and the one shown first. Every market together is capped: it is about a million trades an hour.
WHALE_HOURS = {"KXNFL": ([6, 24, 72, 168], 24), "": ([1, 3, whales.ALL_MARKETS_MAX_HOURS], whales.ALL_MARKETS_MAX_HOURS)}
WHALE_SIZES = [1_000, 2_500, 5_000, 10_000, 25_000, 50_000, 100_000]
BOARD_SQL = """
    SELECT k.board_id, p.full_name AS player, p.position, g.away_team || ' at ' || g.home_team AS game,
           k.family, k.is_alt, k.line, k.side, k.book, k.price, k.breakeven, k.model_p_side, k.edge, k.model_yards,
           k.flags, k.is_unflagged, k.is_tracked, k.result, k.actual_yards, k.profit_units, k.closing_price, k.clv,
           k.line_move_toward_pick, k.priced_utc, g.kickoff_utc, k.gsis_id,
           w.wind_mph, w.gust_mph, w.precip_mm
    FROM mart.fact_pick k
    JOIN mart.dim_player p ON p.player_key = k.player_key
    JOIN mart.dim_game g ON g.game_key = k.game_key
    LEFT JOIN mart.fact_kickoff_weather w ON w.game_key = g.game_key
    WHERE k.board_id = (SELECT MAX(board_id) FROM mart.fact_pick) AND k.edge > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY k.gsis_id, k.family, k.side ORDER BY k.edge DESC) = 1
    ORDER BY k.edge DESC"""

st.set_page_config(page_title="Market vs. Model", layout="wide")


@st.cache_data(ttl=300, show_spinner=False)
def run_sql(sql: str) -> pd.DataFrame:
    wh = Warehouse(read_only=True)
    try:
        return wh.query(sql)
    finally:
        wh.close()


@st.cache_data(ttl=300, show_spinner=False)
def run_named(name: str) -> pd.DataFrame | None:
    """A named analysis query, or None when its source has not been collected yet."""
    wh = Warehouse(read_only=True)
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


def board_tab() -> None:
    if run_named("pick_scorecard") is None:
        st.info("No edge board has been loaded yet. Run `python -m ingest.odds_api props`, `python -m pipeline.odds`, "
                "`python -m pipeline.board` and then `python -m warehouse.build`.")
        return
    board = run_sql(BOARD_SQL)
    priced, kickoff = board["priced_utc"].max(), board["kickoff_utc"].min()
    st.caption(f"Board {board['board_id'].iloc[0]} · prices as of {priced:%b %d, %H:%M} UTC · first kickoff "
               f"{kickoff:%b %d, %H:%M} UTC · paper tracking only: no rule here has beaten its price in a backtest.")
    left, mid, right = st.columns([2, 1, 2])
    only_clean = left.toggle("Only unders on established, healthy players", value=True,
                             help="The model's least-bad spot in backtests. Everything else carries a caution.")
    min_edge = mid.slider("Minimum edge", 0.0, 0.25, 0.0, 0.01, format="%.2f")
    books = right.multiselect("Books", sorted(board["book"].unique()), placeholder="All books")
    shown = board[(board["edge"] >= min_edge) & (board["is_unflagged"] | (not only_clean))]
    if books:
        shown = shown[shown["book"].isin(books)]
    shown = shown.assign(market=shown["family"].map(FAMILY),
                         bet=shown["side"] + " " + shown["line"].map("{:g}".format) + shown["is_alt"].map(
                             {True: " (alt)", False: ""}))
    tiles = st.columns(4)
    tiles[0].metric("Disagreements shown", f"{len(shown):,}")
    tiles[1].metric("Largest edge", f"{shown['edge'].max():+.1%}" if len(shown) else "none")
    tiles[2].metric("Graded so far", f"{int(shown['result'].isin(['won', 'lost']).sum()):,}")
    tiles[3].metric("Tracked", f"{int(shown['is_tracked'].sum()):,}")
    columns = ["player", "position", "game", "wind_mph", "gust_mph", "precip_mm", "market", "bet", "price", "book",
               "breakeven", "model_p_side", "edge", "model_yards", "flags", "result", "actual_yards", "clv",
               "line_move_toward_pick"]
    st.dataframe(shown[columns], hide_index=True, use_container_width=True, column_config={
        **percent(["breakeven", "model_p_side", "edge", "clv"]),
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


def scorecard_tab() -> None:
    card = run_named("pick_scorecard")
    if card is None:
        st.info("No picks to score yet.")
        return
    graded = int((card["won"] + card["lost"]).sum())
    tiles = st.columns(4)
    tiles[0].metric("Picks", f"{int(card['picks'].sum()):,}")
    tiles[1].metric("Graded", f"{graded:,}")
    tiles[2].metric("Units won or lost", f"{card['profit_units'].sum():+.2f}" if graded else "none yet")
    tiles[3].metric("Lines that moved toward the pick", f"{int(card['lines_moved_toward'].sum())} of "
                    f"{int((card['lines_moved_toward'] + card['lines_moved_against']).sum())} that moved")
    st.dataframe(card, hide_index=True, use_container_width=True,
                 column_config=percent(["hit_rate", "breakeven_needed", "roi", "avg_clv"]))
    st.caption("A hit rate only means something beside the break-even of the prices taken. Closing line value "
               "compares the price on the board with the same book's last price before kickoff.")


def model_tab() -> None:
    table = run_named("model_vs_market")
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
def whale_results(ticker_prefix: str, hours: int, minimum_dollars: float, price_below: float | None) -> dict | None:
    """The whale watcher's three results for one window, or None when the live trades are not in this warehouse."""
    wh = Warehouse(read_only=True)
    try:
        newest = None if whales.missing_sources(wh) else whales.newest_trade(wh)
        if newest is None:
            return None
        window = whales.Window(newest, hours, minimum_dollars, ticker_prefix, price_below)
        return {"until": newest, "summary": whales.summary(wh, window), "largest": whales.largest(wh, window),
                "by_hour": whales.by_hour(wh, window)}
    finally:
        wh.close()


def central(times: pd.Series) -> pd.Series:
    """The warehouse's UTC timestamps as Central time."""
    return pd.to_datetime(times).dt.tz_localize("UTC").dt.tz_convert(CENTRAL)


def hours_label(hours: int) -> str:
    if hours == 1:
        return "last hour"
    return f"last {hours} hours" if hours < 72 else f"last {hours // 24} days"


def amount(value) -> float:
    """A total from the warehouse as a number. A sum over no rows comes back empty and counts as zero."""
    return 0.0 if pd.isna(value) else float(value)


def whale_hours_chart(by_hour: pd.DataFrame) -> alt.Chart:
    """Dollars in whale orders in each hour of the window, on a Central-time axis."""
    local = central(by_hour["hour_utc"])
    hours = pd.DataFrame({
        # Vega draws a time axis in the viewer's own time zone or in UTC. So the Central clock time is handed over
        # labelled as UTC and drawn on a UTC axis: every viewer sees Central hours.
        "hour": local.dt.tz_localize(None).dt.tz_localize("UTC"),
        "hour_text": [f"{t:%a %b} {t.day}, {t.hour % 12 or 12} {'AM' if t.hour < 12 else 'PM'}" for t in local],
        "whale_dollars": by_hour["whale_dollars"].map(amount),
        "whales": by_hour["whale_bursts"].map(amount),
        "dollars": by_hour["dollars"].map(amount),
        "share": by_hour["whale_share_of_dollars"].map(amount),
    })
    thickness = 20 if len(hours) <= 30 else 8 if len(hours) <= 80 else 4
    return (alt.Chart(hours)
            .mark_bar(color=BLUE, size=thickness, cornerRadiusTopLeft=min(4, thickness // 2),
                      cornerRadiusTopRight=min(4, thickness // 2))
            .encode(x=alt.X("hour:T", title="hour (Central time)", scale=alt.Scale(type="utc"),
                            axis=alt.Axis(format="%a %-I %p", grid=False, labelOverlap=True)),
                    y=alt.Y("whale_dollars:Q", title="dollars in whale orders", axis=alt.Axis(format="$~s")),
                    tooltip=[alt.Tooltip("hour_text:N", title="Hour (Central)"),
                             alt.Tooltip("whale_dollars:Q", title="In whale orders", format="$,.0f"),
                             alt.Tooltip("whales:Q", title="Whale orders", format=","),
                             alt.Tooltip("dollars:Q", title="All trading", format="$,.0f"),
                             alt.Tooltip("share:Q", title="Whale share", format=".0%")])
            .properties(height=320))


def whale_tab() -> None:
    left, mid, right, far = st.columns([2, 2, 3, 3])
    market = left.radio("Markets", list(WHALE_MARKETS), horizontal=True)
    prefix = WHALE_MARKETS[market]
    choices, shown_first = WHALE_HOURS[prefix]
    hours = mid.selectbox("Window", choices, index=choices.index(shown_first), format_func=hours_label,
                          key=f"whale_hours_{prefix}")
    minimum = right.select_slider("A whale is an order of at least", WHALE_SIZES, value=10_000,
                                  format_func="${:,.0f}".format)
    near_certain = f"{whales.NEAR_CERTAIN_PRICE * 100:.0f}¢"
    hide_certain = far.toggle(f"Hide orders priced {near_certain} or more", value=True,
                              help=f"Paying {near_certain} or more for a contract that pays $1 buys an outcome that is "
                                   "nearly settled, such as the winner late in a game. These orders are large in "
                                   "dollars and say little that is new.")
    results = whale_results(prefix, hours, float(minimum), whales.NEAR_CERTAIN_PRICE if hide_certain else None)
    if results is None:
        st.info("The live Kalshi trade stream is not loaded in this warehouse, so there are no orders to show. "
                "The cloud warehouse loads it every 30 minutes.")
        return
    totals, largest, by_hour = results["summary"], results["largest"], results["by_hour"]
    until = pd.Timestamp(results["until"]).tz_localize("UTC").tz_convert(CENTRAL)
    count = int(amount(totals["whale_bursts"]))
    st.caption(f"{market}, {hours_label(hours)} up to the newest trade loaded ({until:%a %b} {until.day}, "
               f"{until:%I:%M %p} Central) · {int(amount(totals['trades'])):,} trades, "
               f"${amount(totals['dollars']):,.0f} paid by the side that took each trade. "
               "A whale here is an order, never a person: Kalshi's public tape names no trader.")
    tiles = st.columns(4)
    tiles[0].metric("Whale orders", f"{count:,}")
    tiles[1].metric("Dollars in whale orders", f"${amount(totals['whale_dollars']):,.0f}")
    tiles[2].metric("Share of all dollars traded", f"{amount(totals['whale_share_of_dollars']):.0%}")
    tiles[3].metric("Largest", f"${amount(totals['largest_dollars']):,.0f}" if count else "none")
    if not count:
        st.info(f"No order of ${minimum:,.0f} or more in this window.")
        return
    st.markdown("**When the whales traded**")
    st.altair_chart(whale_hours_chart(by_hour), use_container_width=True)
    listed = "" if count <= len(largest) else f" (the {len(largest)} largest of {count:,})"
    st.markdown(f"**The orders{listed}**")
    name = largest["title"].fillna(largest["ticker"])
    table = pd.DataFrame({
        "time": central(largest["traded_utc"]),
        "order": largest["taker_side"].str.capitalize() + " on " + name,
        "game": largest["game"],
        "when": largest["phase"].str.capitalize(),
        "price": largest["average_price"],
        "paid": largest["dollars"],
        "trades": largest["prints"],
        "following": largest["following_dollars"],
        "ticker": largest["ticker"],
    })
    st.dataframe(table, hide_index=True, use_container_width=True, height=420, column_config={
        "time": st.column_config.DatetimeColumn("Time (Central)", format="ddd h:mm:ss a"),
        "order": st.column_config.TextColumn("Order", width="large"),
        "game": "Game",
        "when": "When",
        "price": st.column_config.NumberColumn("Price paid", format="$%.2f",
                                               help="The average price of the side taken. A contract pays $1 if "
                                                    "that side is right."),
        "paid": st.column_config.NumberColumn("Paid", format="dollar", help="Contracts times the price paid."),
        "trades": st.column_config.NumberColumn("Trades", help="How many trades the order printed as."),
        "following": st.column_config.NumberColumn(
            f"Same side, next {whales.CONTEXT_SECONDS} s", format="dollar",
            help=f"What the same side went on to take on this market in the {whales.CONTEXT_SECONDS} seconds after "
                 "the order. A large figure means the buying kept going."),
        "ticker": "Kalshi ticker"})
    with st.expander("How to read this"):
        st.markdown(
            "- **One order, several trades.** An order that takes several resting offers prints as several trades. "
            "Trades on the same market, on the same side, in the same second are counted as one order.\n"
            "- **Paid** is the number of contracts times the price of the side taken. A contract pays $1 if that "
            "side is right, so an order at 73¢ risks 73¢ to win 27¢.\n"
            f"- **Near-certain orders.** An order priced {near_certain} or more is hidden unless the switch above is "
            "off. All trading, and the share, still count every order.\n"
            "- **Two markets a game.** Each game has a market for each team, so Yes on one team and No on the other "
            "are the same bet.\n"
            "- **Game and timing** are shown for the per-game NFL markets. Other markets show their ticker only.")
    with st.expander("The numbers behind the chart"):
        st.dataframe(by_hour.assign(hour_central=central(by_hour["hour_utc"])), hide_index=True,
                     use_container_width=True)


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
    result = run_named(name)
    if result is None:
        st.info("This question needs a source that has not been collected yet.")
    else:
        st.dataframe(result, hide_index=True, use_container_width=True)
    with st.expander("The SQL"):
        st.code(queries.sql(name), language="sql")
    st.caption("Claude can ask these and write its own SQL through the MCP server: `python -m mcp_server.server`.")


st.title("Market vs. Model")
st.caption("Does a model built from public NFL stats price player and game outcomes as well as the market does, "
           "and where do the two disagree?")
tabs = st.tabs(["Edge board", "Scorecard", "Model vs. market", "Whale watcher", "Data and pipeline",
                "Ask the warehouse"])
for tab, render in zip(tabs, (board_tab, scorecard_tab, model_tab, whale_tab, pipeline_tab, ask_tab)):
    with tab:
        render()
