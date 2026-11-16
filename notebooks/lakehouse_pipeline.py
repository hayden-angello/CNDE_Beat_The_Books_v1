# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Market vs. Model: Bronze → Silver → Gold
# MAGIC
# MAGIC Builds the lakehouse tables from files uploaded to the `raw` Volume:
# MAGIC
# MAGIC | Folder in Volume | Contents |
# MAGIC |---|---|
# MAGIC | `kalshi_markets/` | hourly JSONL from `capture.py` |
# MAGIC | `bluesky/` | hourly JSONL from `capture.py` |
# MAGIC | `nflverse/` | `games.csv`, `roster_weekly_2026.csv` |
# MAGIC | `results/` | `kalshi_game_calibration.csv` from `calibration.py` |
# MAGIC
# MAGIC Run cell 1 first to create the schema and Volume, upload the files, then Run All.

# COMMAND ----------

# Cell 1: schema and Volume
CATALOG, SCHEMA = "workspace", "market_vs_model"
RAW = f"/Volumes/{CATALOG}/{SCHEMA}/raw"
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{SCHEMA}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {CATALOG}.{SCHEMA}.raw")
spark.sql(f"USE {CATALOG}.{SCHEMA}")

from pyspark.sql import functions as F, types as T, Window

# Kalshi uses a few team codes that differ from nflverse
KALSHI_TO_NFLVERSE = {"JAC": "JAX", "WSH": "WAS", "LAR": "LA", "ARZ": "ARI"}
NFLVERSE_TO_KALSHI = {v: k for k, v in KALSHI_TO_NFLVERSE.items()}

# COMMAND ----------

# MAGIC %md
# MAGIC ## Bronze: raw messages as rows, untouched
# MAGIC One row per raw line, with the source file and ingest time. Tonight this is a full
# MAGIC reload; the production version switches to Auto Loader so it appends incrementally.

# COMMAND ----------

for folder in ["kalshi_markets", "bluesky", "nflverse", "results"]:
    print(f"--- {folder}")
    for f in dbutils.fs.ls(f"{RAW}/{folder}/"):
        print(f"  {f.name:40s} {f.size:>12,} bytes")
        if f.name.endswith("/"):
            for sub in dbutils.fs.ls(f.path):
                print(f"      {sub.name:36s} {sub.size:>12,} bytes")

# COMMAND ----------

def load_bronze(folder, table):
    (spark.read.option("recursiveFileLookup", "true").text(f"{RAW}/{folder}/")
         .withColumn("source_file", F.col("_metadata.file_path"))
         .withColumn("ingested_at", F.current_timestamp())
         .write.mode("overwrite").option("overwriteSchema", "true")
         .saveAsTable(table))
    print(table, spark.table(table).count(), "rows")

load_bronze("kalshi_markets", "bronze_kalshi_markets")
load_bronze("bluesky", "bronze_bluesky")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver: Kalshi market snapshots
# MAGIC Grain: one row per market ticker per poll. Prices normalized to 0–1 probabilities.

# COMMAND ----------

# Infer the nested schema once from the raw files, then parse the Bronze rows with it
kalshi_schema = spark.read.option("recursiveFileLookup", "true").json(f"{RAW}/kalshi_markets/").schema
kalshi = (spark.table("bronze_kalshi_markets")
          .select(F.from_json("value", kalshi_schema).alias("r")).select("r.*"))
fields = set(kalshi.schema["market"].dataType.fieldNames())

def price(name):
    if f"{name}_dollars" in fields:
        return F.col(f"market.{name}_dollars").cast("double")
    if name in fields:
        return (F.col(f"market.{name}") / 100).cast("double")
    return F.lit(None).cast("double")

def number(name):
    for n in (name, f"{name}_fp"):
        if n in fields:
            return F.col(f"market.{n}").cast("double")
    return F.lit(None).cast("double")

def text(name):
    return F.col(f"market.{name}").cast("string") if name in fields else F.lit(None).cast("string")

