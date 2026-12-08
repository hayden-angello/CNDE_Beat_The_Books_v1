"""Fixed choices for the distribution yardage model. Later steps read the same file."""
from pathlib import Path

from ingest import LANDING, REPO_ROOT

FIRST_SEASON = 2015
# Same game types the existing feature table keeps.
GAME_TYPES = ["REG", "WC", "DIV", "CON", "SB"]

# Scope. Fullbacks are not a separate roster position in these files; they are listed as RB.
REC_POSITIONS = ["WR", "TE", "RB"]
RUSH_POSITIONS = ["RB"]
QB_POSITION = "QB"

# A quarterback is in the rushing model when his previous 4 games average at least this many
# designed rushes. Designed means a rush attempt that is not a scramble and not a kneel.
DESIGNED_RUSH_WINDOW = 4
DESIGNED_RUSH_MIN = 3.0

# Roster status that means he was on the active week. A player who played anyway is added
# from his stat line even if the roster status is something else.
ACTIVE_STATUS = "ACT"

NFLVERSE = LANDING / "nflverse"
OUT_DIR = REPO_ROOT / "data" / "yardage"
PLAYER_GAME_PATH = OUT_DIR / "player_game.parquet"
UNMATCHED_KALSHI_PATH = OUT_DIR / "unmatched_kalshi.csv"
UNMATCHED_DK_PATH = OUT_DIR / "unmatched_draftkings.csv"
REPORT_PATH = REPO_ROOT / "reports" / "yardage_step1_id_match.md"
FEATURE_PATH = OUT_DIR / "player_game_features.parquet"
FEATURE_REPORT_PATH = REPO_ROOT / "reports" / "yardage_step2_features.md"

# Hours before kickoff used when that game has no DraftKings snapshot.
DECISION_HOURS_BEFORE_KICKOFF = 26
# Archive forecasts have no issue clock. Seven days before kickoff is before every
# decision time these rules produce, and the file is a forecast, not a measurement.
WEATHER_LEAD_DAYS = 7

HALFLIFE_SHORT = 2
HALFLIFE_LONG = 5
SHRINK_CARRIES = 150
SHRINK_TARGETS = 80
INJURY_OUT = {"Out", "Doubtful"}

# Timestamps that must be strictly before decision_ts whenever they are present.
SOURCE_TIMESTAMPS = [
    "stat_kickoff",
    "team_stat_kickoff",
    "def_stat_kickoff",
    "depth_snapshot_utc",
    "injury_modified_utc",
    "weather_available_utc",
    "line_available_utc",
]

MODEL_VERSION = "dist-step2"
SEED = 0

STAT_RUSH = "rush"
STAT_REC = "rec"
FAMILY_TO_STAT = {"rush_yds": STAT_RUSH, "rec_yds": STAT_REC}
