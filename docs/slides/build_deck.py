"""Build docs/slides/market_vs_model.pptx from docs/slides_outline.md's plan.

Every number on a slide comes from a report in the repo (named in the speaker notes). Run from the repo root:
  python docs/slides/build_deck.py
Edit the deck in PowerPoint or Google Slides afterwards if you like; rerunning this overwrites it.
"""
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Inches, Pt, Emu

REPO = Path(__file__).resolve().parents[2]
FIG = REPO / "reports" / "figures"
OUT = Path(__file__).with_name("market_vs_model.pptx")

# Palette: ink navy dominates; orange is the market, teal is the model.
INK = RGBColor(0x16, 0x20, 0x2C)
INK2 = RGBColor(0x24, 0x33, 0x44)
MARKET = RGBColor(0xE0, 0x7A, 0x2F)
MODEL = RGBColor(0x2A, 0x9D, 0x8F)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
CARD = RGBColor(0xF1, 0xF4, 0xF7)
LINE = RGBColor(0xD5, 0xDB, 0xE2)
MUTED = RGBColor(0x5B, 0x65, 0x73)
TEXT = RGBColor(0x1E, 0x25, 0x2E)
ICE = RGBColor(0xC9, 0xD6, 0xE3)
HEAD, BODY = "Cambria", "Calibri"

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
BLANK = prs.slide_layouts[6]
W = 13.333
TOTAL = 17


def text(slide, x, y, w, h, runs, size=16, color=TEXT, font=BODY, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, italic=False, space_after=0, margin=0.0, name=None):
    """A text box. `runs` is a string, or a list of paragraphs; each paragraph a string or a list of
    (text, {overrides}) runs."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, Inches(margin))
    paras = runs if isinstance(runs, list) else [runs]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(space_after)
        parts = para if isinstance(para, list) else [(para, {})]
        for chunk, o in parts:
            r = p.add_run()
            r.text = chunk
            f = r.font
            f.name = o.get("font", font)
            f.size = Pt(o.get("size", size))
            f.bold = o.get("bold", bold)
            f.italic = o.get("italic", italic)
            f.color.rgb = o.get("color", color)
    return tb


def box(slide, x, y, w, h, fill=CARD, line=None, rounded=True, name=None):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
                                 Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded:
        shp.adjustments[0] = 0.08
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(1)
    shp.shadow.inherit = False
    if name:
        shp.name = name
    return shp


def badge(slide, x, y, label, fill=MARKET, d=0.5, size=16):
    """The deck's motif: a filled circle with a number or letter."""
    c = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    c.fill.solid()
    c.fill.fore_color.rgb = fill
    c.line.fill.background()
    c.shadow.inherit = False
    tf = c.text_frame
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, 0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name, r.font.size, r.font.bold, r.font.color.rgb = BODY, Pt(size), True, WHITE
    return c


def background(slide, color):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def content_slide(title, kicker, num, notes):
    s = prs.slides.add_slide(BLANK)
    background(s, WHITE)
    text(s, 0.6, 0.35, 10.5, 0.35, kicker.upper(), size=12, color=MARKET, bold=True, name="Kicker")
    text(s, 0.6, 0.65, 12.1, 0.9, title, size=34, color=INK, font=HEAD, bold=True, name="Title")
    text(s, 0.6, 7.0, 8, 0.3, "Market vs. Model  ·  ADSP 31011", size=10, color=MUTED, name="Footer")
    text(s, W - 1.6, 7.0, 1.0, 0.3, f"{num} / {TOTAL}", size=10, color=MUTED, align=PP_ALIGN.RIGHT,
         name="Slide number")
    s.notes_slide.notes_text_frame.text = notes
    return s


def stat_card(s, x, y, w, h, big, label, sub=None, color=INK, big_size=40, fill=CARD):
    box(s, x, y, w, h, fill=fill)
    text(s, x + 0.3, y + 0.25, w - 0.6, 0.85, big, size=big_size, color=color, font=HEAD, bold=True)
    text(s, x + 0.3, y + 0.25 + big_size / 72 + 0.25, w - 0.6, 0.45, label, size=15, bold=True,
         color=TEXT if fill != INK2 else WHITE)
    if sub:
        text(s, x + 0.3, y + 0.25 + big_size / 72 + 0.7, w - 0.6, h - (big_size / 72 + 1.0), sub, size=14,
             color=MUTED if fill != INK2 else ICE)


def style_chart(chart, legend=True):
    chart.font.name = BODY
    chart.font.size = Pt(12)
    chart.font.color.rgb = MUTED
    chart.has_legend = legend
    if legend:
        chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(13)
        chart.legend.font.color.rgb = TEXT
    va = chart.value_axis
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = LINE
    va.format.line.fill.background()
    va.tick_labels.font.size = Pt(12)
    ca = chart.category_axis
    ca.format.line.color.rgb = LINE
    ca.tick_labels.font.size = Pt(13)
    ca.tick_labels.font.color.rgb = TEXT


# ---------------------------------------------------------------- 1. Title
s = prs.slides.add_slide(BLANK)
background(s, INK)
badge(s, 0.8, 1.05, "vs", fill=MARKET, d=0.75, size=20)
text(s, 0.8, 2.0, 11.5, 1.2, "Market vs. Model", size=60, color=WHITE, font=HEAD, bold=True)
text(s, 0.8, 3.25, 11.5, 0.9, "Can public NFL data out-price the betting markets?", size=26, color=ICE,
     font=HEAD, italic=True)
