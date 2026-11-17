"""The words that tie a post to an NFL team. One definition, used live by the stream and in batch by Silver."""
import re

# nflverse team code -> nickname pattern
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
TEAM_PATTERNS = {code: re.compile(rf"\b({pattern})\b", re.IGNORECASE) for code, pattern in TEAMS.items()}
# A cheap test on the raw line that skips the JSON parse for the great majority of posts. It
# over-matches on purpose ("bills" inside "billsmafia"); the whole-word rule is applied after parsing.
ANY_TEAM = re.compile("|".join(TEAMS.values()), re.IGNORECASE)


def teams_in(text: str) -> list:
    """Team codes whose nickname appears in the text as a whole word, any case."""
    return [code for code, pattern in TEAM_PATTERNS.items() if pattern.search(text)]