silver_kalshi = (kalshi.select(
        F.col("received_at").cast("timestamp").alias("snapshot_ts"),
        F.col("series"),
        text("ticker").alias("ticker"),
        text("event_ticker").alias("event_ticker"),
        text("title").alias("title"),
        text("yes_sub_title").alias("outcome_label"),
        number("floor_strike").alias("floor_strike"),
        price("yes_bid").alias("yes_bid"),
        price("yes_ask").alias("yes_ask"),
        price("last_price").alias("last_price"),
        number("volume").alias("volume"),
        number("open_interest").alias("open_interest"))
    .withColumn("mid", (F.col("yes_bid") + F.col("yes_ask")) / 2)
    .dropDuplicates(["ticker", "snapshot_ts"]))

silver_kalshi.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_kalshi_snapshots")
display(spark.table("silver_kalshi_snapshots").limit(10))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver: Bluesky posts, deletions applied, matched to teams
# MAGIC Bluesky's developer guidelines require honoring deletions, so delete events remove
# MAGIC the matching create. Grain: one row per post per team mentioned.

# COMMAND ----------

envelope = "received_at string, raw string"
jetstream = T.StructType([
    T.StructField("did", T.StringType()),
    T.StructField("time_us", T.LongType()),
    T.StructField("kind", T.StringType()),
    T.StructField("commit", T.StructType([
        T.StructField("operation", T.StringType()),
        T.StructField("collection", T.StringType()),
        T.StructField("rkey", T.StringType()),
        T.StructField("record", T.StructType([
            T.StructField("text", T.StringType()),
            T.StructField("createdAt", T.StringType()),
            T.StructField("langs", T.ArrayType(T.StringType()))]))]))])

events = (spark.table("bronze_bluesky")
    .select(F.from_json("value", envelope).alias("e"))
    .select(F.from_json("e.raw", jetstream).alias("j"))
    .where(F.col("j.kind") == "commit")
    .select(F.col("j.did").alias("did"),
            F.col("j.commit.rkey").alias("rkey"),
            F.col("j.commit.operation").alias("operation"),
            F.col("j.commit.record.text").alias("text"),
            F.expr("timestamp_micros(j.time_us)").alias("event_ts")))

creates = events.where("operation = 'create' AND text IS NOT NULL")
deletes = events.where("operation = 'delete'").select("did", "rkey")
posts = creates.join(deletes, ["did", "rkey"], "left_anti")

TEAMS = {
    "ARI": "cardinals", "ATL": "falcons", "BAL": "ravens", "BUF": "bills",
    "CAR": "panthers", "CHI": "bears", "CIN": "bengals", "CLE": "browns",
    "DAL": "cowboys", "DEN": "broncos", "DET": "lions", "GB": "packers",
    "HOU": "texans", "IND": "colts", "JAX": "jaguars|jags", "KC": "chiefs",
    "LV": "raiders", "LAC": "chargers", "LA": "rams", "MIA": "dolphins",
    "MIN": "vikings", "NE": "patriots|pats", "NO": "saints", "NYG": "giants",
    "NYJ": "jets", "PHI": "eagles", "PIT": "steelers", "SF": "49ers|niners",
    "SEA": "seahawks", "TB": "buccaneers|bucs", "TEN": "titans", "WAS": "commanders",
}
matches = F.array(*[F.when(F.col("text").rlike(f"(?i)\\b({pat})\\b"), F.lit(code))
                    for code, pat in TEAMS.items()])

silver_posts = (posts
    .withColumn("teams", F.filter(matches, lambda x: x.isNotNull()))
    .withColumn("team", F.explode("teams"))
    .drop("teams", "operation"))

silver_posts.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_bluesky_team_posts")
print("posts kept:", posts.count(), "| deletions applied:", deletes.count(),
      "| team-matched rows:", spark.table("silver_bluesky_team_posts").count())

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: dimensions

# COMMAND ----------

# dim_game: one row per game, PK game_id (nflverse)
games = spark.read.option("header", True).option("inferSchema", True).csv(f"{RAW}/nflverse/games.csv")
dim_game = (games.where(F.col("season") == 2026)
    .select("game_id", "season", "week", "game_type", "gameday", "gametime",
            F.to_utc_timestamp(
                F.to_timestamp(
                    F.concat_ws(" ",
                        F.col("gameday").cast("string"),
                        F.regexp_extract(F.col("gametime").cast("string"), r"(\d{1,2}:\d{2})", 1)),
                    "yyyy-MM-dd H:mm"),
                "America/New_York").alias("kickoff_utc"),
            "home_team", "away_team", "home_score", "away_score", "result"))