text(s, 0.8, 5.3, 11.5, 0.4, "Aidan Long  ·  Alex Beste  ·  Nisshanth Perumalsamy  ·  Hayden Angello", size=18,
     color=WHITE)
text(s, 0.8, 5.75, 11.5, 0.4, "ADSP 31011 Cloud Native Data Engineering  ·  Final project, December 2026",
     size=14, color=ICE)
s.notes_slide.notes_text_frame.text = (
    "Speaker: Alex. Introduce the team in one breath, then go straight to the question.")

# ---------------------------------------------------------------- 2. Problem
s = content_slide("Can public stats price a player's yards as well as the market?", "The problem", 2,
                  "Speaker: Alex (about 1.5 minutes with slide 1).\n"
                  "Kalshi now lists yes/no contracts on every starter's rushing and receiving yards, next to the "
                  "sportsbooks' player props. We built a model from public NFL stats only and asked whether it "
                  "prices those outcomes as well as the market, and where the two disagree.\n"
                  "Close with the one-liner: we tested whether public data can beat the market; it can't, so we "
                  "built a tool that shows where it disagrees, and why to be careful.\nSource: README.md, The problem.")
box(s, 0.6, 1.85, 5.6, 4.85, fill=INK)
text(s, 1.0, 2.2, 4.9, 0.4, "THE NEW MARKET", size=12, color=MARKET, bold=True)
text(s, 1.0, 2.6, 4.9, 1.9, "Kalshi lists a ladder of yes/no contracts on every starter's rushing and "
     "receiving yards, beside the sportsbooks' player props.", size=19, color=WHITE)
text(s, 1.0, 4.0, 4.9, 0.4, "OUR QUESTION", size=12, color=MODEL, bold=True)
text(s, 1.0, 4.4, 4.9, 1.6, "Does a model built only from public NFL stats price those outcomes as well "
     "as the market, and where do the two disagree?", size=19, color=WHITE)
who = [("Bettors and fantasy players", "Which disagreements deserve a second look, and which are the market "
        "knowing something the data doesn't"),
       ("Sports media and researchers", "An evidence-based read on how accurate these new markets are, and "
        "how early"),
       ("Market operators", "When a price moves ahead of public information")]
for i, (h, b) in enumerate(who):
    y = 1.85 + i * 1.65
    box(s, 6.6, y, 6.1, 1.45)
    badge(s, 6.9, y + 0.45, str(i + 1), fill=MODEL)
    text(s, 7.65, y + 0.2, 4.85, 0.4, h, size=17, bold=True)
    text(s, 7.65, y + 0.6, 4.85, 0.8, b, size=14, color=MUTED)

# ---------------------------------------------------------------- 3. Sources
s = content_slide("Four sources, one of them never stops", "Data sources", 3,
                  "Speaker: Nisshanth (about 1.5 minutes with slide 4).\n"
                  "Walk left to right. Kalshi is the market we test against; nflverse feeds the model; The Odds "
                  "API gives sportsbook prices; Bluesky is the live stream.\n"
                  "Big data: the capture writes the full Bluesky stream, about 481 events a second and 24.9 GB a "
                  "day raw, roughly 550 GB by Dec 11. Snowflake reads it in place instead of copying it.\n"
                  "Source: README.md, Data sources; reports/stream_profile.json.")
srcs = [("2.47M", "Kalshi", "Hourly prices on 41,361 NFL markets, July 2025 on (1.0 GB)", MARKET),
        ("481/s", "Bluesky", "The full public stream, live around the clock: ~24.9 GB a day raw", INK),
        ("281 MB", "nflverse", "Box scores, rosters, injuries and schedules in 86 files, 2015 on", MODEL),
        ("500", "The Odds API", "Free credits a month for sportsbook props: ~480 prices per game per pull", MUTED)]
cw = (W - 1.2 - 3 * 0.3) / 4
for i, (big, name, sub, col) in enumerate(srcs):
    stat_card(s, 0.6 + i * (cw + 0.3), 1.85, cw, 3.3, big, name, sub, color=col, big_size=40)
box(s, 0.6, 5.45, W - 1.2, 1.25, fill=INK)
text(s, 1.0, 5.6, W - 2.0, 1.0,
     [[("~550 GB by December 11.  ", {"bold": True, "color": MARKET, "size": 22, "font": HEAD}),
       ("Far past one laptop's memory or disk, so Snowflake reads the full stream where it sits in Cloud Storage; "
        "only the slim NFL slice is copied into tables.", {"color": WHITE, "size": 16})]],
     anchor=MSO_ANCHOR.MIDDLE)

# ---------------------------------------------------------------- 4. Traps
s = content_slide("What made the data hard", "Data challenges", 4,
                  "Speaker: Nisshanth.\n"
                  "Each trap would have quietly invented an edge. The first is the best story: leave in-game "
                  "rungs in, and a test model 'beats' the market because it is peeking at the result.\n"
                  "Also worth mentioning if time: Bluesky nicknames like Giants, Cardinals and Jets match other "
                  "sports.\nSource: README.md, Data traps we have hit.")
