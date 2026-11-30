# Herdwise: demo script and judge Q&A

Version of 30 Nov 2026. Numbers come from our recordings of Delta's public order books and trades (21 Nov to 30 Nov) unless marked simulated.

## Before you start

- Run `run_demo.bat` in the prototype folder. It opens at http://localhost:8501 after about 10 s. On a new laptop, run `setup.bat` once first.
- Open the **Live now** tab at least 10 minutes before you present, so the "typical 10 s" number has history.
- If you can choose your slot, start the demo at about **:57**, so the top of the hour lands during the Live tab.
- Backup if the laptop or wifi fails: `out/demo.mp4`, a walkthrough of every tab.
- One-line pitch: **"Every backtest assumes you trade alone. On a marketplace you never do. Herdwise prices the crowd."**

## The demo (about 5 minutes)

| # | Tab | Do | Say |
|---|---|---|---|
| 0 | Evidence | Show the chart. | "This is real Delta data. In the first 10 seconds after every hour, option trades jump about 4 times. We wrote the test down before recording a single herd time." |
| 1 | Hidden herd, bottom half | Point at the real-tape numbers. | "These are real herds on Delta’s tape: identical trades, same side, within 2 seconds. They appear at 75% of tops of the hour and 13% of ordinary minutes. On 22 November at 01:00 UTC, 62 separate orders bought the same BTC 60,000 straddle within 3.5 seconds, in lots of 1 to 10." |
| 2 | Strategy card | ETH, strangle, sell, top of the hour. Move Subscribers from 200 to 1,000. | "At 5,000 contracts the crowd costs almost nothing today. At 25,000 it costs 3.1% of the premium, and the capacity meter is 63% full. No card shows this today." |
| 3 | Hidden herd, top half | Point at the two strategy names in one herd. | "Two strategies with different names turn out to be the same trade. In a hard test with decoys, the match score is 0.99 and all 6 herds are found." |
| 4 | Crowd forecast | Point at day 60. | "A strategy gets listed on the homepage and its crowd grows six-fold. The forecast follows it with half the error of 'same as yesterday'." (simulated subscribers) |
| 5 | Herd Route | ETH, strangle, sell. | "When everyone sends at once, the last subscribers lose 2.5 points more of the premium than the first. Herd Route gives everyone one price. On BTC the book is deep enough, so the rule keeps routing off." |
| 6 | Live now | Show the countdown and the live trades. Click **Run now** with 20,000 contracts. | "This is Delta right now. In 25 seconds, Herd Route slices a 20,000-contract crowd on today’s real books, and you see every child order. With a demo-account key, the same code sends them to Delta’s testnet." |
| 7 | Stress exit | Move "Depth left" down. | "Everyone’s stop fires in the same minute. On a thinned-out book the exit costs about ten times what it costs today. This is a built stressed book, not a measurement." |
| 8 | Calibration | Show the bars around the 80% line. | "We check every prediction against what really happened. The range held 91% of real costs, and the model beats reading the book by 7%, and by 10% at the top of the hour." |

## Numbers to remember

| What | Number | Source |
|---|---|---|
| Option trades in the first 10 s after each hour | about 4× ordinary minutes (BTC 4.3×, ETH 4.3×) | recorded, test written down first |
| Same-trade bursts (5+ separate orders, same option and side, within 2 s) | 75% of tops of the hour vs 13% of ordinary minutes | real trade tape, 24 hours |
| Straddle or strangle herds | 1.9 per top of the hour vs 0.09 per ordinary minute | real trade tape |
| Biggest real herd | 22 Nov 01:00 UTC: 62 + 62 buy orders, BTC 60,000 call and put, about 3.5 s, lots of 1-10 | real trade tape |
| Market makers before the hour | depth and spread unchanged (0.99-1.02×) | recorded |
| First-to-last gap, everyone at once, 5,000-contract ETH strangle sell | 2.5 points of premium (2.1-2.9) | replay: 54 minutes × 20 random crowds |
| Herd Route saving at that size | 0.26 points (0.12-0.57), better in 69% of minutes | same replay, 5 s refill assumed |
| Herd Route saving, 20,000-contract ETH strangle buy | 3.8 points | same replay |
| Herd detection, hard test | ARI 0.993; 6/6 herds; 7 small false herds (at most 9 orders) | simulated flow |
| Impact model, held-out later data | 91% inside P10-P90; error 7% below the book walk | recorded |
| Crowd forecast | error 9.1 vs 19.9 copies for "same as yesterday" | simulated subscribers |

