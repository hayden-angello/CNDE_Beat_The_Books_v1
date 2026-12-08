# Yardage model step 1: player-game table and identity match

Built from local nflverse files, seasons 2015–2026.

## Player-game table

- Rows: 103,421
- Receiving: 78,717
- Rushing: 24,704
- Quarterback rushing rows (previous four games averaged at least 3 designed rushes): 700
- File: `data/yardage/player_game.parquet`

## Kalshi

| Group | Rows | Matched id | In the player-game table |
|---|---:|---:|---:|
| rec | 33264 | 99.9% | 98.5% |
| rush | 15835 | 99.7% | 73.3% |

A matched id can still be outside the table. Rushing scope is running backs, plus quarterbacks whose previous four games averaged at least 3 designed rushes. Receiving scope is wide receivers, tight ends, and running backs.

Unmatched yardage rows: 4,738 written to `data/yardage/unmatched_kalshi.csv`.

Out of scope by position and stat:

| Position | Stat | Markets |
|---|---|---:|
| QB | rush | 3884 |
| WR | rec | 352 |
| RB | rush | 163 |
| WR | rush | 145 |
| TE | rec | 76 |
| RB | rec | 47 |

Top unmatched names:

| Name | Stat | Reason | Markets |
|---|---|---|---:|
| Drake Maye | rush | out_of_scope | 167 |
| Caleb Williams | rush | out_of_scope | 145 |
| Bo Nix | rush | out_of_scope | 139 |
| Justin Herbert | rush | out_of_scope | 137 |
| Patrick Mahomes | rush | out_of_scope | 136 |
| Trevor Lawrence | rush | out_of_scope | 134 |
| Brock Purdy | rush | out_of_scope | 131 |
| Bryce Young | rush | out_of_scope | 123 |
| C.J. Stroud | rush | out_of_scope | 121 |
| Jayden Daniels | rush | out_of_scope | 119 |
| Jordan Love | rush | out_of_scope | 116 |
| Baker Mayfield | rush | out_of_scope | 115 |
| Cam Ward | rush | out_of_scope | 115 |
| Tyler Shough | rush | out_of_scope | 114 |
| Dak Prescott | rush | out_of_scope | 113 |
| Geno Smith | rush | out_of_scope | 111 |
| Daniel Jones | rush | out_of_scope | 109 |
| Lamar Jackson | rush | out_of_scope | 98 |
| Joe Burrow | rush | out_of_scope | 98 |
| J.J. McCarthy | rush | out_of_scope | 94 |
| Jacoby Brissett | rush | out_of_scope | 91 |
| Sam Darnold | rush | out_of_scope | 89 |
| Kirk Cousins | rush | out_of_scope | 79 |
| Matthew Stafford | rush | out_of_scope | 76 |
| Jared Goff | rush | out_of_scope | 72 |

## DraftKings

No Odds API snapshots under `/Users/nisshanth/Desktop/CNDE_Beat_The_Books_v1/landing/odds_api/props`. The name matcher is covered by a unit test. The live match rate waits on a props pull.