dim_game.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("dim_game")

# dim_player: SCD Type 2 on team, from weekly rosters. A new version starts when a player changes team.
rosters = (spark.read.option("header", True).option("inferSchema", True)
           .csv(f"{RAW}/nflverse/roster_weekly_2026.csv")
           .where(F.col("gsis_id").isNotNull())
           .select("gsis_id", "full_name", "position", "team", "week"))
w = Window.partitionBy("gsis_id").orderBy("week")
latest_week = rosters.agg(F.max("week")).first()[0]
dim_player = (rosters
    .withColumn("changed", (F.lag("team").over(w) != F.col("team")).cast("int"))
    .fillna({"changed": 1})
    .withColumn("version", F.sum("changed").over(w))
    .groupBy("gsis_id", "version")
    .agg(F.first("full_name").alias("full_name"), F.first("position").alias("position"),
         F.first("team").alias("team"),
         F.min("week").alias("valid_from_week"), F.max("week").alias("last_seen_week"))
    .withColumn("is_current", F.col("last_seen_week") == F.lit(latest_week))
    .withColumn("valid_to_week", F.when(F.col("is_current"), F.lit(None)).otherwise(F.col("last_seen_week")))
    .withColumn("player_sk", F.sha2(F.concat_ws("|", "gsis_id", "valid_from_week"), 256))
    .select("player_sk", "gsis_id", "full_name", "position", "team",
            "valid_from_week", "valid_to_week", "is_current"))
dim_player.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("dim_player")
print("players:", dim_player.select("gsis_id").distinct().count(),
      "| versions:", dim_player.count(),
      "| players who changed teams:", dim_player.where("NOT is_current").select("gsis_id").distinct().count())

# COMMAND ----------

# dim_market: one row per Kalshi market, PK ticker, FK game_id.
# Event tickers look like KXNFLGAME-26NOV15CINWAS: a date, then both teams' codes.
to_kalshi = F.create_map(*[F.lit(x) for kv in NFLVERSE_TO_KALSHI.items() for x in kv])
w_latest = Window.partitionBy("ticker").orderBy(F.col("snapshot_ts").desc())
latest = (spark.table("silver_kalshi_snapshots")
    .withColumn("rn", F.row_number().over(w_latest)).where("rn = 1").drop("rn")
    .withColumn("date_code", F.regexp_extract("event_ticker", r"-(\d{2}[A-Z]{3}\d{2})", 1))
    .withColumn("teams_code", F.regexp_extract("event_ticker", r"-\d{2}[A-Z]{3}\d{2}([A-Z]+)", 1))
    .withColumn("game_date", F.to_date("date_code", "yyMMMdd")))

g = (spark.table("dim_game")
     .withColumn("home_k", F.coalesce(to_kalshi[F.col("home_team")], F.col("home_team")))
     .withColumn("away_k", F.coalesce(to_kalshi[F.col("away_team")], F.col("away_team")))
     .select("game_id", F.to_date("gameday").alias("gameday"), "home_k", "away_k"))

dim_market = (latest.join(g,
        (latest.game_date == g.gameday)
        & (F.instr(latest.teams_code, g.home_k) > 0)
        & (F.instr(latest.teams_code, g.away_k) > 0), "left")
    .select("ticker", "event_ticker", F.col("series").alias("series_ticker"),
            F.when(F.col("series").contains("LADDER"), "player_ladder")
             .when(F.col("series").isin("KXNFLRSHYDS", "KXNFLRECYDS", "KXNFLPASSYDS"), "player_yards")
             .otherwise("game_line").alias("market_type"),
            "title", "outcome_label", "floor_strike", "game_id",
            F.lit(None).cast("string").alias("player_sk"))  # filled by player matching (next step)
    .dropDuplicates(["ticker"]))
dim_market.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("dim_market")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: facts

