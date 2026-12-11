# Does anything add to Kalshi's price?

41,350 liquid markets from 414 games scored in 31 weeks (2025 week 5 to 2026 week 13); the first 4 weeks only train. Each variant is a logistic regression on the logit of Kalshi's last pre-kickoff mid plus family indicators, refit every week on strictly earlier weeks. Bands are ten-cent YES-price bands per family; L2 strength C = 1.0, not tuned. Signals found: bluesky_buzz (86 of 41,476 markets matched), news_availability (40,536 of 41,476 markets matched), news_text (38,876 of 41,476 markets matched), news_vectors (38,876 of 41,476 markets matched), order_flow (36,362 of 41,476 markets matched), polymarket (936 of 41,476 markets matched), team_news (940 of 41,476 markets matched).

Brier score: lower is better. Changes carry a 95% interval from resampling whole games; a group is kept only when the interval lies entirely below zero.

## Brier score

| Market | Variant | Markets | Games | Kalshi | Variant | Minus Kalshi | Kept | Extends | Minus what it extends | Kept |
|---|---|---|---|---|---|---|---|---|---|---|
| All | price | 41,350 | 414 | 0.1738 | 0.1740 | +0.0002 (-0.0000 to +0.0004) | no |  |  |  |
| All | price + bands | 41,350 | 414 | 0.1738 | 0.1743 | +0.0005 (+0.0002 to +0.0008) | no | price | +0.0003 (+0.0002 to +0.0005) | no |
| All | price + model | 41,350 | 414 | 0.1738 | 0.1742 | +0.0004 (+0.0001 to +0.0007) | no | price | +0.0002 (+0.0000 to +0.0004) | no |
| All | price + bands + model | 41,350 | 414 | 0.1738 | 0.1746 | +0.0008 (+0.0004 to +0.0011) | no | price + bands | +0.0002 (+0.0001 to +0.0004) | no |
| All | price + bluesky_buzz | 41,350 | 414 | 0.1738 | 0.1742 | +0.0003 (+0.0000 to +0.0007) | no | price | +0.0001 (-0.0001 to +0.0003) | no |
| All | price + bands + model + bluesky_buzz | 41,350 | 414 | 0.1738 | 0.1747 | +0.0009 (+0.0005 to +0.0013) | no | price + bands + model | +0.0001 (-0.0001 to +0.0004) | no |
| All | price + news_availability | 41,350 | 414 | 0.1738 | 0.1749 | +0.0011 (+0.0004 to +0.0019) | no | price | +0.0009 (+0.0003 to +0.0016) | no |
| All | price + bands + model + news_availability | 41,350 | 414 | 0.1738 | 0.1754 | +0.0015 (+0.0008 to +0.0024) | no | price + bands + model | +0.0008 (+0.0001 to +0.0015) | no |
| All | price + news_text | 41,350 | 414 | 0.1738 | 0.1747 | +0.0009 (+0.0004 to +0.0015) | no | price | +0.0007 (+0.0002 to +0.0011) | no |
| All | price + bands + model + news_text | 41,350 | 414 | 0.1738 | 0.1753 | +0.0015 (+0.0008 to +0.0022) | no | price + bands + model | +0.0007 (+0.0003 to +0.0011) | no |
| All | price + news_vectors | 41,350 | 414 | 0.1738 | 0.1745 | +0.0007 (+0.0002 to +0.0012) | no | price | +0.0005 (+0.0001 to +0.0010) | no |
| All | price + bands + model + news_vectors | 41,350 | 414 | 0.1738 | 0.1751 | +0.0012 (+0.0006 to +0.0019) | no | price + bands + model | +0.0005 (+0.0001 to +0.0009) | no |
| All | price + order_flow | 41,350 | 414 | 0.1738 | 0.1744 | +0.0006 (+0.0001 to +0.0011) | no | price | +0.0004 (-0.0000 to +0.0008) | no |
| All | price + bands + model + order_flow | 41,350 | 414 | 0.1738 | 0.1750 | +0.0012 (+0.0006 to +0.0019) | no | price + bands + model | +0.0005 (+0.0000 to +0.0009) | no |
| All | price + polymarket | 41,350 | 414 | 0.1738 | 0.1740 | +0.0002 (+0.0000 to +0.0005) | no | price | +0.0000 (-0.0000 to +0.0000) | no |
| All | price + bands + model + polymarket | 41,350 | 414 | 0.1738 | 0.1746 | +0.0008 (+0.0004 to +0.0011) | no | price + bands + model | +0.0000 (-0.0000 to +0.0000) | no |
| All | price + team_news | 41,350 | 414 | 0.1738 | 0.1741 | +0.0003 (+0.0001 to +0.0006) | no | price | +0.0001 (+0.0000 to +0.0002) | no |
| All | price + bands + model + team_news | 41,350 | 414 | 0.1738 | 0.1747 | +0.0009 (+0.0005 to +0.0012) | no | price + bands + model | +0.0001 (+0.0000 to +0.0002) | no |
| Receiving yards | price | 27,099 | 390 | 0.1735 | 0.1737 | +0.0001 (-0.0001 to +0.0003) | no |  |  |  |
| Receiving yards | price + bands | 27,099 | 390 | 0.1735 | 0.1738 | +0.0003 (+0.0000 to +0.0006) | no | price | +0.0002 (-0.0000 to +0.0004) | no |
| Receiving yards | price + model | 27,099 | 390 | 0.1735 | 0.1739 | +0.0003 (+0.0001 to +0.0006) | no | price | +0.0002 (+0.0000 to +0.0004) | no |
| Receiving yards | price + bands + model | 27,099 | 390 | 0.1735 | 0.1741 | +0.0005 (+0.0002 to +0.0009) | no | price + bands | +0.0002 (+0.0000 to +0.0005) | no |
| Receiving yards | price + bluesky_buzz | 27,099 | 390 | 0.1735 | 0.1737 | +0.0001 (-0.0001 to +0.0003) | no | price | -0.0000 (-0.0000 to +0.0000) | no |
| Receiving yards | price + bands + model + bluesky_buzz | 27,099 | 390 | 0.1735 | 0.1741 | +0.0005 (+0.0002 to +0.0009) | no | price + bands + model | -0.0000 (-0.0000 to +0.0000) | no |
| Receiving yards | price + news_availability | 27,099 | 390 | 0.1735 | 0.1750 | +0.0015 (+0.0006 to +0.0024) | no | price | +0.0013 (+0.0005 to +0.0022) | no |
| Receiving yards | price + bands + model + news_availability | 27,099 | 390 | 0.1735 | 0.1752 | +0.0017 (+0.0008 to +0.0027) | no | price + bands + model | +0.0011 (+0.0003 to +0.0020) | no |
| Receiving yards | price + news_text | 27,099 | 390 | 0.1735 | 0.1742 | +0.0007 (+0.0002 to +0.0013) | no | price | +0.0006 (+0.0002 to +0.0010) | no |
| Receiving yards | price + bands + model + news_text | 27,099 | 390 | 0.1735 | 0.1746 | +0.0011 (+0.0005 to +0.0018) | no | price + bands + model | +0.0006 (+0.0002 to +0.0010) | no |
| Receiving yards | price + news_vectors | 27,099 | 390 | 0.1735 | 0.1744 | +0.0009 (+0.0004 to +0.0015) | no | price | +0.0008 (+0.0003 to +0.0013) | no |
| Receiving yards | price + bands + model + news_vectors | 27,099 | 390 | 0.1735 | 0.1748 | +0.0013 (+0.0006 to +0.0021) | no | price + bands + model | +0.0007 (+0.0003 to +0.0013) | no |
| Receiving yards | price + order_flow | 27,099 | 390 | 0.1735 | 0.1743 | +0.0008 (+0.0002 to +0.0015) | no | price | +0.0007 (+0.0001 to +0.0013) | no |
| Receiving yards | price + bands + model + order_flow | 27,099 | 390 | 0.1735 | 0.1748 | +0.0013 (+0.0006 to +0.0021) | no | price + bands + model | +0.0008 (+0.0002 to +0.0014) | no |
| Receiving yards | price + polymarket | 27,099 | 390 | 0.1735 | 0.1737 | +0.0001 (-0.0001 to +0.0003) | no | price | -0.0000 (-0.0000 to +0.0000) | no |
| Receiving yards | price + bands + model + polymarket | 27,099 | 390 | 0.1735 | 0.1740 | +0.0005 (+0.0002 to +0.0009) | no | price + bands + model | -0.0000 (-0.0000 to -0.0000) | yes |
| Receiving yards | price + team_news | 27,099 | 390 | 0.1735 | 0.1737 | +0.0001 (-0.0001 to +0.0004) | no | price | +0.0000 (+0.0000 to +0.0000) | no |
| Receiving yards | price + bands + model + team_news | 27,099 | 390 | 0.1735 | 0.1741 | +0.0005 (+0.0002 to +0.0009) | no | price + bands + model | -0.0000 (-0.0000 to +0.0000) | no |
| Rushing yards | price | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0002 to +0.0007) | no |  |  |  |
| Rushing yards | price + bands | 13,437 | 384 | 0.1719 | 0.1727 | +0.0008 (+0.0002 to +0.0014) | no | price | +0.0005 (+0.0003 to +0.0007) | no |
| Rushing yards | price + model | 13,437 | 384 | 0.1719 | 0.1724 | +0.0005 (-0.0001 to +0.0011) | no | price | +0.0003 (-0.0001 to +0.0006) | no |
| Rushing yards | price + bands + model | 13,437 | 384 | 0.1719 | 0.1730 | +0.0010 (+0.0004 to +0.0017) | no | price + bands | +0.0003 (-0.0000 to +0.0006) | no |
| Rushing yards | price + bluesky_buzz | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0002 to +0.0007) | no | price | -0.0000 (-0.0000 to +0.0000) | no |
| Rushing yards | price + bands + model + bluesky_buzz | 13,437 | 384 | 0.1719 | 0.1729 | +0.0010 (+0.0004 to +0.0017) | no | price + bands + model | -0.0000 (-0.0000 to -0.0000) | no |
| Rushing yards | price + news_availability | 13,437 | 384 | 0.1719 | 0.1723 | +0.0004 (-0.0008 to +0.0016) | no | price | +0.0002 (-0.0009 to +0.0013) | no |
| Rushing yards | price + bands + model + news_availability | 13,437 | 384 | 0.1719 | 0.1731 | +0.0012 (-0.0001 to +0.0025) | no | price + bands + model | +0.0001 (-0.0010 to +0.0012) | no |
| Rushing yards | price + news_text | 13,437 | 384 | 0.1719 | 0.1731 | +0.0012 (+0.0000 to +0.0024) | no | price | +0.0009 (-0.0001 to +0.0020) | no |
| Rushing yards | price + bands + model + news_text | 13,437 | 384 | 0.1719 | 0.1740 | +0.0021 (+0.0008 to +0.0034) | no | price + bands + model | +0.0010 (-0.0000 to +0.0021) | no |
| Rushing yards | price + news_vectors | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0005 to +0.0011) | no | price | +0.0000 (-0.0007 to +0.0007) | no |
| Rushing yards | price + bands + model + news_vectors | 13,437 | 384 | 0.1719 | 0.1730 | +0.0010 (+0.0002 to +0.0020) | no | price + bands + model | +0.0000 (-0.0007 to +0.0007) | no |
| Rushing yards | price + order_flow | 13,437 | 384 | 0.1719 | 0.1720 | +0.0001 (-0.0006 to +0.0009) | no | price | -0.0001 (-0.0009 to +0.0007) | no |
| Rushing yards | price + bands + model + order_flow | 13,437 | 384 | 0.1719 | 0.1729 | +0.0010 (+0.0001 to +0.0020) | no | price + bands + model | -0.0001 (-0.0008 to +0.0007) | no |
| Rushing yards | price + polymarket | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0002 to +0.0008) | no | price | +0.0000 (+0.0000 to +0.0000) | no |
| Rushing yards | price + bands + model + polymarket | 13,437 | 384 | 0.1719 | 0.1730 | +0.0010 (+0.0004 to +0.0017) | no | price + bands + model | -0.0000 (-0.0000 to +0.0000) | no |
| Rushing yards | price + team_news | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0002 to +0.0008) | no | price | +0.0000 (-0.0000 to +0.0000) | no |
| Rushing yards | price + bands + model + team_news | 13,437 | 384 | 0.1719 | 0.1730 | +0.0010 (+0.0004 to +0.0017) | no | price + bands + model | -0.0000 (-0.0000 to +0.0000) | no |
| Game winner | price | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0001 to +0.0044) | no |  |  |  |
| Game winner | price + bands | 814 | 407 | 0.2150 | 0.2190 | +0.0040 (+0.0008 to +0.0071) | no | price | +0.0019 (-0.0011 to +0.0048) | no |
| Game winner | price + model | 814 | 407 | 0.2150 | 0.2169 | +0.0019 (-0.0005 to +0.0043) | no | price | -0.0002 (-0.0009 to +0.0005) | no |
| Game winner | price + bands + model | 814 | 407 | 0.2150 | 0.2185 | +0.0035 (+0.0003 to +0.0068) | no | price + bands | -0.0005 (-0.0013 to +0.0003) | no |
| Game winner | price + bluesky_buzz | 814 | 407 | 0.2150 | 0.2241 | +0.0091 (-0.0016 to +0.0201) | no | price | +0.0071 (-0.0032 to +0.0176) | no |
| Game winner | price + bands + model + bluesky_buzz | 814 | 407 | 0.2150 | 0.2261 | +0.0111 (+0.0003 to +0.0222) | no | price + bands + model | +0.0076 (-0.0026 to +0.0184) | no |
| Game winner | price + news_availability | 814 | 407 | 0.2150 | 0.2169 | +0.0019 (-0.0002 to +0.0042) | no | price | -0.0001 (-0.0003 to +0.0001) | no |
| Game winner | price + bands + model + news_availability | 814 | 407 | 0.2150 | 0.2182 | +0.0032 (-0.0001 to +0.0065) | no | price + bands + model | -0.0003 (-0.0008 to +0.0001) | no |
| Game winner | price + news_text | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0001 to +0.0043) | no | price | -0.0000 (-0.0001 to +0.0001) | no |
| Game winner | price + bands + model + news_text | 814 | 407 | 0.2150 | 0.2183 | +0.0033 (+0.0001 to +0.0066) | no | price + bands + model | -0.0002 (-0.0006 to +0.0002) | no |
| Game winner | price + news_vectors | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0001 to +0.0044) | no | price | +0.0000 (-0.0001 to +0.0001) | no |
| Game winner | price + bands + model + news_vectors | 814 | 407 | 0.2150 | 0.2183 | +0.0033 (+0.0001 to +0.0066) | no | price + bands + model | -0.0002 (-0.0006 to +0.0002) | no |
| Game winner | price + order_flow | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0006 to +0.0048) | no | price | +0.0001 (-0.0020 to +0.0021) | no |
| Game winner | price + bands + model + order_flow | 814 | 407 | 0.2150 | 0.2181 | +0.0031 (-0.0008 to +0.0067) | no | price + bands + model | -0.0004 (-0.0025 to +0.0018) | no |
| Game winner | price + polymarket | 814 | 407 | 0.2150 | 0.2178 | +0.0028 (+0.0004 to +0.0054) | no | price | +0.0008 (-0.0004 to +0.0019) | no |
| Game winner | price + bands + model + polymarket | 814 | 407 | 0.2150 | 0.2193 | +0.0043 (+0.0009 to +0.0077) | no | price + bands + model | +0.0008 (-0.0005 to +0.0021) | no |
| Game winner | price + team_news | 814 | 407 | 0.2150 | 0.2217 | +0.0067 (+0.0012 to +0.0124) | no | price | +0.0046 (-0.0003 to +0.0095) | no |
| Game winner | price + bands + model + team_news | 814 | 407 | 0.2150 | 0.2237 | +0.0087 (+0.0032 to +0.0147) | no | price + bands + model | +0.0052 (+0.0002 to +0.0103) | no |

