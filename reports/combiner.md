# Does anything add to Kalshi's price?

41,350 liquid markets from 414 games scored in 31 weeks (2025 week 5 to 2026 week 13); the first 4 weeks only train. Each variant is a logistic regression on the logit of Kalshi's last pre-kickoff mid plus family indicators, refit every week on strictly earlier weeks. Bands are ten-cent YES-price bands per family; L2 strength C = 1.0, not tuned. Signals found: order_flow (36,362 of 41,476 markets matched).

Brier score: lower is better. Changes carry a 95% interval from resampling whole games; a group is kept only when the interval lies entirely below zero.

## Brier score

| Market | Variant | Markets | Games | Kalshi | Variant | Minus Kalshi | Kept | Extends | Minus what it extends | Kept |
|---|---|---|---|---|---|---|---|---|---|---|
| All | price | 41,350 | 414 | 0.1738 | 0.1740 | +0.0002 (-0.0000 to +0.0004) | no |  |  |  |
| All | price + bands | 41,350 | 414 | 0.1738 | 0.1743 | +0.0005 (+0.0002 to +0.0008) | no | price | +0.0003 (+0.0002 to +0.0005) | no |
| All | price + model | 41,350 | 414 | 0.1738 | 0.1742 | +0.0004 (+0.0001 to +0.0007) | no | price | +0.0002 (+0.0000 to +0.0004) | no |
| All | price + bands + model | 41,350 | 414 | 0.1738 | 0.1746 | +0.0008 (+0.0004 to +0.0011) | no | price + bands | +0.0002 (+0.0001 to +0.0004) | no |
| All | price + order_flow | 41,350 | 414 | 0.1738 | 0.1744 | +0.0006 (+0.0001 to +0.0011) | no | price | +0.0004 (-0.0000 to +0.0008) | no |
| All | price + bands + model + order_flow | 41,350 | 414 | 0.1738 | 0.1750 | +0.0012 (+0.0006 to +0.0019) | no | price + bands + model | +0.0005 (+0.0000 to +0.0009) | no |
| Receiving yards | price | 27,099 | 390 | 0.1735 | 0.1737 | +0.0001 (-0.0001 to +0.0003) | no |  |  |  |
| Receiving yards | price + bands | 27,099 | 390 | 0.1735 | 0.1738 | +0.0003 (+0.0000 to +0.0006) | no | price | +0.0002 (-0.0000 to +0.0004) | no |
| Receiving yards | price + model | 27,099 | 390 | 0.1735 | 0.1739 | +0.0003 (+0.0001 to +0.0006) | no | price | +0.0002 (+0.0000 to +0.0004) | no |
| Receiving yards | price + bands + model | 27,099 | 390 | 0.1735 | 0.1741 | +0.0005 (+0.0002 to +0.0009) | no | price + bands | +0.0002 (+0.0000 to +0.0005) | no |
| Receiving yards | price + order_flow | 27,099 | 390 | 0.1735 | 0.1743 | +0.0008 (+0.0002 to +0.0015) | no | price | +0.0007 (+0.0001 to +0.0013) | no |
| Receiving yards | price + bands + model + order_flow | 27,099 | 390 | 0.1735 | 0.1748 | +0.0013 (+0.0006 to +0.0021) | no | price + bands + model | +0.0008 (+0.0002 to +0.0014) | no |
| Rushing yards | price | 13,437 | 384 | 0.1719 | 0.1722 | +0.0003 (-0.0002 to +0.0007) | no |  |  |  |
| Rushing yards | price + bands | 13,437 | 384 | 0.1719 | 0.1727 | +0.0008 (+0.0002 to +0.0014) | no | price | +0.0005 (+0.0003 to +0.0007) | no |
| Rushing yards | price + model | 13,437 | 384 | 0.1719 | 0.1724 | +0.0005 (-0.0001 to +0.0011) | no | price | +0.0003 (-0.0001 to +0.0006) | no |
| Rushing yards | price + bands + model | 13,437 | 384 | 0.1719 | 0.1730 | +0.0010 (+0.0004 to +0.0017) | no | price + bands | +0.0003 (-0.0000 to +0.0006) | no |
| Rushing yards | price + order_flow | 13,437 | 384 | 0.1719 | 0.1720 | +0.0001 (-0.0006 to +0.0009) | no | price | -0.0001 (-0.0009 to +0.0007) | no |
| Rushing yards | price + bands + model + order_flow | 13,437 | 384 | 0.1719 | 0.1729 | +0.0010 (+0.0001 to +0.0020) | no | price + bands + model | -0.0001 (-0.0008 to +0.0007) | no |
| Game winner | price | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0001 to +0.0044) | no |  |  |  |
| Game winner | price + bands | 814 | 407 | 0.2150 | 0.2190 | +0.0040 (+0.0008 to +0.0071) | no | price | +0.0019 (-0.0011 to +0.0048) | no |
| Game winner | price + model | 814 | 407 | 0.2150 | 0.2169 | +0.0019 (-0.0005 to +0.0043) | no | price | -0.0002 (-0.0009 to +0.0005) | no |
| Game winner | price + bands + model | 814 | 407 | 0.2150 | 0.2185 | +0.0035 (+0.0003 to +0.0068) | no | price + bands | -0.0005 (-0.0013 to +0.0003) | no |
| Game winner | price + order_flow | 814 | 407 | 0.2150 | 0.2171 | +0.0021 (-0.0006 to +0.0048) | no | price | +0.0001 (-0.0020 to +0.0021) | no |
| Game winner | price + bands + model + order_flow | 814 | 407 | 0.2150 | 0.2181 | +0.0031 (-0.0008 to +0.0067) | no | price + bands + model | -0.0004 (-0.0025 to +0.0018) | no |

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