traps = [("Kalshi adds rungs during games",
          "9% of 2026 yard markets opened after kickoff. Leave them in and a test model 'beats' the market by "
          "peeking at the result."),
         ("A player who sits is not a NO",
          "Kalshi settled 476 inactive-player markets as 'scalar'; books void the bet. So the model prices "
          "yards if he plays."),
         ("Never give a bet a price it didn't have",
          "No assumed -110. A one-sided quote stays one-sided, and every bet is graded at the exact price offered."),
         ("Three names for one player",
          "Kalshi tickers, sportsbook names and nflverse IDs all differ, and get matched before anything else.")]
gw = (W - 1.2 - 0.3) / 2
for i, (h, b) in enumerate(traps):
    x = 0.6 + (i % 2) * (gw + 0.3)
    y = 1.85 + (i // 2) * 2.5
    box(s, x, y, gw, 2.2)
    badge(s, x + 0.35, y + 0.35, str(i + 1), fill=MARKET)
    text(s, x + 1.1, y + 0.35, gw - 1.4, 0.5, h, size=19, bold=True, color=INK)
    text(s, x + 1.1, y + 0.9, gw - 1.4, 1.2, b, size=15, color=MUTED)

# ---------------------------------------------------------------- 5. EDA findings
s = content_slide("The data told us what to build", "EDA", 5,
                  "Speaker: Nisshanth (about 2.5 minutes for slides 5-7).\n"
                  "Seven findings changed the design; these are the three clearest. Read each row as 'we saw X, "
                  "so we built Y'.\nSource: reports/eda.md, What the data told us to do.")
rows = [("80% of hourly price candles contain no trade",
         "The market's probability is the bid/ask midpoint, and a price counts only when both sides are quoted "
         "within 10 cents"),
        ("Receiver yards are skewed: mean 34, median 23, 23% of games at zero",
         "The model predicts the chance of clearing each threshold directly, not one average with a bell curve"),
        ("A questionable player plays 41% to 74% of the time, depending on Friday practice",
         "The chance he plays comes from the designation and practice status together")]
text(s, 0.6, 1.85, 5.6, 0.4, "WHAT WE SAW", size=12, color=MARKET, bold=True)
text(s, 6.9, 1.85, 5.8, 0.4, "WHAT IT CHANGED", size=12, color=MODEL, bold=True)
for i, (a, b) in enumerate(rows):
    y = 2.3 + i * 1.5
    box(s, 0.6, y, 5.6, 1.3)
    text(s, 0.9, y, 5.0, 1.3, a, size=17, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
    arrow = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(6.35), Inches(y + 0.45), Inches(0.4), Inches(0.4))
    arrow.fill.solid(); arrow.fill.fore_color.rgb = MODEL; arrow.line.fill.background(); arrow.shadow.inherit = False
    box(s, 6.9, y, 5.8, 1.3, fill=WHITE, line=LINE)
    text(s, 7.2, y, 5.2, 1.3, b, size=15, color=TEXT, anchor=MSO_ANCHOR.MIDDLE)

# ---------------------------------------------------------------- 6. Spread chart
s = content_slide("The market is sharp early; it just gets cheaper to trade", "EDA", 6,
                  "Speaker: Nisshanth.\n"
                  "Median bid/ask spread on a Kalshi player market, in cents, by hours before kickoff. It falls "
                  "from about 12 cents a week out to 2 at kickoff. Accuracy barely changes over the last three "
                  "days, so the market isn't learning much late; trading just gets cheaper. That is why every "
                  "comparison uses the last price before kickoff.\n"
                  "Source: reports/eda.md (Kalshi spreads in the week before kickoff); sql/analysis/price_path.sql.")
hours = [156, 144, 132, 120, 108, 96, 84, 72, 60, 48, 36, 24, 12, 0]
rec = [12, 11, 13, 9, 7, 7, 6, 6, 5, 5, 5, 5, 3, 2]
rush = [12, 13, 13, 9, 7, 7, 6, 6, 5, 5, 5, 4, 3, 2]
cd = CategoryChartData()
cd.categories = [f"{h}h" for h in hours]
cd.add_series("Receiving yards", rec)
cd.add_series("Rushing yards", rush)
gf = s.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, Inches(0.6), Inches(1.75), Inches(8.4), Inches(5.0), cd)
ch = gf.chart
style_chart(ch)
ch.has_title = True
ch.chart_title.text_frame.text = "Median spread, cents, by hours before kickoff"
tr = ch.chart_title.text_frame.paragraphs[0].runs[0].font
tr.size, tr.bold, tr.color.rgb, tr.name = Pt(14), True, TEXT, BODY
for ser, col in zip(ch.series, (MARKET, MODEL)):
    ser.format.line.color.rgb = col
    ser.format.line.width = Pt(2.75)
    ser.smooth = False
    ser.marker.format.fill.solid(); ser.marker.format.fill.fore_color.rgb = col
    ser.marker.format.line.color.rgb = col
stat_card(s, 9.4, 1.85, 3.3, 2.3, "12¢ → 2¢", "Spread, a week out to kickoff", None, color=MARKET, big_size=36)
stat_card(s, 9.4, 4.4, 3.3, 2.3, "≈ flat", "Accuracy over the last three days",
          None, color=MODEL, big_size=36)

