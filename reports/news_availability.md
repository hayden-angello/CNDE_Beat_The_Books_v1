# Player availability in the news before the snapshot price

Mentions of each yardage-market player's full name in English GDELT articles (`RAW.STREAM_GDELT_NFL`) published strictly before the earliest snapshot of that player's markets in that game. Made by `python -m evaluation.news_availability` from `sql/signals/news_player_availability.sql`, whose header states the name rule and each feature; the features are written to `data/signals/news_availability.parquet` for `evaluation/combiner.py`. No outcome is used here.

## Features

- `news_log_mentions_72h`: ln(1 + mentions of the player's full name in the 72 hours before the cutoff).
- `news_log_articles_72h`: ln(1 + distinct articles (URLs) with a mention in those 72 hours).
- `news_articles_vs_usual`: news_log_articles_72h minus ln(1 + the player's articles in the 28 days before those 72 hours, scaled to 72 hours); above 0 is more coverage than he usually gets.
- `news_doubt_share_72h`: Share of the 72-hour mentions whose window holds a doubt word; empty with no mention.
- `news_return_share_72h`: Share of the 72-hour mentions whose window holds a return word; empty with no mention.
- `news_doubt_share_vs_usual`: news_doubt_share_72h minus the doubt share over the 28 usual days; empty unless both windows have a mention.

Every rung of a player's ladders in one game has the same values. A player whose name is shared with another player rostered since 2024 has a row with every feature empty.

## Word lists

A window is the up-to-15 words around the mention's last name, lower-cased with punctuation and apostrophes removed; a word or phrase matches only as whole words.

- Doubt: `doubtful`, `questionable`, `limited`, `injury`, `injuries`, `injured`, `inactive`, `ruled`, `sidelined`, `ir`, `did not practice`, `didnt practice`, `dnp`, `day-to-day`, `week-to-week`, `concussion`, `hamstring`, `ankle`, `knee`, `sat out`, `sit out`, `sits out`, `sitting out`, `is out`, `be out`, `was out`, `remains out`, `out indefinitely`, `out for the season`
- Return: `return from`, `returns from`, `returned from`, `returning from`, `returns after`, `returned after`, `returns to practice`, `returned to practice`, `back at practice`, `back to practice`, `activated`, `cleared`, `full participant`, `fully participated`, `full practice`, `no injury designation`

## Coverage

| Family | Season | Markets | Ambiguous name | Mentioned in 72h | Not mentioned | Share mentioned |
|---|---|---|---|---|---|---|
| rec_yds | 2025 | 8,871 | 155 | 8,575 | 141 | 96.7% |
| rec_yds | 2026 | 20,638 | 243 | 19,771 | 624 | 95.8% |
| rush_yds | 2025 | 4,373 | 94 | 4,269 | 10 | 97.6% |
| rush_yds | 2026 | 9,947 | 55 | 9,771 | 121 | 98.2% |

## Players with no mention

5 players have no counted mention in any 31-day window before their games.

| Player | gsis_id | Markets | Reason |
|---|---|---|---|
| DeVonta Smith | 00-0036912 | 153 | name shared with another rostered player |
| Devin Neal | 00-0040202 | 38 | name shared with another rostered player |
| Justin Jefferson | 00-0036322 | 216 | name shared with another rostered player |
| Lamar Jackson | 00-0034796 | 101 | name shared with another rostered player |
| Michael Carter | 00-0036924 | 39 | name shared with another rostered player |

## Feature distributions by family

| Family | Feature | Markets with a value | Mean | 10th pct | Median | 90th pct |
|---|---|---|---|---|---|---|
| rec_yds | news_log_mentions_72h | 29,111 | 2.893 | 1.386 | 2.944 | 4.369 |
| rec_yds | news_log_articles_72h | 29,111 | 2.705 | 1.386 | 2.708 | 4.127 |
| rec_yds | news_articles_vs_usual | 29,111 | -0.480 | -1.405 | -0.486 | 0.438 |
| rec_yds | news_doubt_share_72h | 28,346 | 0.079 | 0.000 | 0.000 | 0.267 |
| rec_yds | news_return_share_72h | 28,346 | 0.009 | 0.000 | 0.000 | 0.006 |
| rec_yds | news_doubt_share_vs_usual | 28,346 | -0.012 | -0.175 | -0.010 | 0.140 |
| rush_yds | news_log_mentions_72h | 14,171 | 3.664 | 1.792 | 3.784 | 5.193 |
| rush_yds | news_log_articles_72h | 14,171 | 3.437 | 1.792 | 3.526 | 4.890 |
| rush_yds | news_articles_vs_usual | 14,171 | -0.304 | -1.209 | -0.347 | 0.706 |
| rush_yds | news_doubt_share_72h | 14,040 | 0.073 | 0.000 | 0.013 | 0.222 |
| rush_yds | news_return_share_72h | 14,040 | 0.009 | 0.000 | 0.000 | 0.013 |
| rush_yds | news_doubt_share_vs_usual | 14,040 | -0.015 | -0.166 | -0.010 | 0.102 |

## Name-match hand check

Windows from `reports/news_availability_handcheck.csv`, drawn from mentions inside a 72-hour window and read by hand.

- 40 random matched windows: 40 refer to the player; 3 of the 4 doubt hits among them are about his availability.
- 40 random windows with a doubt word: 40 refer to the player; 31 of the 40 doubt hits among them are about his availability.