## Findings

- price: Brier 0.1740 against Kalshi's 0.1738, no clear difference from the price +0.0002 (-0.0000 to +0.0004); it beats the price in no single family; at a 0.05 edge its 109 bets returned -26.0% after fees (-47.6% to -1.1%).
- price + bands: Brier 0.1743 against Kalshi's 0.1738, worse than the price +0.0005 (+0.0002 to +0.0008); adding bands to price hurts +0.0003 (+0.0002 to +0.0005); it beats the price in no single family; at a 0.05 edge its 504 bets returned -7.5% after fees (-16.7% to +2.1%, which includes zero).
- price + model: Brier 0.1742 against Kalshi's 0.1738, worse than the price +0.0004 (+0.0001 to +0.0007); adding model to price hurts +0.0002 (+0.0000 to +0.0004); it beats the price in no single family; at a 0.05 edge its 180 bets returned -21.2% after fees (-40.3% to -1.0%).
- price + bands + model: Brier 0.1746 against Kalshi's 0.1738, worse than the price +0.0008 (+0.0004 to +0.0011); adding model to price + bands hurts +0.0002 (+0.0001 to +0.0004); it beats the price in no single family; at a 0.05 edge its 508 bets returned -10.7% after fees (-19.8% to -1.9%).
- price + order_flow: Brier 0.1744 against Kalshi's 0.1738, worse than the price +0.0006 (+0.0001 to +0.0011); adding order_flow to price makes no clear difference +0.0004 (-0.0000 to +0.0008); it beats the price in no single family; at a 0.05 edge its 965 bets returned -4.6% after fees (-11.8% to +2.9%, which includes zero).
- price + bands + model + order_flow: Brier 0.1750 against Kalshi's 0.1738, worse than the price +0.0012 (+0.0006 to +0.0019); adding order_flow to price + bands + model makes no clear difference +0.0005 (+0.0000 to +0.0009); it beats the price in no single family; at a 0.05 edge its 1,295 bets returned -4.9% after fees (-11.5% to +1.7%, which includes zero).