# ---------------------------------------------------------------- 7. Stream
s = content_slide("The stream: every public Bluesky event, live", "EDA", 7,
                  "Speaker: Nisshanth.\n"
                  "Measured from the five-minute part files the capture landed in Cloud Storage over 14.5 days "
                  "(Nov 17 to Dec 1): 504 million Bluesky events, 304 GB of raw JSON, with a clear daily rhythm. "
                  "Kalshi quotes climb through each week as markets open and drop when the games settle. The one-hour "
                  "spike on Nov 30 is the capture catching up after a reconnect, not real traffic. The NFL slice is "
                  "small (about 3 posts a second name a team), which is why only that slice is copied into tables. "
                  "A one-time scan of the whole stream for posts naming players ran as 8 Cloud Run tasks in parallel "
                  "over 497 million events.\n"
                  "Source: reports/eda.md (The streaming sources); reports/stream_profile.json; "
                  "reports/bluesky_player_scan.md.")
pic = s.shapes.add_picture(str(FIG / "eda_stream_rate.png"), Inches(0.6), Inches(1.7), height=Inches(3.75))
pic.left = int((prs.slide_width - pic.width) / 2)
pic.name = "Stream rate chart"
facts = [("504M", "Bluesky events in 14.5 days"), ("304 GB", "raw JSON (84 GB compressed)"),
         ("120M", "Kalshi quotes (43 GB)"), ("~400/s", "on average, around the clock")]
cw = (W - 1.2 - 3 * 0.3) / 4
for i, (big, lab) in enumerate(facts):
    x = 0.6 + i * (cw + 0.3)
    box(s, x, 5.65, cw, 1.05)
    text(s, x + 0.25, 5.72, cw - 0.5, 0.5, big, size=24, font=HEAD, bold=True, color=INK if i else MARKET)
    text(s, x + 0.25, 6.22, cw - 0.5, 0.4, lab, size=13, color=MUTED)

# ---------------------------------------------------------------- 8. Star schema
s = content_slide("A star schema in Snowflake", "Queries and technical work", 8,
                  "Speaker: Aidan (about 2.5 minutes for slides 8-10).\n"
                  "Facts are events, in the middle; dimensions describe them, around the edge. The biggest fact "
                  "table, fact_market_price, holds 2.47 million rows: one Kalshi market in one hour.\n"
                  "dim_player is slowly changing, type 2: when a player changes team, position or number he gets a "
                  "new row, so a traded player's old games stay with his old team.\n"
                  "Source: README.md, The dimensional model; sql/mart/.")
cx, cy, cw2, chh = 4.05, 2.1, 5.2, 4.3
box(s, cx, cy, cw2, chh, fill=INK)
text(s, cx + 0.35, cy + 0.25, cw2 - 0.7, 0.4, "FACT TABLES", size=12, color=MARKET, bold=True)
facts = [("fact_market_price", "a market in one hour · 2.47M rows"),
         ("fact_market_snapshot", "last price before kickoff vs. model"),
         ("fact_player_game", "a player's yards in a game"),
         ("fact_prop_quote", "a sportsbook price at one moment"),
         ("fact_pick", "a contract on a saved board"),
         ("fact_team_mention", "Bluesky posts per team, 15 min")]
text(s, cx + 0.35, cy + 0.7, cw2 - 0.7, chh - 0.9,
     [[(n + "  ", {"bold": True, "color": WHITE, "size": 15}), (d, {"color": ICE, "size": 13})] for n, d in facts],
     space_after=6)
dims = [("dim_player", "type 2: history kept", True), ("dim_game", "one NFL game", False),
        ("dim_team", "one team", False), ("dim_date", "one day", False),
        ("dim_market", "one Kalshi market", False), ("dim_book", "one sportsbook", False)]
pos = [(0.6, 1.95), (0.6, 3.7), (0.6, 5.45), (9.75, 1.95), (9.75, 3.7), (9.75, 5.45)]
for (n, d, hi), (x, y) in zip(dims, pos):
    box(s, x, y, 3.0, 1.1, fill=MODEL if hi else CARD)
    text(s, x + 0.25, y + 0.15, 2.5, 0.45, n, size=17, bold=True, color=WHITE if hi else INK)
    if d:
        text(s, x + 0.25, y + 0.58, 2.5, 0.4, d, size=13, color=WHITE if hi else MUTED)
    sx = x + 3.0 if x < 5 else x
    ex = cx if x < 5 else cx + cw2
    ln = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(sx), Inches(y + 0.55), Inches(ex),
                                Inches(min(max(y + 0.55, cy + 0.3), cy + chh - 0.3)))
    ln.line.color.rgb = LINE
    ln.line.width = Pt(1.5)

# ---------------------------------------------------------------- 9. One question, one query
s = content_slide("One question, one query", "Queries and technical work", 9,
                  "Speaker: Aidan.\n"
                  "Every analysis question is one SQL file in sql/analysis/. This one rebuilds, in SQL, the table "
                  "behind the model's chance-he-plays input: how often a player with each injury designation "
                  "actually plays (41% to 74% for questionable, depending on Friday practice).\n"
                  "The SQL is written once, in Snowflake's dialect, and translated automatically (sqlglot) to run "
                  "on a local DuckDB file, so anyone can reproduce a number without a cloud account.\n"
                  "Source: sql/analysis/injury_play_rate.sql.")
qs = ["model_vs_market", "calibration", "price_path", "rolling_form", "team_changes", "injury_play_rate",
      "book_disagreement", "venue_comparison", "pick_scorecard", "stream_throughput", "buzz_vs_price",
      "data_profile"]
