"""Where each NFL home game is played, so a forecast can be requested for that point.

One row covers the seasons a franchise played at that ground. Relocations are separate rows
(St. Louis, San Diego, Oakland, the Coliseum, SoFi). A neutral site is matched on the stadium
name from nflverse, because the home team's own ground is the wrong weather for a London game.
"""
from __future__ import annotations

# team, first season, last season, latitude, longitude
HOME_GROUNDS = [
    ("ARI", 2015, 2026, 33.5276, -112.2626),
    ("ATL", 2015, 2026, 33.7554, -84.4010),
    ("BAL", 2015, 2026, 39.2780, -76.6227),
    ("BUF", 2015, 2026, 42.7738, -78.7870),
    ("CAR", 2015, 2026, 35.2258, -80.8528),
    ("CHI", 2015, 2026, 41.8623, -87.6167),
    ("CIN", 2015, 2026, 39.0954, -84.5160),
    ("CLE", 2015, 2026, 41.5061, -81.6995),
    ("DAL", 2015, 2026, 32.7473, -97.0945),
    ("DEN", 2015, 2026, 39.7439, -105.0201),
    ("DET", 2015, 2026, 42.3400, -83.0456),
    ("GB", 2015, 2026, 44.5013, -88.0622),
    ("HOU", 2015, 2026, 29.6847, -95.4107),
    ("IND", 2015, 2026, 39.7601, -86.1639),
    ("JAX", 2015, 2026, 30.3239, -81.6373),
    ("KC", 2015, 2026, 39.0489, -94.4839),
    ("LAC", 2017, 2019, 33.8644, -118.2611),   # Carson
    ("LAC", 2020, 2026, 33.9534, -118.3390),   # SoFi
    ("LA", 2016, 2019, 34.0141, -118.2879),    # Coliseum
    ("LA", 2020, 2026, 33.9534, -118.3390),    # SoFi
    ("LV", 2020, 2026, 36.0908, -115.1833),
    ("MIA", 2015, 2026, 25.9580, -80.2389),
    ("MIN", 2015, 2015, 44.9765, -93.2248),    # TCF Bank, while U.S. Bank was built
    ("MIN", 2016, 2026, 44.9736, -93.2575),
    ("NE", 2015, 2026, 42.0909, -71.2643),
    ("NO", 2015, 2026, 29.9511, -90.0812),
    ("NYG", 2015, 2026, 40.8128, -74.0742),
    ("NYJ", 2015, 2026, 40.8128, -74.0742),
    ("OAK", 2015, 2019, 37.7516, -122.2005),
    ("PHI", 2015, 2026, 39.9008, -75.1675),
    ("PIT", 2015, 2026, 40.4468, -80.0158),
    ("SD", 2015, 2016, 32.7831, -117.1196),
    ("SEA", 2015, 2026, 47.5952, -122.3316),
    ("SF", 2015, 2026, 37.4032, -121.9698),
    ("STL", 2015, 2015, 38.6328, -90.1885),
    ("TB", 2015, 2026, 27.9759, -82.5033),
    ("TEN", 2015, 2026, 36.1665, -86.7713),
    ("WAS", 2015, 2026, 38.9076, -76.8644),
]

# substring of the nflverse stadium name -> (latitude, longitude). Checked before the home ground.
NEUTRAL = (
    ("wembley", 51.5560, -0.2796),
    ("tottenham", 51.6043, -0.0664),
    ("twickenham", 51.4559, -0.3415),
    ("azteca", 19.3029, -99.1505),
    ("allianz", 48.2188, 11.6247),
    ("deutsche bank", 50.0686, 8.6454),
    ("corinthians", -23.5456, -46.4742),
    ("neo quimica", -23.5456, -46.4742),
    ("hall of fame", 40.8197, -81.3985),
)


def coordinates(team: str, season: int, stadium: str | None = None) -> tuple[float, float] | None:
    """The point to request a forecast for, or None when the ground is not in the table."""
    name = stadium.lower() if isinstance(stadium, str) else ""
    for needle, lat, lon in NEUTRAL:
        if needle in name:
            return lat, lon
    for franchise, first, last, lat, lon in HOME_GROUNDS:
        if franchise == team and first <= int(season) <= last:
            return lat, lon
    return None
