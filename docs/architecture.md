# Herdwise: architecture and build plan

Algo Marketplace + Trading Bot · Delta × Techfest 2026 · version of 30 Nov 2026 (Round 1 submitted)

> The evidence comes from our recordings of Delta's order books and trades. The preliminary read and the herds caught on the real trade tape are in section 11, and the prototype in section 12. Recording runs until 19 Dec, so the numbers at the hackathon will rest on about three weeks of data.

## 1. The idea in plain words

When hundreds of bots send the same order in the same second, they trade against each other's price. On Delta this happens in two places:

- **Algo Marketplace:** every subscriber of a strategy gets the same order copied into their account at the same moment.
- **Trading Bot:** thousands of TradingView users run the same public indicator, so the same alert fires for all of them on the same candle close.

On a thin options book, the first orders take the best prices and the later ones fill worse. Every subscriber's backtest assumed they traded alone.

Herdwise does three things:

1. **Finds the crowds ("herds"),** including hidden ones: differently named strategies and webhook alerts that are really the same trade at the same moment.
2. **Shows the cost of the crowd before you subscribe:** a crowd-adjusted return range and a capacity meter on the strategy card.
3. **Fills the crowd as one order (opt-in):** Delta slices it over a few seconds and gives every member the same average price.

Slide line: *"Every backtest assumes you trade alone. On a marketplace you never do. Herdwise prices the crowd."*

## 2. Ground rules: what Delta can and can't do

| Rule | Why |
|---|---|
| Delta fills on its own order book. Nothing is routed to Binance or anywhere else. | Delta is the exchange. |
| Only orders Delta places itself can be merged: Marketplace copies, and Trading Bot webhook orders when the user opts in. | Delta already executes these on the user's behalf. |
| Bots running their own code through the API are counted in the herd, never merged or delayed. | Delta doesn't control their orders. |
| No priority. Every member of a merged order gets the same average price for their own quantity. | Nobody is "first", big or small. |
| Closing orders (reduce-only, stop-loss) skip the random wait and are never held more than 2 s; in a crash they go at once. | Never trap anyone in a losing position. |
| Herd schedules are never published, only aggregate counts. | Front-runners could use them. |

## 3. The pipeline

```
 Marketplace copies --+
 Webhook orders ------+--> 1 DETECT --> 2 FORECAST --> 3 PRICE --> 4 SHOW (card, capacity meter)
 API bots (counted) --+     herds        crowd size     crowd cost
                                                           |
                                                           +--> 5 ROUTE (opt-in) --> Delta order book
                                                                       |
                            6 LEARN <-- predicted cost vs real fill <--+
```

| Step | What it does | AI or rules | Model |
|---|---|---|---|
| 1 Detect | Groups orders that are the same trade at the same moment into herds | AI | HDBSCAN clustering on order fingerprints |
| 2 Forecast | Predicts how big each herd will be the next time it fires | AI | Count model (Poisson regression, or LightGBM) |
| 3 Price | Predicts what a crowd of that size pays, compared with one trader alone | AI | LightGBM quantile regression (impact model) |
| 4 Show | Puts the numbers on the strategy card and the alert screen | Rules | none |
| 5 Route | Merges opted-in orders, slices them, gives one average price | Rules | none |
| 6 Learn | Checks every prediction against the real fill, retrains, publishes a calibration score | AI loop | Same models, retrained |

Why the AI is needed: herds are never declared (so they must be discovered), the cost on a thin book is non-linear (so it must be learned), and tomorrow's crowd is a forecast. Remove the three models and Herdwise doesn't work. The parts that move money (4 and 5) are fixed rules on purpose, so they are predictable and auditable.

## 4. Each part in detail

### 4.1 Detect: finding herds

**Input:** every order Delta handles for Marketplace subscribers and Trading Bot webhooks. In our prototype these are simulated orders mixed into real recorded market data.

**Fingerprint of an order:**
- Underlying (BTC or ETH), expiry, call or put, and strike distance from spot in %, so "2.5% OTM put" matches across days.
- Side (buy or sell) and structure: single leg, strangle, straddle or spread. Legs from the same source within 1 s are grouped.
- Size bucket.
- Time: second of the day, and seconds since the last candle close (this catches webhook herds).
- Source: strategy id, webhook payload hash, or API key. Used to spot hidden herds, not to form them.

**Algorithm:**
1. Every few seconds, take the orders of the last window (for example 10 s).
2. Standardise the fingerprint numbers and cluster them with HDBSCAN. It finds groups of any size and marks the rest as noise, so nobody has to say in advance how many herds exist.
3. A herd is a cluster with at least N members (start with 5). A hidden herd is a cluster whose members come from 2 or more different strategies or sources.
4. Keep a herd registry: herd id, members, usual firing time, size history.