## Questions judges will ask

**"Isn't the impact model just arithmetic on the order book?"**
The book walk is our baseline, and it is arithmetic. The card and the router must decide before the herd fires, and by then the book has changed. The model predicts the cost at the firing from the book 60 seconds earlier, so it learns how quotes move before a known crowd time. It beats the walk by 7%, and by 10% at the top of the hour.

**"How do you know those bursts are herds and not one big order?"**
One big order sweeping the book prints all its trades at the same timestamp. Ours are separate orders: 62 different timestamps on each leg, a few milliseconds apart, in lots of 1, 2, 5 and 10. That looks exactly like a copy engine sending one order per subscriber.

**"Your own data says 5,000 BTC contracts cost nothing. So where's the problem?"**
BTC books are deep today and ETH books aren't. The bigger problem is who pays: when everyone sends at once, the last members of a 5,000-contract ETH strangle crowd lose 2.5 points more than the first. Crowds also grow fast when a strategy trends, so the card’s job is to show capacity before it runs out.

**"The Round 1 deck said 4.4 points. Why 2.5 now?"**
The 4.4 came from 49 recorded minutes and one random crowd, in which leftover lots formed one big order. We now run 20 random crowds on 54 minutes and give the range: 2.1 to 2.9 points. We report the more careful number.

**"How big are real crowds on Delta?"**
We don't know; only Delta has subscriber counts. That's why crowd size is a slider and the forecast runs on simulated histories. With Delta’s data, both become real inputs.

**"Doesn't Delta already combine Marketplace copies?"**
Public pages don’t say. AlgoTest’s documentation says each user connects their own broker API, and the real herd above is 62 separate orders, so today copies look like one order per account. If Delta already combines them, Herd Route isn’t new, but the card still is: crowd cost, capacity and hidden herds.

**"Isn't this backtesting or strategy building, which Delta asked teams to avoid?"**
No. Herdwise never creates, rates or changes a strategy’s signals. It prices and executes the orders that existing strategies already send.

**"Is there a conflict of interest if an exchange times its customers' orders?"**
The slicing rules are fixed, published in outline and audited, and they need Delta’s legal review. Herd schedules are never published, only aggregate counts.

**"Can market makers front-run the herd?"**
The start time is random within 0-5 seconds, slices follow visible depth, and schedules are never published.

**"Is it fair to small subscribers?"**
Nobody gets priority. Everyone gets the parent order’s average price for their own quantity. On a partial fill everyone gets the same share, and whole lots that are left over go by random draw.

**"What about stop-losses in a crash?"**
Closing orders skip the random wait and are never held more than 2 seconds; in a crash they go at once.

**"What about bots on the API?"**
They are counted in the herd and never merged or delayed, because Delta doesn’t control their orders.

**"When does Herd Route stay off?"**
When the crowd’s own impact is small, waiting costs more than it saves. The live run checks this first: at 5,000 contracts on 30 Nov it said "send at once", and at 40,000 it routed and cut the loss from 2.9% to 1.8% of the premium.

**"Why is AI needed at all?"**
There are three learned parts. Herds are never declared, so they must be found. Tomorrow’s crowd is a forecast. Cost on a thin book is non-linear and changes before the firing. The parts that move money are fixed rules on purpose.

**"How much data do you have?"**
About 30 hours of recordings with 24 clean tops of the hour as of 30 Nov, and the recorder runs until 19 Dec. We report every result as checked on held-out data, not as a general result, and the numbers at the hackathon use all of it.

## Words

- **Herd:** many orders that are the same trade at the same moment.
- **Taker:** the side whose order crossed the spread and made the trade happen.
- **Points of premium:** percent of the option premium; 1 point on a $100 premium is $1.
- **P10-P90:** the model's range; the real value should land inside about 80% of the time.
- **ARI:** match score between the groups found and the true groups; 1.0 is perfect.
