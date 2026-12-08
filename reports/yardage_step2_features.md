# Yardage model step 2: pre-decision features

Rows: 103,421. With no DraftKings file on disk, every decision time is kickoff minus 26 hours.

Share of rows with a value:

| Feature | Filled |
|---|---:|
| share_ewma5 | 95.0% |
| vacated_share_same_pos | 100.0% |
| own_status | 100.0% |
| depth_rank | 93.6% |
| wind_mph | 80.2% |
| implied_team_total | 100.0% |
| pace_neutral_ewma | 97.8% |
| ypc_shrunk | 66.2% |
| ypt_shrunk | 91.0% |
| ep_yards_ewma5 | 92.9% |

Leakage check: every present source timestamp is strictly before the decision time.

The closing spread and total come from games.csv and are labeled `games_csv_close`. They have no quote clock, because this machine has no Tuesday or Saturday DraftKings snapshot.