**Test:** simulated flows with known answers, built to be hard on purpose:
- 2 differently named strategies doing the same strangle.
- 300 webhook users on one indicator with 0-2 s delays and mixed sizes (1 to 50 lots).
- Two herds on neighbouring, overlapping strikes, and one herd firing 3 s after another.
- Decoys: orders on similar strikes and sizes that are not the same trade.
- Random orders.

Score = adjusted Rand index (how closely the found groups match the true ones). Target 0.8 or more on this hard test. A near-perfect score on clean, separate herds would prove nothing.

### 4.2 Forecast: how big will the crowd be

- **Input:** each herd's size history, the strategy's subscriber count, day of week, recent volatility.
- **Model:** Poisson regression to start; LightGBM with a Poisson objective once there is enough data.
- **Output:** expected size for the next firing, with a P10-P90 range.
- **Prototype:** simulated subscription growth, for example a strategy trending on the homepage.

### 4.3 Price: what the crowd pays (impact model)

This is the core model, and the one judges will question.

**Training data:** our recordings of Delta's real order books (every change; the rebuilt books matched Delta's own best bid and ask in 14,315 of 14,317 checks) plus all trades.

**What we predict:** the extra cost a crowd of Q contracts will pay *at the next firing* (for example 12:00:00 UTC), given the market as it is now (for example 60 s before). It is measured against one 10-contract order, in % of the option price, for Q = 1, 10, 50, 200, 1,000, 5,000, 20,000 and 50,000.

- **Baseline (arithmetic, not AI):** walk the book as it is now. Fill Q contracts level by level and compare the average price with the mid price.
- **Label:** the same walk on the book recorded at the firing moment, plus the refill effect (how fast the book refills after being hit, measured from recorded trades and book changes). The refill lets us price slicing over 10-20 s too.
- **What the model learns:** the gap between the two, that is, how much market makers pull or widen quotes just before a known crowd time, and how fast they come back. This is why "just read the live book" is not enough: the card and the router must decide before the herd fires, and by then the book has changed.