text(s, 0.6, 1.85, 4.2, 0.4, "12 QUESTIONS IN sql/analysis/", size=12, color=MARKET, bold=True)
for i, q in enumerate(qs):
    x = 0.6 + (i % 2) * 2.15
    y = 2.3 + (i // 2) * 0.72
    hi = q == "injury_play_rate"
    box(s, x, y, 2.0, 0.55, fill=MARKET if hi else CARD)
    text(s, x, y, 2.0, 0.55, q, size=13, bold=hi, color=WHITE if hi else TEXT, align=PP_ALIGN.CENTER,
         anchor=MSO_ANCHOR.MIDDLE)
sql = ("SELECT\n"
       "  COALESCE(i.report_status, 'No designation') AS status,\n"
       "  COALESCE(i.practice_status, 'Not listed') AS practice,\n"
       "  COUNT(*)                 AS player_weeks,\n"
       "  AVG(IFF(s.played, 1, 0)) AS play_rate\n"
       "FROM raw.nfl_injuries i\n"
       "JOIN raw.model_player_features s\n"
       "  ON s.gsis_id = i.gsis_id\n"
       " AND s.season = i.season AND s.week = i.week\n"
       "WHERE s.game_played\n"
       "  AND i.position IN ('WR', 'TE', 'RB', 'QB')\n"
       "GROUP BY 1, 2  HAVING COUNT(*) >= 50\n"
       "ORDER BY play_rate;")
box(s, 5.3, 1.85, 7.4, 4.85, fill=INK)
text(s, 5.65, 2.05, 6.8, 0.4, "How often does a player with each injury designation actually play?", size=15,
     bold=True, color=MARKET)
text(s, 5.65, 2.55, 6.8, 4.0, sql.split("\n"), size=13, color=WHITE, font="Courier New")

# ---------------------------------------------------------------- 10. Proving the numbers
s = content_slide("Proving the numbers tie out", "Queries and technical work", 10,
                  "Speaker: Aidan.\n"
                  "Reconciliation follows every count and total from the raw files to the final tables. Locally 60 "
                  "checks pass (1 skipped). On Snowflake, run by the scheduled cloud job, 60 pass and 0 fail; the "
                  "1 skip is the Cloud SQL comparison (issue #2). The Snowflake and local builds agree on model vs. "
                  "market to four decimal places.\n"
                  "The leakage test rebuilds the features with the future cut off and fails if any feature changes: "
                  "that's how we know no feature looks ahead.\n"

                  "Source: reports/reconciliation.md; reports/snowflake/reconciliation.md; tests/test_features_leakage.py.")
cards = [("60", "checks pass locally", "From landed files to marts, including the SQL build against the pandas "
          "pipeline, row for row", MODEL),
         ("60", "checks pass on Snowflake", "Run by the scheduled cloud job; 0 fail, 1 skipped (Cloud SQL)", MARKET),
         ("4", "decimal places", "Snowflake and local builds agree on every model-vs-market number", INK)]
cw = (W - 1.2 - 2 * 0.3) / 3
for i, (big, lab, sub, col) in enumerate(cards):
    stat_card(s, 0.6 + i * (cw + 0.3), 1.85, cw, 2.9, big, lab, sub, color=col, big_size=54)
box(s, 0.6, 5.05, W - 1.2, 1.65, fill=INK)
badge(s, 1.0, 5.6, "✓", fill=MODEL, d=0.55, size=18)
text(s, 1.85, 5.05, W - 2.8, 1.65,
     [[("No feature looks ahead.  ", {"bold": True, "color": WHITE, "size": 19, "font": HEAD}),
       ("A test rebuilds the feature table from data cut off before each week and fails if any of that "
        "week's features change.", {"color": ICE, "size": 16})]], anchor=MSO_ANCHOR.MIDDLE)

# ---------------------------------------------------------------- 11. Architecture
s = content_slide("How the data moves", "Architecture and pipeline", 11,
                  "Speaker: Hayden (about 2.5 minutes for slides 11-13).\n"
                  "Collect: the live capture runs on Cloud Run nonstop; the historical collectors run from a "
                  "laptop, because Kalshi and the sportsbook API don't answer from the cloud machines we tried.\n"
                  "Cloud Storage is the landing zone. Python cleans, matches players, models and builds the board. "
                  "Cloud SQL holds the live side (OLTP); Snowflake is the warehouse (OLAP). The dashboard and "
                  "Claude read Snowflake; the dashboard writes tracked picks back to Cloud SQL.\n"
                  "Source: docs/build_so_far.md, How the data moves.")
cols = [("Collect", [("Live capture", "Cloud Run, always on"), ("Collectors", "Python, run from a laptop")], INK),
        ("Land", [("Cloud Storage", "raw files + staged tables")], MUTED),
        ("Clean and model", [("Python pipeline", "match players, model, edge board")], MODEL),
        ("Store", [("Cloud SQL", "live store · OLTP"), ("Snowflake", "warehouse · OLAP")], MARKET),
        ("Serve", [("Dashboard", "Streamlit on Cloud Run"), ("Claude", "over MCP, read-only")], INK)]
text(s, 0.6, 1.75, 12, 0.4, "Kalshi  ·  Bluesky  ·  nflverse  ·  The Odds API", size=15, bold=True, color=MUTED)
colw, gap = 2.15, 0.36
for i, (h, items, col) in enumerate(cols):
    x = 0.6 + i * (colw + gap)
    badge(s, x, 2.3, str(i + 1), fill=col, d=0.45, size=14)
    text(s, x + 0.55, 2.3, colw - 0.5, 0.45, h, size=16, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
    n = len(items)
    ih = 1.6 if n == 2 else 3.5
    for j, (a, b) in enumerate(items):
        y = 3.0 + j * (ih + 0.3)
        box(s, x, y, colw, ih, fill=col)
        text(s, x + 0.15, y, colw - 0.3, ih,
             [[(a, {"bold": True, "size": 17, "color": WHITE})], [(b, {"size": 13, "color": WHITE})]],
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    if i < len(cols) - 1:
        ar = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x + colw + 0.05), Inches(4.55), Inches(0.26),
                                Inches(0.4))
        ar.fill.solid(); ar.fill.fore_color.rgb = LINE; ar.line.fill.background(); ar.shadow.inherit = False

# ---------------------------------------------------------------- 12. Tools
s = content_slide("Each tool has one job", "Architecture and pipeline", 12,
                  "Speaker: Hayden.\n"
                  "One sentence per tool. Stress the OLTP-to-OLAP story: Cloud SQL is the tidy live database you "
                  "write to (third normal form, current state only); Snowflake is the warehouse you analyze in "
                  "(RAW, staging views, star schema).\n"
                  "Local twin: the same SQL runs on DuckDB and Postgres runs in Docker, so every number can be "
                  "reproduced without a cloud account.\nSource: README.md, Architecture.")
tools = [("Cloud Storage", "Landing zone: raw files as collected, and the staged tables the warehouse loads"),
         ("Cloud SQL", "Live store in third normal form: prices, boards and tracked picks (OLTP)"),
         ("Snowflake", "Warehouse: RAW, then staging views, then the star schema (OLAP)"),
         ("Cloud Run", "Runs the always-on capture, the dashboard and the scheduled refresh job"),
         ("Docker", "One image runs every job: pipeline, app, MCP server, capture"),
         ("Streamlit", "The dashboard: edge board, scorecard, model vs. market, pipeline health"),
         ("Claude over MCP", "Plain-English questions about the warehouse, read-only"),
         ("DuckDB + local Postgres", "A laptop twin: every number reproducible without a cloud account")]
gw = (W - 1.2 - 0.3) / 2
for i, (h, b) in enumerate(tools):
    x = 0.6 + (i % 2) * (gw + 0.3)
    y = 1.85 + (i // 2) * 1.22
    box(s, x, y, gw, 1.05)
    badge(s, x + 0.25, y + 0.27, str(i + 1), fill=MODEL if i < 7 else MUTED)
    text(s, x + 0.95, y + 0.08, gw - 1.15, 0.45, h, size=16, bold=True, color=INK)
    text(s, x + 0.95, y + 0.48, gw - 1.15, 0.55, b, size=14, color=MUTED)

# ---------------------------------------------------------------- 13. Running it for real
s = content_slide("Running it for real, on free credits", "Architecture and pipeline", 13,
                  "Speaker: Hayden.\n"
                  "The capture has run around the clock since Nov 17. A Cloud Run job, started by Cloud Scheduler "
                  "timers, builds boards, pulls closing prices before kickoffs and rebuilds Snowflake with its "
                  "checks twice a week (Chicago time).\n"
                  "What broke, and how we recovered: the first Snowflake trial ended on Nov 25 and the warehouse "
                  "was rebuilt from Cloud Storage alone; the timers returned 403 until the job's role was fixed "
                  "(Nov 28).\nSource: docs/build_so_far.md; docs/handoff.md turn log.")
sched = [("Thu + Sun 9:00", "Build a new edge board"),
         ("Before kickoffs", "Pull closing prices (Mon, Thu 18:15; Sun 11:00, 14:00, 18:00)"),
         ("Tue + Fri 6:00", "Kalshi history, Silver, Gold, grading; rebuild Snowflake and its checks")]
text(s, 0.6, 1.85, 6.2, 0.4, "THE WEEKLY LOOP", size=12, color=MARKET, bold=True)
for i, (when, what) in enumerate(sched):
    y = 2.3 + i * 1.15
    box(s, 0.6, y, 6.2, 0.95)
    text(s, 0.85, y, 1.9, 0.95, when, size=15, bold=True, color=MODEL, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 2.8, y, 3.85, 0.95, what, size=14, color=TEXT, anchor=MSO_ANCHOR.MIDDLE)
box(s, 0.6, 5.85, 6.2, 0.85, fill=INK)
text(s, 0.85, 5.85, 5.8, 0.85, [[("Free credits only.  ", {"bold": True, "color": MARKET}),
                                 ("The always-on capture costs about $1.75 a day of trial credit.",
                                  {"color": WHITE})]], size=15, anchor=MSO_ANCHOR.MIDDLE)
text(s, 7.2, 1.85, 5.5, 0.4, "SAFETY RULES", size=12, color=MARKET, bold=True)
box(s, 7.2, 2.3, 5.5, 1.85)
text(s, 7.45, 2.3, 5.0, 1.85,
     ["A failed odds pull never replaces the last good board",
      "An odds run never spends more than 80 credits",
      "Secrets live in Secret Manager, never in the repo"], size=15, color=TEXT, space_after=8,
     anchor=MSO_ANCHOR.MIDDLE)
text(s, 7.2, 4.4, 5.5, 0.4, "WHAT BROKE, AND THE FIX", size=12, color=MARKET, bold=True)
box(s, 7.2, 4.85, 5.5, 1.85)
text(s, 7.45, 4.85, 5.0, 1.85,
     [[("Snowflake trial ended (Nov 25): ", {"bold": True}), ("rebuilt from Cloud Storage alone", {})],
      [("Timers returned 403: ", {"bold": True}), ("granted the role to run the job with overrides", {})]],
     size=15, color=TEXT, space_after=8, anchor=MSO_ANCHOR.MIDDLE)

# ---------------------------------------------------------------- 14. Demo
s = content_slide("Demo: the edge board, live", "Demo", 14,
                  "Speaker: Aidan (2 minutes). Rehearse; record ahead of time if the live proxy is slow.\n"
                  "1. Edge board tab: point at the caution column; toggle 'only unders on established, healthy "
                  "players'.\n2. Model vs. market tab: Kalshi's Brier score beats the model on all three markets.\n"
                  "3. Data and pipeline tab: table sizes and the reconciliation checks.\n"
                  "4. Claude over MCP: one plain-English question, e.g. which team had the most Bluesky mentions "
                  "last Sunday; show it can only read.\n"
                  "Before recording: nothing sensitive on screen (address bar, terminal history, .env).")
steps = [("Edge board", "The latest disagreements, each with its caution. Toggle 'only unders on established, "
          "healthy players'."),
         ("Model vs. market", "Kalshi's Brier score beats the model on all three markets."),
         ("Data and pipeline", "Table sizes and the reconciliation checks, all passing."),
         ("Ask Claude", "One plain-English question over MCP, and proof it can only read.")]
cw = (W - 1.2 - 3 * 0.3) / 4
for i, (h, b) in enumerate(steps):
    x = 0.6 + i * (cw + 0.3)
    box(s, x, 1.95, cw, 3.6, fill=CARD)
    badge(s, x + 0.3, 2.25, str(i + 1), fill=MARKET if i < 3 else MODEL, d=0.65, size=20)
    text(s, x + 0.3, 3.15, cw - 0.6, 0.5, h, size=19, bold=True, color=INK)
    text(s, x + 0.3, 3.7, cw - 0.6, 2.1, b, size=15, color=MUTED)
text(s, 0.6, 5.85, W - 1.2, 0.5, "Paper tracking only: no rule here has beaten its price in a backtest.", size=15,
     italic=True, color=MUTED)

# ---------------------------------------------------------------- 15. Finding 1
s = content_slide("Finding 1: the market prices it better", "Findings", 15,
                  "Speaker: Alex (about 2.5 minutes for slides 15-17).\n"
                  "Brier score: the average squared gap between a predicted probability and what happened. Lower "
                  "is better. Kalshi is lower on all three markets, scored on 32,311 liquid markets at the last "
                  "quote before kickoff, and every gap's 95% interval (resampling whole games) excludes zero.\n"
                  "The game model also trails the sportsbooks' closing lines in every season from 2018 "
                  "(2,376 games).\nSource: reports/market_eval.md; reports/games_eval.md.")
cd = CategoryChartData()
cd.categories = ["Receiving yards", "Rushing yards", "Game winner"]
cd.add_series("Kalshi", (0.1750, 0.1713, 0.2119))
cd.add_series("Our model", (0.1823, 0.1833, 0.2207))
gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.6), Inches(1.75), Inches(8.2), Inches(5.0), cd)
ch = gf.chart
style_chart(ch)
ch.has_title = True
ch.chart_title.text_frame.text = "Brier score at the last price before kickoff (lower is better)"
tr = ch.chart_title.text_frame.paragraphs[0].runs[0].font
tr.size, tr.bold, tr.color.rgb, tr.name = Pt(14), True, TEXT, BODY
ch.value_axis.minimum_scale = 0.15
ch.value_axis.maximum_scale = 0.23
ch.value_axis.tick_labels.number_format = '0.00'
ch.value_axis.tick_labels.number_format_is_linked = False
plot = ch.plots[0]
plot.gap_width = 80
plot.overlap = -10
plot.has_data_labels = True
dl = plot.data_labels
dl.number_format = '0.000'
dl.number_format_is_linked = False
dl.position = XL_LABEL_POSITION.OUTSIDE_END
dl.font.size = Pt(13)
dl.font.color.rgb = TEXT
for ser, col in zip(ch.series, (MARKET, MODEL)):
    ser.format.fill.solid(); ser.format.fill.fore_color.rgb = col