## Simulated bets

A bet is placed when the variant's edge after the spread and Kalshi's taker fee is at least the threshold, at the quoted bid or ask: 100 contracts, one bet per player ladder. ROI is profit over money staked.

| Variant | Market | Min. edge | Bets | ROI | 95% interval | Win rate |
|---|---|---|---|---|---|---|
| price | Receiving yards | 0.03 | 77 | -26.7% | -51.2% to -5.9% | 27.3% |
| price | Rushing yards | 0.03 | 90 | -12.8% | -41.5% to +19.4% | 31.1% |
| price | Game winner | 0.03 | 33 | -49.1% | -84.1% to -5.3% | 27.3% |
| price | All | 0.03 | 200 | -26.0% | -43.5% to -6.4% | 29.0% |
| price | Receiving yards | 0.05 | 45 | -15.8% | -41.6% to +6.7% | 40.0% |
| price | Rushing yards | 0.05 | 48 | -19.1% | -58.1% to +25.7% | 31.2% |
| price | Game winner | 0.05 | 16 | -60.2% | -100.0% to -14.9% | 25.0% |
| price | All | 0.05 | 109 | -26.0% | -47.6% to -1.1% | 33.9% |
| price + bands | Receiving yards | 0.03 | 561 | -4.4% | -11.5% to +2.7% | 45.8% |
| price + bands | Rushing yards | 0.03 | 306 | -16.5% | -33.1% to +0.8% | 21.9% |
| price + bands | Game winner | 0.03 | 126 | -27.4% | -50.4% to -5.4% | 35.7% |
| price + bands | All | 0.03 | 993 | -10.3% | -16.9% to -3.6% | 37.2% |
| price + bands | Receiving yards | 0.05 | 306 | +1.5% | -7.9% to +11.1% | 51.6% |
| price + bands | Rushing yards | 0.05 | 158 | -18.2% | -38.8% to +3.8% | 25.3% |
| price + bands | Game winner | 0.05 | 40 | -46.5% | -75.6% to -14.8% | 30.0% |
| price + bands | All | 0.05 | 504 | -7.5% | -16.7% to +2.1% | 41.7% |
| price + model | Receiving yards | 0.03 | 153 | -24.8% | -42.9% to -8.3% | 27.5% |
| price + model | Rushing yards | 0.03 | 100 | -22.0% | -49.7% to +8.1% | 26.0% |
| price + model | Game winner | 0.03 | 45 | -45.9% | -82.4% to -0.4% | 24.4% |
| price + model | All | 0.03 | 298 | -27.9% | -42.5% to -12.6% | 26.5% |
| price + model | Receiving yards | 0.05 | 95 | -13.9% | -36.5% to +9.1% | 33.7% |
| price + model | Rushing yards | 0.05 | 65 | -21.0% | -55.9% to +18.4% | 29.2% |
| price + model | Game winner | 0.05 | 20 | -46.0% | -86.7% to +12.7% | 30.0% |
| price + model | All | 0.05 | 180 | -21.2% | -40.3% to -1.0% | 31.7% |
| price + bands + model | Receiving yards | 0.03 | 562 | -8.3% | -14.9% to -0.9% | 44.8% |
| price + bands + model | Rushing yards | 0.03 | 401 | -17.1% | -31.6% to -2.7% | 24.9% |
| price + bands + model | Game winner | 0.03 | 138 | -23.0% | -45.2% to -1.1% | 37.7% |
| price + bands + model | All | 0.03 | 1,101 | -12.7% | -19.2% to -6.2% | 36.7% |
| price + bands + model | Receiving yards | 0.05 | 314 | -5.5% | -14.0% to +3.8% | 47.8% |
| price + bands + model | Rushing yards | 0.05 | 161 | -15.4% | -37.2% to +8.1% | 25.5% |
| price + bands + model | Game winner | 0.05 | 33 | -44.0% | -79.4% to -5.2% | 30.3% |
| price + bands + model | All | 0.05 | 508 | -10.7% | -19.8% to -1.9% | 39.6% |
| price + bluesky_buzz | Receiving yards | 0.03 | 77 | -26.7% | -51.2% to -5.9% | 27.3% |
| price + bluesky_buzz | Rushing yards | 0.03 | 90 | -12.8% | -41.5% to +19.4% | 31.1% |
| price + bluesky_buzz | Game winner | 0.03 | 111 | -9.2% | -32.2% to +14.4% | 44.1% |
| price + bluesky_buzz | All | 0.03 | 278 | -14.5% | -29.9% to +1.8% | 35.2% |
| price + bluesky_buzz | Receiving yards | 0.05 | 45 | -15.8% | -41.6% to +6.7% | 40.0% |
| price + bluesky_buzz | Rushing yards | 0.05 | 48 | -19.1% | -58.1% to +25.7% | 31.2% |
| price + bluesky_buzz | Game winner | 0.05 | 87 | -1.5% | -29.5% to +28.2% | 48.3% |
| price + bluesky_buzz | All | 0.05 | 180 | -9.2% | -27.5% to +11.5% | 41.7% |
| price + bands + model + bluesky_buzz | Receiving yards | 0.03 | 566 | -7.5% | -14.2% to -0.5% | 44.9% |
| price + bands + model + bluesky_buzz | Rushing yards | 0.03 | 399 | -17.3% | -31.4% to -1.6% | 24.6% |
| price + bands + model + bluesky_buzz | Game winner | 0.03 | 211 | -10.7% | -28.7% to +7.4% | 42.6% |
| price + bands + model + bluesky_buzz | All | 0.03 | 1,176 | -10.5% | -16.6% to -4.2% | 37.6% |
| price + bands + model + bluesky_buzz | Receiving yards | 0.05 | 315 | -6.1% | -14.7% to +2.4% | 47.6% |
| price + bands + model + bluesky_buzz | Rushing yards | 0.05 | 162 | -16.2% | -38.4% to +8.6% | 25.3% |
| price + bands + model + bluesky_buzz | Game winner | 0.05 | 100 | -1.3% | -27.1% to +26.4% | 49.0% |
| price + bands + model + bluesky_buzz | All | 0.05 | 577 | -7.1% | -16.0% to +2.2% | 41.6% |
| price + news_availability | Receiving yards | 0.03 | 637 | +0.7% | -8.5% to +10.0% | 37.8% |
| price + news_availability | Rushing yards | 0.03 | 328 | +12.0% | -3.4% to +27.3% | 40.2% |
| price + news_availability | Game winner | 0.03 | 32 | -53.9% | -89.2% to -13.3% | 25.0% |
| price + news_availability | All | 0.03 | 997 | +1.7% | -6.3% to +9.4% | 38.2% |
| price + news_availability | Receiving yards | 0.05 | 348 | +0.8% | -10.8% to +13.0% | 38.8% |
| price + news_availability | Rushing yards | 0.05 | 154 | +24.1% | +3.0% to +45.7% | 47.4% |
| price + news_availability | Game winner | 0.05 | 16 | -60.2% | -100.0% to -14.9% | 25.0% |
| price + news_availability | All | 0.05 | 518 | +4.5% | -6.1% to +15.2% | 40.9% |
| price + bands + model + news_availability | Receiving yards | 0.03 | 1,344 | -3.9% | -9.0% to +1.5% | 38.6% |
| price + bands + model + news_availability | Rushing yards | 0.03 | 707 | +4.0% | -5.5% to +13.7% | 37.2% |
| price + bands + model + news_availability | Game winner | 0.03 | 139 | -17.4% | -38.2% to +3.7% | 41.7% |
| price + bands + model + news_availability | All | 0.03 | 2,190 | -2.7% | -7.0% to +1.9% | 38.4% |
| price + bands + model + news_availability | Receiving yards | 0.05 | 615 | -0.4% | -8.1% to +7.5% | 43.9% |
| price + bands + model + news_availability | Rushing yards | 0.05 | 337 | +2.9% | -10.3% to +16.6% | 35.6% |
| price + bands + model + news_availability | Game winner | 0.05 | 30 | -41.0% | -76.1% to -4.0% | 36.7% |
| price + bands + model + news_availability | All | 0.05 | 982 | -1.3% | -7.9% to +5.7% | 40.8% |
| price + news_text | Receiving yards | 0.03 | 245 | -14.7% | -28.2% to -1.0% | 33.5% |
| price + news_text | Rushing yards | 0.03 | 141 | +2.4% | -19.5% to +26.9% | 39.0% |
| price + news_text | Game winner | 0.03 | 33 | -49.1% | -84.1% to -5.3% | 27.3% |
| price + news_text | All | 0.03 | 419 | -12.8% | -25.0% to -0.6% | 34.8% |
| price + news_text | Receiving yards | 0.05 | 123 | -21.0% | -41.4% to -0.8% | 31.7% |
| price + news_text | Rushing yards | 0.05 | 98 | -6.3% | -31.7% to +21.9% | 35.7% |
| price + news_text | Game winner | 0.05 | 16 | -60.2% | -100.0% to -14.9% | 25.0% |
| price + news_text | All | 0.05 | 237 | -19.4% | -35.4% to -3.1% | 32.9% |
| price + bands + model + news_text | Receiving yards | 0.03 | 720 | -7.6% | -14.0% to -1.4% | 44.6% |
| price + bands + model + news_text | Rushing yards | 0.03 | 472 | -7.0% | -19.9% to +7.2% | 29.9% |
| price + bands + model + news_text | Game winner | 0.03 | 130 | -19.7% | -41.3% to +2.9% | 40.0% |
| price + bands + model + news_text | All | 0.03 | 1,322 | -8.8% | -14.8% to -2.7% | 38.9% |
| price + bands + model + news_text | Receiving yards | 0.05 | 409 | -7.8% | -16.1% to +1.1% | 46.2% |
| price + bands + model + news_text | Rushing yards | 0.05 | 215 | -2.1% | -20.7% to +16.7% | 32.6% |
| price + bands + model + news_text | Game winner | 0.05 | 34 | -40.8% | -77.5% to -0.5% | 32.4% |
| price + bands + model + news_text | All | 0.05 | 658 | -8.5% | -16.8% to +0.4% | 41.0% |
| price + news_vectors | Receiving yards | 0.03 | 308 | -21.8% | -34.4% to -9.2% | 30.5% |
| price + news_vectors | Rushing yards | 0.03 | 141 | +15.2% | -5.5% to +37.6% | 43.3% |
| price + news_vectors | Game winner | 0.03 | 33 | -49.1% | -84.1% to -5.3% | 27.3% |
| price + news_vectors | All | 0.03 | 482 | -14.0% | -24.5% to -2.6% | 34.0% |
| price + news_vectors | Receiving yards | 0.05 | 172 | -24.3% | -40.6% to -8.5% | 30.8% |
| price + news_vectors | Rushing yards | 0.05 | 91 | +11.8% | -14.8% to +38.1% | 42.9% |
| price + news_vectors | Game winner | 0.05 | 16 | -60.2% | -100.0% to -14.9% | 25.0% |
| price + news_vectors | All | 0.05 | 279 | -16.5% | -30.1% to -3.0% | 34.4% |
| price + bands + model + news_vectors | Receiving yards | 0.03 | 781 | -8.1% | -14.6% to -1.6% | 44.2% |
| price + bands + model + news_vectors | Rushing yards | 0.03 | 446 | -8.3% | -21.0% to +3.9% | 28.9% |
| price + bands + model + news_vectors | Game winner | 0.03 | 136 | -16.4% | -38.1% to +6.3% | 41.9% |
| price + bands + model + news_vectors | All | 0.03 | 1,363 | -9.1% | -14.8% to -3.5% | 39.0% |
| price + bands + model + news_vectors | Receiving yards | 0.05 | 455 | -8.2% | -16.5% to +0.1% | 47.0% |
| price + bands + model + news_vectors | Rushing yards | 0.05 | 207 | +8.6% | -9.9% to +26.2% | 35.3% |
| price + bands + model + news_vectors | Game winner | 0.05 | 42 | -43.0% | -73.1% to -8.8% | 30.9% |
| price + bands + model + news_vectors | All | 0.05 | 704 | -7.1% | -14.8% to +0.9% | 42.6% |
| price + order_flow | Receiving yards | 0.03 | 988 | -3.5% | -11.0% to +3.9% | 36.6% |
| price + order_flow | Rushing yards | 0.03 | 455 | +3.2% | -8.1% to +14.8% | 37.1% |
| price + order_flow | Game winner | 0.03 | 67 | -11.6% | -39.4% to +20.2% | 38.8% |
| price + order_flow | All | 0.03 | 1,510 | -2.0% | -8.6% to +4.4% | 36.9% |
| price + order_flow | Receiving yards | 0.05 | 619 | -6.0% | -15.7% to +4.0% | 38.0% |
| price + order_flow | Rushing yards | 0.05 | 309 | +1.9% | -11.0% to +14.7% | 38.8% |
| price + order_flow | Game winner | 0.05 | 37 | -26.8% | -56.0% to +8.8% | 37.8% |
| price + order_flow | All | 0.05 | 965 | -4.6% | -11.8% to +2.9% | 38.2% |
| price + bands + model + order_flow | Receiving yards | 0.03 | 1,439 | -5.1% | -10.9% to +1.2% | 37.2% |
| price + bands + model + order_flow | Rushing yards | 0.03 | 722 | -2.6% | -12.3% to +7.0% | 34.1% |
| price + bands + model + order_flow | Game winner | 0.03 | 146 | -14.4% | -32.6% to +3.4% | 43.1% |
| price + bands + model + order_flow | All | 0.03 | 2,307 | -5.1% | -10.1% to -0.4% | 36.6% |
| price + bands + model + order_flow | Receiving yards | 0.05 | 806 | -4.6% | -13.0% to +3.2% | 39.1% |
| price + bands + model + order_flow | Rushing yards | 0.05 | 428 | -0.7% | -13.2% to +11.7% | 33.6% |
| price + bands + model + order_flow | Game winner | 0.05 | 61 | -25.9% | -50.5% to -0.7% | 41.0% |
| price + bands + model + order_flow | All | 0.05 | 1,295 | -4.9% | -11.5% to +1.7% | 37.4% |
| price + polymarket | Receiving yards | 0.03 | 75 | -25.9% | -50.5% to -4.9% | 28.0% |
| price + polymarket | Rushing yards | 0.03 | 90 | -13.3% | -41.8% to +18.2% | 31.1% |
| price + polymarket | Game winner | 0.03 | 56 | -26.2% | -60.0% to +13.8% | 32.1% |
| price + polymarket | All | 0.03 | 221 | -21.2% | -38.8% to -2.9% | 30.3% |
| price + polymarket | Receiving yards | 0.05 | 45 | -15.8% | -41.6% to +6.7% | 40.0% |
| price + polymarket | Rushing yards | 0.05 | 36 | -27.9% | -71.7% to +16.3% | 30.6% |
| price + polymarket | Game winner | 0.05 | 24 | -54.6% | -91.4% to -15.9% | 25.0% |
| price + polymarket | All | 0.05 | 105 | -29.8% | -51.8% to -8.6% | 33.3% |
| price + bands + model + polymarket | Receiving yards | 0.03 | 569 | -7.1% | -13.5% to -0.2% | 45.0% |
| price + bands + model + polymarket | Rushing yards | 0.03 | 401 | -19.3% | -33.4% to -4.7% | 24.4% |
| price + bands + model + polymarket | Game winner | 0.03 | 162 | -17.0% | -35.6% to +2.3% | 42.0% |
| price + bands + model + polymarket | All | 0.03 | 1,132 | -11.9% | -18.1% to -5.5% | 37.3% |
| price + bands + model + polymarket | Receiving yards | 0.05 | 314 | -5.3% | -14.1% to +3.9% | 48.1% |
| price + bands + model + polymarket | Rushing yards | 0.05 | 164 | -13.4% | -35.3% to +10.3% | 26.2% |
| price + bands + model + polymarket | Game winner | 0.05 | 61 | -20.9% | -49.6% to +9.8% | 42.6% |
| price + bands + model + polymarket | All | 0.05 | 539 | -9.1% | -17.3% to -0.3% | 40.8% |
| price + team_news | Receiving yards | 0.03 | 89 | -26.1% | -49.7% to -6.4% | 25.8% |
| price + team_news | Rushing yards | 0.03 | 95 | -8.4% | -39.3% to +24.5% | 31.6% |
| price + team_news | Game winner | 0.03 | 278 | -21.4% | -38.3% to -4.4% | 34.2% |
| price + team_news | All | 0.03 | 462 | -19.9% | -32.5% to -7.1% | 32.0% |
| price + team_news | Receiving yards | 0.05 | 46 | -13.2% | -38.2% to +7.3% | 39.1% |
| price + team_news | Rushing yards | 0.05 | 36 | -24.9% | -71.1% to +20.9% | 30.6% |
| price + team_news | Game winner | 0.05 | 179 | -21.0% | -43.4% to +1.2% | 34.6% |
| price + team_news | All | 0.05 | 261 | -20.1% | -37.1% to -3.8% | 34.9% |
| price + bands + model + team_news | Receiving yards | 0.03 | 574 | -7.7% | -14.3% to -0.9% | 44.6% |
| price + bands + model + team_news | Rushing yards | 0.03 | 397 | -19.0% | -33.2% to -4.0% | 24.4% |
| price + bands + model + team_news | Game winner | 0.03 | 292 | -16.4% | -31.7% to -0.3% | 41.1% |
| price + bands + model + team_news | All | 0.03 | 1,263 | -12.5% | -18.5% to -6.3% | 37.5% |
| price + bands + model + team_news | Receiving yards | 0.05 | 323 | -4.9% | -13.6% to +3.9% | 48.6% |
| price + bands + model + team_news | Rushing yards | 0.05 | 164 | -15.5% | -38.1% to +8.8% | 25.6% |
| price + bands + model + team_news | Game winner | 0.05 | 177 | -29.3% | -48.8% to -10.3% | 35.0% |
| price + bands + model + team_news | All | 0.05 | 664 | -13.7% | -21.9% to -5.9% | 39.3% |