# COMMAND ----------

# fact_market_price: grain = ticker x minute
fact_price = (spark.table("silver_kalshi_snapshots")
    .withColumn("minute_ts", F.date_trunc("minute", "snapshot_ts"))
    .groupBy("ticker", "minute_ts")
    .agg(F.max_by("mid", "snapshot_ts").alias("mid"),
         F.max_by("yes_bid", "snapshot_ts").alias("yes_bid"),
         F.max_by("yes_ask", "snapshot_ts").alias("yes_ask"),
         F.max_by("last_price", "snapshot_ts").alias("last_price"),
         F.max("volume").alias("volume")))
fact_price.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("fact_market_price")

# fact_sentiment: grain = team x 15-minute window (sentiment score comes with the model)
fact_sent = (spark.table("silver_bluesky_team_posts")
    .groupBy("team", F.window("event_ts", "15 minutes").alias("w"))
    .agg(F.count("*").alias("post_count"))
    .select("team", F.col("w.start").alias("window_start"), "post_count",
            F.lit(None).cast("double").alias("sentiment_score")))
fact_sent.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("fact_sentiment")

# fact_model_edge: grain = market x game (player added for player markets).
# Market side is real; model columns fill in when the baseline model is trained.
cal = spark.read.option("header", True).option("inferSchema", True).csv(f"{RAW}/results/kalshi_game_calibration.csv")
fact_edge = cal.select(
    F.col("kalshi_ticker").alias("ticker"), "game_id",
    F.lit(None).cast("string").alias("player_sk"),
    F.col("p_home_win").alias("p_market"),
    F.lit(None).cast("double").alias("p_model"),
    F.lit(None).cast("double").alias("edge"),
    F.col("home_won").alias("outcome"),
    F.col("brier").alias("brier_market"),
    F.lit(None).cast("double").alias("brier_model"))
fact_edge.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable("fact_model_edge")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Checks: row counts, match rates, first result

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT 'bronze_kalshi_markets' AS tbl, COUNT(*) AS n FROM bronze_kalshi_markets
# MAGIC UNION ALL SELECT 'bronze_bluesky', COUNT(*) FROM bronze_bluesky
# MAGIC UNION ALL SELECT 'silver_kalshi_snapshots', COUNT(*) FROM silver_kalshi_snapshots
# MAGIC UNION ALL SELECT 'silver_bluesky_team_posts', COUNT(*) FROM silver_bluesky_team_posts
# MAGIC UNION ALL SELECT 'dim_game', COUNT(*) FROM dim_game
# MAGIC UNION ALL SELECT 'dim_player', COUNT(*) FROM dim_player
# MAGIC UNION ALL SELECT 'dim_market', COUNT(*) FROM dim_market
# MAGIC UNION ALL SELECT 'fact_market_price', COUNT(*) FROM fact_market_price
# MAGIC UNION ALL SELECT 'fact_sentiment', COUNT(*) FROM fact_sentiment
# MAGIC UNION ALL SELECT 'fact_model_edge', COUNT(*) FROM fact_model_edge

# COMMAND ----------

# MAGIC %sql
# MAGIC -- Risk 2: share of captured markets matched to an nflverse game
# MAGIC SELECT market_type, COUNT(*) AS markets,
# MAGIC        ROUND(100 * AVG(CASE WHEN game_id IS NOT NULL THEN 1 ELSE 0 END), 1) AS pct_matched_to_game
# MAGIC FROM dim_market GROUP BY market_type ORDER BY markets DESC

# COMMAND ----------

# MAGIC %sql
# MAGIC -- First result: market Brier score by week
# MAGIC SELECT g.week, COUNT(*) AS games, ROUND(AVG(e.brier_market), 4) AS brier_market
# MAGIC FROM fact_model_edge e JOIN dim_game g USING (game_id)
# MAGIC GROUP BY g.week ORDER BY g.week

# COMMAND ----------

# MAGIC %sql
# MAGIC -- Fan attention: most-mentioned teams today
# MAGIC SELECT team, SUM(post_count) AS posts FROM fact_sentiment
# MAGIC GROUP BY team ORDER BY posts DESC LIMIT 10