stat_card(s, 9.2, 1.85, 3.5, 2.35, "3 of 3", "markets where Kalshi wins",
          "Every gap's 95% interval excludes zero", color=MARKET, big_size=40)
stat_card(s, 9.2, 4.4, 3.5, 2.3, "Every season", "game model trails the lines",
          "Sportsbook closing lines, 2018 to 2026, 2,376 games", color=INK, big_size=30)

# ---------------------------------------------------------------- 16. Finding 2
s = content_slide("Finding 2: betting the disagreements doesn't pay", "Findings", 16,
                  "Speaker: Alex.\n"
                  "Simulated bets after Kalshi's spread and taker fee, current model, by side and minimum edge "
                  "(5 or 10 cents). Overs lose badly; unders sit around zero, within noise. At every edge threshold "
                  "the current model's yardage bets lose 1% to 7%.\n"
                  "The model trails most on players with little history: on rushing, a Brier gap of +0.037 for "
                  "players with 0-3 career games vs. +0.010 for established players.\n"
                  "If asked: the older 'checkpoint' rushing model shows a small positive ROI, but every one of its "
                  "95% intervals includes zero.\nSource: reports/market_eval.md (Overs and unders; Where the model "
                  "trails the market).")
cd = CategoryChartData()
cd.categories = ["Receiving, 5¢ edge", "Receiving, 10¢ edge", "Rushing, 5¢ edge", "Rushing, 10¢ edge"]
cd.add_series("Overs", (-4.7, -5.4, -12.5, -21.1))
cd.add_series("Unders", (-2.7, -1.8, 3.2, 2.3))
gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(0.6), Inches(1.75), Inches(8.2), Inches(5.0), cd)
ch = gf.chart
style_chart(ch)
ch.has_title = True
ch.chart_title.text_frame.text = "Simulated return on money staked, %, after fees"
tr = ch.chart_title.text_frame.paragraphs[0].runs[0].font
tr.size, tr.bold, tr.color.rgb, tr.name = Pt(14), True, TEXT, BODY
ch.category_axis.reverse_order = True
from pptx.enum.chart import XL_TICK_LABEL_POSITION
ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
ch.value_axis.minimum_scale = -25
ch.value_axis.maximum_scale = 10
plot = ch.plots[0]
plot.gap_width = 60
plot.overlap = -10
plot.has_data_labels = True
dl = plot.data_labels
dl.number_format = '+0.0;-0.0'
dl.number_format_is_linked = False
dl.position = XL_LABEL_POSITION.OUTSIDE_END
dl.font.size = Pt(13)
dl.font.color.rgb = TEXT
for ser, col in zip(ch.series, (MARKET, MODEL)):
    ser.format.fill.solid(); ser.format.fill.fore_color.rgb = col
    ser.invert_if_negative = False