**Features:**
- Q divided by the depth now at the top 1, 5 and 10 price levels.
- Seconds until the next firing, and how the book changed before past firings at the same time.
- Spread, and depth within 1% of the best bid or ask.
- Implied volatility (from Delta's ticker), time to expiry, moneyness.
- Time of day (seconds from 12:00 UTC) and a herd-time flag.
- Recent realised volatility (1 min and 15 min).
- Underlying (BTC or ETH).

**Model:** three LightGBM quantile models (P10, P50, P90). Quantiles, because the card shows a range, not one number.

**Validation:** train on the first days and test on the last days. Split by day, never by random rows, or the model cheats by seeing the same minute twice. The main metric is calibration: the share of real costs that land inside the predicted P10-P90 range (target about 80%). The model must also beat the baseline walk; if it doesn't, the card uses the walk. With a few weeks of recordings we report this as "checked on N held-out days", not as a general result.

**Output:** a cost curve per instrument and time of day, and the capacity: the largest crowd whose extra cost stays under a set share of the strategy's average profit.

### 4.4 Show: the strategy card and the alert screen (rules)

- **Crowd-adjusted return:** the card's return minus the entry and exit cost at the forecast crowd size, shown as a P10-P90 range.
- **Capacity meter:** for example "capacity used 70%". The creator sees it too, and Delta can waitlist new subscribers when it is full.
- **Exit at stress:** what it costs the whole crowd to exit in the same minute on a crash day (stressed book). The 10 Oct 2025 crash night for a daily BTC strangle is the story here. This is a replay on a stressed book we build (thin depth, wide spreads), not a measurement, unless we buy real 10 Oct 2025 book data (Tardis sells it).
- **Same-bet badge:** "this is the same trade as a strategy you already hold" (same clustering engine).
- **Trading Bot:** "This alert is shared by a large herd. Expected extra cost at candle close: X-Y%. Turn on Herd Route?"
- **Optional LLM:** writes the one-sentence explanation from the computed numbers. It never makes up a number and never decides anything.

### 4.5 Route: Herd Route (rules, opt-in)

Used only if the member opted in, the forecast crowd is above a threshold, and the predicted saving is bigger than the predicted cost of waiting.

**Waiting cost:** the random start plus slicing delays the fill by up to d = 25 s, and the price can move meanwhile. Estimate = price × recent 1-minute volatility × √(d / 60), plus, for a strangle, the risk of the two legs drifting apart (the current gap between their fills). Route only if predicted saving (from the impact model) > predicted waiting cost. Both numbers are logged so the Learn step can check them.

1. **Collect:** opted-in orders of the same herd that arrive within 1 s form one parent order per leg.
2. **Random start:** wait a random 0-5 s, so market makers can't learn the exact second and widen their quotes just before it.
3. **Slice:** send child limit orders, each sized to a share of the visible depth, over at most 20 s. Each child has a price limit inside Delta's price band and a maximum slippage cap.
4. **Keep legs together:** for a strangle, child k of the put and child k of the call have the same size. If one leg fails, retry once; if it still fails, finish the rest at once. Never leave anyone holding only one leg.
5. **Allocate, with no priority:**
   - Full fill: every member gets their own quantity at the parent order's average price.
   - Partial fill (price limit hit): everyone gets the same share of their quantity. Leftover lots that can't be split evenly are given out by random draw. The unfilled rest is cancelled or sent as a normal order, depending on the member's setting.
6. **Report:** each member sees their average price and the estimated saving compared with going alone.

**Bypass:** closing orders under stress go at once. If the model is missing or stale, everything executes immediately, as it does today.

**Example (illustrative numbers):** bots A, B and C all sell the same call at 12:00, for 100, 300 and 600 contracts. The parent order is 1,000 contracts, sent as 5 children of 200 over about 15 s. The children fill at 690, 689, 689, 688 and 687, an average of 688.6. A, B and C each get 688.6 for their own quantity. Nobody went first, so nobody got the best price at the others' expense.

### 4.6 Learn: the honesty loop

- For every routed or observed herd, store the predicted cost and the real cost.
- Show a calibration score on the card: "the real cost landed inside our range X% of the time".
- Retrain every night. If calibration drifts out of tolerance, the card says "low confidence" and the router steps aside.

## 5. Data: what we have, what only Delta has, what we simulate

| Data | Who has it | Used for |
|---|---|---|
| Order books and trades for BTC/ETH options and perps | Public; recorded 21-22 Nov and from 27 Nov, kept running up to the hackathon | Impact model, replayer, evidence slide |
| Implied volatility, mark prices, past candles | Public API | Features; the 10 Oct 2025 strangle example |
| Marketplace subscriptions, copied orders, webhook logs | Only Delta | Herd detection and forecast (we simulate them) |
| Subscriber counts and lot sizes shown in the app | Visible in the app | Realistic crowd size (Suvansh to note them) |

## 6. "Do we need RAG and to train our model?"

- **Train our model: yes, three of them:** herd clustering, crowd forecast and impact model. That is the AI in Herdwise.
- **RAG: not needed.** RAG helps a chatbot answer from documents, and Herdwise doesn't answer questions. Adding RAG just to have it would look like AI for the sake of AI.
- **An LLM is optional:** one sentence on the card, written from the numbers.
- So Shreya's AI work goes into the impact model and calibration, or the herd clustering, instead of RAG.

## 7. Tech stack

- **Back end:** Python 3.11+ for everything.
- **Recorder:** aiohttp WebSocket client, already running on Suvansh's laptop.
- **Data:** gzip JSON lines (raw), converted to Parquet tables (books per second, trades) with pandas and pyarrow.
- **Models:** LightGBM (impact quantiles, forecast) and HDBSCAN from scikit-learn 1.3 or later (herds); pin the versions.
- **Services:** FastAPI for the router and the card API.
- **Simulator:**
  - book replayer, which rebuilds books from the recorded updates;
  - matching simulator, which walks the book and applies refill;
  - herd generator, which creates N subscribers and M webhook users with 0-2 s delays.
- **Front end:** React, or Streamlit if time is short. It shows the card with a crowd slider, capacity meter, same-bet badge, router before/after and calibration chart.
- **Delta testnet:** optional, only to show real child orders going out. The main demo runs on replayed real books, so it behaves the same every time.

## 8. 72-hour build plan (15-18 Dec, IIT Bombay)

**Before the hackathon:** recordings converted to Parquet; impact model trained and checked offline; replayer and simulator skeleton working.

| Hours | Build |
|---|---|
| 0-24 | Replayer, matching simulator, herd generator; impact model v1 served by FastAPI; card skeleton |
| 24-48 | Herd detection on mixed flows, including a hidden herd; Herd Route and allocation; live numbers on the card |
| 48-72 | Calibration chart; stress-exit replay; demo polish; rehearse the judges' questions |

Who does what (suggested, by skill):

| Part | Who |
|---|---|
| Algo architecture, router, simulator | Suvansh |
| Impact model, calibration, herd clustering | Shreya |
| Problem research, competitor check, slides | Rhythm, Nirvan |
| Front end (card, slider, charts) | Whoever is free; Streamlit is fastest |

## 9. Demo: 5 moments

1. **Slider:** subscribers of the 12:00 strangle go from 1 to 500, and the expected live return bends from the card number toward zero. Numbers from our recordings.
2. **Hidden herd:** two differently named strategies plus webhook users turn out to be one herd.
3. **Stress exit:** everyone's stop-loss fires in the same minute; cost vs mark on a stressed book.
4. **Herd Route:** naive (everyone at once) vs coordinated, with the saving per trade.
5. **Calibration chart:** predicted range vs what really happened.

## 10. What we must not claim

- Any effect size we didn't measure. Every number comes from our recordings or is labelled illustrative.
- "First in the world." Block orders and impact models are old institutional practice. What's new is using them for the retail bot crowd, finding hidden herds, and putting the crowd cost on the card.
- That Delta routes orders to other exchanges, or that it can merge bots that run their own API code.
- Regulatory approval (say it needs Delta's legal review), or that it predicts crashes.
- That an exchange timing its customers' combined order is free of conflict. Delta also works with market makers, so say: the slicing rules are fixed, published in outline and audited, and need Delta's legal review.
- That Delta sends Marketplace copies one by one today. We haven't confirmed how it places them; its help pages don't say. If it already combines them, Herd Route isn't new and the card (crowd cost, capacity meter, same-bet badge) is the product. Ask Delta support before the pitch.

## 11. The measurement (go/no-go) and the first look

- **What is recorded:** Delta's public order books and trades for about 190 BTC and ETH options (the 2 nearest expiries plus the weekly, strikes within 5% of spot) and the BTC and ETH perps.
  - 21 Nov 9:38 PM IST to 23 Nov 12:17 AM IST, then again from 27 Nov 9:55 PM IST (a laptop reboot stopped it in between).
  - Wifi is off every night from 1:30 to 3:30 AM IST, so those hours are missing.
- **The test was written down before any herd time was recorded.** In short:
  - Do trades burst at 12:00 UTC (5:30 PM IST, daily expiry), 12:55 UTC (6:25 PM IST, when AlgoTest auto-deploys), or on the hour? (Trades in the first 10 s, compared with the same seconds a few minutes earlier and later.)
  - Does a crowd of 5,000 contracts per leg pay at least 4% of the option price extra at that moment? That is about 10% of a daily strangle's average profit.
- **Preliminary read (22 Nov only, so 1 day of daily herd times and 21 top-of-the-hour times over 2 days):**
  - **The hourly herd is real.** In the first 10 s after each hour, option trades jump about 4 times above normal (BTC 4.3×, ETH 4.3×, on both days). On BTC options, trades go from about 1.5 to about 13 per second at the hour and fade within about 20 s. Perps show no jump; their normal volume hides it. Our reading is that this is the Trading Bot herd, with alerts firing on the hourly candle close; public data can't show who sends the orders.
  - **No burst yet at 12:55 UTC** (AlgoTest time), and the 12:00 UTC expiry burst is clear only on ETH (one day, so not counted yet).
  - **Market makers don't pull quotes before the hour:** depth and spread 1 s before are the same as at ordinary times (0.99-1.02×).
  - **Cost of the crowd at 5,000 contracts per leg:** BTC books absorb it for free (0.00% extra, same as at ordinary times). Selling an ETH strangle at the hour costs 4.5% of the premium extra, against 3.4% at ordinary times. So it passes the 4% line, but most of that cost is thin ETH books, not the herd itself.
  - By the rules written down in advance, this is a **GO** on hourly ETH options. With 1-2 days of data, treat it as preliminary.
- **What that means for the pitch:** crowds exist and are easy to see on a chart. Their cost depends on crowd size against depth, not on market makers reacting. BTC books are deep enough for today's crowds, while ETH books already charge about 4% at 5,000 contracts. That is the card's job: show each strategy's crowd cost and capacity before it grows.
- **Herds caught on the real trade tape (added 30 Nov).** Delta's public trades show the taker side (who crossed the spread).
  - Same-trade bursts appear at 75% of tops of the hour, against 13% of ordinary minutes (24 hours). A burst is 5 or more separate taker orders on one option, same side, within 2 s.
  - Straddle or strangle herds, where a call burst and a put burst move together on the same side, average 1.9 per top of the hour, against 0.09 per ordinary minute.
  - The clearest one was on 22 Nov at 01:00 UTC. In about 3.5 s, starting 1.75 s after the hour, 62 separate buy orders hit the BTC 60,000 call and 62 hit the 60,000 put.
    - Each order was 1, 2, 5 or 10 contracts, and the totals were exactly 440 on each leg.
    - That is what a copy engine sending one straddle per subscriber looks like. Public data can't name the strategy.
- **Why 12:55 UTC showed nothing.** AlgoTest's crypto docs allow execution only from 6:31 PM to 5:30 PM IST, with 5:30-6:30 PM IST as a maintenance window.
  - So the herd time we guessed (12:55 UTC) falls inside the maintenance window.
  - The window opening, 13:01 UTC, is a new hypothesis. It was written down on 30 Nov before looking at any data and is tested on 1 Dec onward.
- **Recording:** restarted 30 Nov and running to 19 Dec. The final numbers will use every day up to the hackathon.
- **Still needed:** subscriber counts and lot sizes on Marketplace strategy cards, to know the real crowd size. 5,000 contracts per leg is our assumption, not a measured number.

## 12. Prototype already built (updated 30 Nov)

A working prototype runs on our recordings of Delta's real order books, with simulated Marketplace and webhook orders. It is a Streamlit demo with the 5 demo moments, plus the crowd forecast and the calibration check.

| Part | What it showed |
|---|---|
| Forecast | On simulated subscriber histories (8 strategies, 90 days, one listed on the homepage on day 60), the next firing's crowd is forecast with half the error of "same as yesterday" (9.1 vs 19.9 copies), and 90% of real crowds land inside P10-P90. It follows the homepage surge it never saw in training. |
| Detect | Hard test: 1,010 orders in 10 s, with decoys on the same strikes, a hidden herd under two strategy names, and a herd 3 s after another. Match score (ARI) 0.99; all 6 true herd legs found, including the hidden herd. 7 small false herds (5-9 orders) where random orders piled up on one strike. |
| Detect, real tape | The same finder on Delta's real trades finds same-trade herds at 75% of tops of the hour, against 13% of ordinary minutes (section 11). |
| Price | Predicts the cost at the firing from the book 60 s before. On held-out later data (22 Nov evening, 27 and 30 Nov), the P10-P90 range held the real cost 91% of the time (target 80%). The P50 error was 7% lower than the plain book walk (0.128 vs 0.137 points of premium), and 10% lower at the top of the hour. |
| Route | Replayed on 54 recorded hours and half hours, each with 20 random crowds (sizes, arrival order, start time). In a 5,000-contract ETH strangle sell, the last members to arrive lose 2.5 points of premium more than the first (2.1-2.9 across crowds). Herd Route gives everyone one price and saves 0.26 points (0.12-0.57), better in 69% of minutes. At 20,000 contracts it saves 3.8 points on an ETH strangle buy and 0.4-0.5 on BTC strangles. On BTC below 5,000 contracts it saves nothing, so the rule keeps it off. |
| Live | A "Live now" tab counts Delta's option trades every second from the public feed, with a countdown to the next top of the hour. A button runs Herd Route on today's live books (a dry run: it reads the books every 2 s and simulates the fills). On 30 Nov, a 40,000-contract ETH strangle sell lost 1.8% of the premium against 2.9% for everyone at once. At 5,000 contracts the rule said "send at once": the book was deep enough. |
| Testnet | `live_route.py --testnet` sends the same IOC child orders to Delta's testnet with a demo-account key. It signs with Delta's clock, since a PC clock off by a few seconds breaks the 5 s signature window, and it refuses any other host. It is not run yet: it needs the team's demo-account key. |

Correction: the Round 1 deck says 4.4 points for the first-to-last gap. That figure came from 49 minutes and a single random crowd whose leftover lots formed one big order. With 20 random crowds and 54 minutes it is 2.5 points (2.1-2.9). Use 2.5 from now on.

Not built yet: running the testnet orders with a real demo-account key. The forecast runs on simulated histories until Delta's real ones are available. The router assumes liquidity comes back 5 s after our own orders take it; public data can't measure that. The prototype comes with a walkthrough video and a demo script with judge Q&A.

## Words used here

- **Order book:** the list of waiting buy and sell orders at each price.
- **Depth:** how many contracts are waiting near the current price.
- **Mid:** halfway between the best buy and best sell price.
- **Slippage / impact:** how much worse your average price is than the mid because your order ate through the book.
- **P10-P90 range:** the model's honest range; the real value should land inside it about 80% of the time.
- **Calibration:** checking that it really does.

---

*Architecture direction and fairness rules: Suvansh. Write-up, order-book recorder, analysis and prototype code: Claude Code (Anthropic's AI coding agent).*