## Findings

- price: Brier 0.1740 against Kalshi's 0.1738, no clear difference from the price +0.0002 (-0.0000 to +0.0004); it beats the price in no single family; at a 0.05 edge its 109 bets returned -26.0% after fees (-47.6% to -1.1%).
- price + bands: Brier 0.1743 against Kalshi's 0.1738, worse than the price +0.0005 (+0.0002 to +0.0008); adding bands to price hurts +0.0003 (+0.0002 to +0.0005); it beats the price in no single family; at a 0.05 edge its 504 bets returned -7.5% after fees (-16.7% to +2.1%, which includes zero).
- price + model: Brier 0.1742 against Kalshi's 0.1738, worse than the price +0.0004 (+0.0001 to +0.0007); adding model to price hurts +0.0002 (+0.0000 to +0.0004); it beats the price in no single family; at a 0.05 edge its 180 bets returned -21.2% after fees (-40.3% to -1.0%).
- price + bands + model: Brier 0.1746 against Kalshi's 0.1738, worse than the price +0.0008 (+0.0004 to +0.0011); adding model to price + bands hurts +0.0002 (+0.0001 to +0.0004); it beats the price in no single family; at a 0.05 edge its 508 bets returned -10.7% after fees (-19.8% to -1.9%).
- price + bluesky_buzz: Brier 0.1742 against Kalshi's 0.1738, worse than the price +0.0003 (+0.0000 to +0.0007); adding bluesky_buzz to price makes no clear difference +0.0001 (-0.0001 to +0.0003); it beats the price in no single family; at a 0.05 edge its 180 bets returned -9.2% after fees (-27.5% to +11.5%, which includes zero).
- price + bands + model + bluesky_buzz: Brier 0.1747 against Kalshi's 0.1738, worse than the price +0.0009 (+0.0005 to +0.0013); adding bluesky_buzz to price + bands + model makes no clear difference +0.0001 (-0.0001 to +0.0004); it beats the price in no single family; at a 0.05 edge its 577 bets returned -7.1% after fees (-16.0% to +2.2%, which includes zero).
- price + news_availability: Brier 0.1749 against Kalshi's 0.1738, worse than the price +0.0011 (+0.0004 to +0.0019); adding news_availability to price hurts +0.0009 (+0.0003 to +0.0016); it beats the price in no single family; at a 0.05 edge its 518 bets returned +4.5% after fees (-6.1% to +15.2%, which includes zero).
- price + bands + model + news_availability: Brier 0.1754 against Kalshi's 0.1738, worse than the price +0.0015 (+0.0008 to +0.0024); adding news_availability to price + bands + model hurts +0.0008 (+0.0001 to +0.0015); it beats the price in no single family; at a 0.05 edge its 982 bets returned -1.3% after fees (-7.9% to +5.7%, which includes zero).
- price + news_text: Brier 0.1747 against Kalshi's 0.1738, worse than the price +0.0009 (+0.0004 to +0.0015); adding news_text to price hurts +0.0007 (+0.0002 to +0.0011); it beats the price in no single family; at a 0.05 edge its 237 bets returned -19.4% after fees (-35.4% to -3.1%).
- price + bands + model + news_text: Brier 0.1753 against Kalshi's 0.1738, worse than the price +0.0015 (+0.0008 to +0.0022); adding news_text to price + bands + model hurts +0.0007 (+0.0003 to +0.0011); it beats the price in no single family; at a 0.05 edge its 658 bets returned -8.5% after fees (-16.8% to +0.4%, which includes zero).
- price + news_vectors: Brier 0.1745 against Kalshi's 0.1738, worse than the price +0.0007 (+0.0002 to +0.0012); adding news_vectors to price hurts +0.0005 (+0.0001 to +0.0010); it beats the price in no single family; at a 0.05 edge its 279 bets returned -16.5% after fees (-30.1% to -3.0%).
- price + bands + model + news_vectors: Brier 0.1751 against Kalshi's 0.1738, worse than the price +0.0012 (+0.0006 to +0.0019); adding news_vectors to price + bands + model hurts +0.0005 (+0.0001 to +0.0009); it beats the price in no single family; at a 0.05 edge its 704 bets returned -7.1% after fees (-14.8% to +0.9%, which includes zero).
- price + order_flow: Brier 0.1744 against Kalshi's 0.1738, worse than the price +0.0006 (+0.0001 to +0.0011); adding order_flow to price makes no clear difference +0.0004 (-0.0000 to +0.0008); it beats the price in no single family; at a 0.05 edge its 965 bets returned -4.6% after fees (-11.8% to +2.9%, which includes zero).
- price + bands + model + order_flow: Brier 0.1750 against Kalshi's 0.1738, worse than the price +0.0012 (+0.0006 to +0.0019); adding order_flow to price + bands + model makes no clear difference +0.0005 (+0.0000 to +0.0009); it beats the price in no single family; at a 0.05 edge its 1,295 bets returned -4.9% after fees (-11.5% to +1.7%, which includes zero).
- price + polymarket: Brier 0.1740 against Kalshi's 0.1738, worse than the price +0.0002 (+0.0000 to +0.0005); adding polymarket to price makes no clear difference +0.0000 (-0.0000 to +0.0000); it beats the price in no single family; at a 0.05 edge its 105 bets returned -29.8% after fees (-51.8% to -8.6%).
- price + bands + model + polymarket: Brier 0.1746 against Kalshi's 0.1738, worse than the price +0.0008 (+0.0004 to +0.0011); adding polymarket to price + bands + model makes no clear difference +0.0000 (-0.0000 to +0.0000); it beats the price in no single family; at a 0.05 edge its 539 bets returned -9.1% after fees (-17.3% to -0.3%).
- price + team_news: Brier 0.1741 against Kalshi's 0.1738, worse than the price +0.0003 (+0.0001 to +0.0006); adding team_news to price makes no clear difference +0.0001 (+0.0000 to +0.0002); it beats the price in no single family; at a 0.05 edge its 261 bets returned -20.1% after fees (-37.1% to -3.8%).
- price + bands + model + team_news: Brier 0.1747 against Kalshi's 0.1738, worse than the price +0.0009 (+0.0005 to +0.0012); adding team_news to price + bands + model makes no clear difference +0.0001 (+0.0000 to +0.0002); it beats the price in no single family; at a 0.05 edge its 664 bets returned -13.7% after fees (-21.9% to -5.9%).