stat_card(s, 9.2, 1.85, 3.5, 2.35, "−1% to −7%", "every edge threshold",
          "Current model's yardage bets, after fees", color=MARKET, big_size=30)
stat_card(s, 9.2, 4.4, 3.5, 2.3, "4×", "bigger gap on new players",
          "Rushing: +0.037 Brier gap at 0-3 games vs. +0.010", color=INK, big_size=30)

# ---------------------------------------------------------------- 17. So what
s = prs.slides.add_slide(BLANK)
background(s, INK)
text(s, 0.6, 0.35, 10, 0.35, "SO WHAT", size=12, color=MARKET, bold=True)
text(s, 0.6, 0.65, 12.1, 0.9, "The product: a board of disagreements, with cautions", size=34, color=WHITE,
     font=HEAD, bold=True)
text(s, W - 1.6, 7.0, 1.0, 0.3, f"{TOTAL} / {TOTAL}", size=10, color=ICE, align=PP_ALIGN.RIGHT)
s.notes_slide.notes_text_frame.text = (
    "Speaker: Alex.\n"
    "Not a pick machine: a short list of disagreements, each with its reason for caution written on the row (an "
    "over, on the injury report, little history, coming off a layoff, or our data says he's out while a book "
    "still prices him), tracked on paper against closing prices.\n"
    "BEFORE RECORDING: fill in the season-to-date record from the dashboard's Scorecard tab. The first board, LAC "
    "at BAL on Nov 16, went 6-4, +1.24 units: one game, not proof.\n"
    "Close with the one-liner: we tested whether public data can beat the market; it can't, so we built a tool "
    "that shows where it disagrees, and why to be careful.")
