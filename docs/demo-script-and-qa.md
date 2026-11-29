# Herdwise: demo script and judge Q&A

Review copy · 27 Nov 2026 · numbers from our recordings of Delta's public order books (21-22 Nov) unless marked simulated

## Before you start

- Run `run_demo.bat` in the prototype folder. It opens at http://localhost:8501 after about 10 s.
- Backup if the laptop fails: `out/demo.mp4`, a 95-second walkthrough of every tab.
- One-line pitch: **"Every backtest assumes you trade alone. On a marketplace you never do. Herdwise prices the crowd."**

## The demo (about 4 minutes)

| # | Tab | Do | Say |
|---|---|---|---|
| 0 | Evidence | Show the chart. | "This is real Delta data. In the first 10 seconds after every hour, option trades jump about 4 times. Bots fire together. We wrote down this test before recording a single herd time." |
| 1 | Strategy card | ETH, strangle, sell, top of the hour. Move Subscribers from 200 to 1,000. | "At 5,000 contracts the crowd costs about 2.4% of the premium. At 25,000 it costs 3.8%, and the capacity meter fills up. Today no card shows this number." |
| 2 | Hidden herd | Point at the two strategy names in one herd. | "Two strategies with different names were really the same trade. We find them in a hard test with decoys: match score 0.99, all 6 herds found." |
| 3 | Crowd forecast | Point at day 60. | "A strategy gets listed on the homepage and its crowd grows six-fold. The forecast follows it, with half the error of 'same as yesterday'." (simulated subscribers) |
| 4 | Herd Route | ETH, strangle, sell. | "When everyone sends at once, the last subscribers lose 4.4 points more of the premium than the first. Herd Route gives everyone one price. On BTC the book is deep enough, so the rule keeps routing off." |
| 5 | Stress exit | Move "Depth left" down. | "Everyone's stop fires in the same minute. On a thin book the exit costs 37% of the premium, against 3% today. This is a built stressed book, not a measurement." |
| 6 | Calibration | Show the bars around the 80% line. | "We check every prediction against what really happened. The range held 90% of real costs, and the model is 9% more accurate than reading the book." |

## Numbers to remember

| What | Number | Source |
|---|---|---|
| Option trades in the first 10 s after each hour | about 4× ordinary minutes (BTC 4.3×, ETH 4.3×, 2 days) | recorded |
| Market makers before the hour | depth and spread unchanged (0.99-1.02×) | recorded |
| Extra cost, 5,000 contracts per leg | BTC 0.0%; ETH strangle sell 4.5% at the hour vs 3.4% at other times | recorded |
| First-to-last gap, everyone at once, 5,000 ETH strangle sell | 4.4 points of premium | replay on recorded books |
| Herd Route saving at that size | 0.26 points median; better in 69% of 49 replays | replay, 5 s refill assumed |
| Herd detection, hard test | ARI 0.993; 6/6 herds; 7 small false herds (at most 9 orders) | simulated flow |
| Impact model, held-out last 6 hours | 90% inside P10-P90; error 0.160 vs 0.176 for the book walk | recorded |
| Crowd forecast | error 9.1 vs 19.9 copies for "same as yesterday"; 90% inside P10-P90 | simulated subscribers |

## Questions judges will ask

**"Isn't the impact model just arithmetic on the order book?"**
The book walk is our baseline, and it is arithmetic. The card and the router must decide before the herd fires, and by then the book has changed. The model predicts the cost at the firing from the book 60 seconds earlier, so it learns how quotes move before a known crowd time. It beats the walk by 9% on held-out hours.

**"Your own data says 5,000 BTC contracts cost nothing. So where's the problem?"**
BTC books are deep today and ETH books aren't: 4.5% at the hour. The bigger problem is who pays. When everyone sends at once, the last members lose 4.4 points more than the first. Crowds also grow fast when a strategy trends, so the card's job is to show capacity before it runs out.

**"How big are real crowds on Delta?"**
We don't know; only Delta has subscriber counts. That's why crowd size is a slider and the forecast runs on simulated histories. With Delta's data, both become real inputs.

**"Doesn't Delta already combine Marketplace copies?"**
We couldn't find out from public pages, and we're asking Delta. If it already combines them, Herd Route isn't new, but the card still is: crowd cost, capacity and hidden herds.

**"Isn't this backtesting or strategy building, which Delta asked teams to avoid?"**
No. Herdwise never creates, rates or changes a strategy's signals. It prices and executes the orders that existing strategies already send.

**"Is there a conflict of interest if an exchange times its customers' orders?"**
The slicing rules are fixed, published in outline and audited, and they need Delta's legal review. Herd schedules are never published, only aggregate counts.

**"Can market makers front-run the herd?"**
The start time is random within 0-5 seconds, slices follow visible depth, and schedules are never published.

**"Is it fair to small subscribers?"**
Nobody gets priority. Everyone gets the parent order's average price for their own quantity. On a partial fill everyone gets the same share, and whole lots that are left over go by random draw.

**"What about stop-losses in a crash?"**
Closing orders skip the random wait and are never held more than 2 seconds; in a crash they go at once.

**"What about bots on the API?"**
They are counted in the herd and never merged or delayed, because Delta doesn't control their orders.

**"Why is AI needed at all?"**
There are three learned parts. Herds are never declared, so they must be found. Tomorrow's crowd is a forecast. Cost on a thin book is non-linear and changes before the firing. The parts that move money are fixed rules on purpose.

**"Two days of data is very little."**
Agreed, so we report results as checked on held-out hours, not as general results. Recording continues, and the final read on 29 Nov adds two more herd days.

**"What will you build in the 72 hours?"**
Hook Herd Route to Delta's testnet so real child orders go out, swap the simulated flow for a live replay, and retrain on all recordings.

## Words

- **Herd:** many orders that are the same trade at the same moment.
- **Points of premium:** percent of the option premium; 1 point on a $100 premium is $1.
- **P10-P90:** the model's range; the real value should land inside about 80% of the time.
- **ARI:** match score between the groups found and the true groups; 1.0 is perfect.