items = [("Not a pick machine", "A short list of the biggest model-vs-market gaps, each with the reason for "
          "caution written on the row"),
         ("Tracked honestly", "Paper picks graded at the exact price offered, against closing prices"),
         ("What's next", "A multi-season sportsbook backtest (needs paid historical prop odds), and fan tone vs. "
          "price from the Bluesky stream")]
for i, (h, b) in enumerate(items):
    y = 1.9 + i * 1.3
    box(s, 0.6, y, 7.2, 1.1, fill=INK2)
    badge(s, 0.9, y + 0.3, str(i + 1), fill=MODEL)
    text(s, 1.65, y + 0.12, 6.0, 0.4, h, size=17, bold=True, color=WHITE)
    text(s, 1.65, y + 0.5, 6.0, 0.6, b, size=14, color=ICE)
box(s, 8.2, 1.9, 4.5, 3.7, fill=INK2)
text(s, 8.5, 2.1, 3.9, 0.4, "PAPER RECORD", size=12, color=MARKET, bold=True)
text(s, 8.5, 2.5, 3.9, 0.9, "6–4", size=54, font=HEAD, bold=True, color=WHITE)
text(s, 8.5, 3.5, 3.9, 0.9, "+1.24 units on the first board, LAC at BAL, Nov 16. One game: a good sign, "
     "not proof.", size=14, color=ICE)
box(s, 8.5, 4.55, 3.9, 0.8, fill=MARKET)
text(s, 8.65, 4.55, 3.6, 0.8, "Season to date: update from the Scorecard tab before recording", size=13,
     bold=True, color=WHITE, anchor=MSO_ANCHOR.MIDDLE)
text(s, 0.6, 6.0, 12.1, 0.8, "Public data can't beat the market. So we built a tool that shows where it "
     "disagrees, and why to be careful.", size=20, font=HEAD, italic=True, color=WHITE)

prs.save(OUT)
print(OUT)
