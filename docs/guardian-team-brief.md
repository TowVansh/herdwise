# Guardian: the complete team brief

Everything about Guardian in one file: the trading basics from zero, the problem, the proof, the model, the rules,
the code, the value for Delta and the judges' likely questions. Read it yourself, or give it to an AI assistant and
have it teach you or quiz you. The facts match the code in this repository as of 17 Dec 2026.

---

## How to use this brief

**Reading it yourself:**
- Sections 1 to 4: the story.
- Sections 5 to 12: how it works.
- Sections 13 to 19: before the demo.
- Section 20: every number on one page.

**With an assistant:** upload this file (on GitHub, use "Download raw file") and try prompts like:
- "Teach me section 3 as if I have never traded."
- "Quiz me with 10 judge questions, one at a time. Grade each answer against the brief and tell me what I missed."
- "Give me the 30-second pitch, then the 2-minute version."
- "What are our weakest points, and what are the honest answers?"
- "Explain the RESIZE rule with a worked example."

**Notes for an assistant reading this:**
- Take facts only from this brief, or from the repository's code if you have it.
- If something is not covered, say so. Do not invent numbers, features or claims about Delta Exchange.
- Numbers in the live app change with the market every minute. Numbers in this brief come from named runs, each with
  its date.
- For demo practice, keep spoken answers short: under 30 seconds each.

---

## 1. Guardian in one breath

**One line.** When hundreds of copy-trading bots send the same order in the same second, they trade against each
other's price. Guardian checks each such order against the crowd before it reaches Delta's order book, then
**places, resizes, hedges or blocks** it, and says why.

**30-second pitch.** On Delta, hundreds of subscribers can copy one strategy. When it fires, every copy hits the
same order book at the same second. The first copies get the best price; the last ones walk down the book and pay
more for the same trade. On Delta's own recorded trade tape, these identical-order bursts hit 75% of tops of the hour,
against 13% of ordinary minutes. Guardian prices the whole crowd with an AI model trained on Delta's order books.
Fixed, written rules then decide: send it all, give every copy the same fair share now and the rest in clips, hedge
uneven legs on the perpetual, or block it. Every order is a real, signed limit order through Delta's API. Subscribers
keep their returns, strategies grow to their real capacity, and Delta keeps earning fees.

**Team.** Bulls and Beers. The idea, the architecture direction and the fairness rules came from Suvansh (TowVansh).
Round 1 of the hackathon called the idea **Herdwise**; **Guardian** is the working prototype of its core journey.

---

## 2. The hackathon and what it asks for

**The event.**
- **Name:** Delta Exchange × Techfest 2026 Algo Trading Innovation Challenge.
- **17 Dec 2026:** the top 50 teams build on campus at IIT Bombay. The judges review all 50 and shortlist 10.
- **18 Dec 2026:** the top 10 demo live, with 7 minutes of demo and 3 minutes of Q&A. Judges may take the keyboard.

**What we submit:**
- a live web app link that judges can open straight away;
- the code repository link;
- a 2-page README.

**The six must-haves, and how Guardian meets each:**

| Must-have | How Guardian meets it |
|---|---|
| Real Delta APIs with our own key, on live market data | Live books, tickers and trades from Delta India's public API and WebSocket. Orders are signed with our own API key and sent to Delta's testnet (demo money). |
| One complete user journey, end to end | Order → detect the herd → AI prices the crowd → rules decide → signed orders → plain-words brief for the trader. |
| The AI really works, live | The LightGBM quantile models run on the live books for every decision. |
| An interactive page | Presets, sliders, market scenarios, Send, and Arm for the top of the hour. Judges can change everything. |
| A clear case for Delta, with the prototype's numbers | The Value panel computes the herd's cost, what subscribers keep and Delta's fees, from Delta's own fee rates. |
| A code repo with a README | This repository: `README.md`, plus `docs/guardian-demo.md` for the demo script. |

**Scoring, out of 100:**
- working demo: 25
- value for Delta: 25
- quality of the AI: 15
- trader experience: 15
- could Delta ship it: 10
- presentation and Q&A: 10

**What the organizers told us:**
- "Real money is not required. What we need is a working backend on Delta's real APIs with your own API key, running
  on live market data, and the app must actually show it can place, resize, hedge or block orders. Every action has
  to be real code, not a scripted screen."
- Live Delta market data and our recorded historical data may be shown on the hosted prototype and in demo recordings.

---

## 3. The basics, from zero

### 3.1 Delta Exchange
Delta Exchange is a crypto derivatives exchange. Its Indian venue, Delta Exchange India, lists futures and options on
coins like Bitcoin (BTC) and Ether (ETH). Guardian reads Delta India's live market data.

### 3.2 The order book
Every product has an **order book**: the list of people waiting to trade.
- **Bids** are prices people will buy at. **Asks** (offers) are prices people will sell at.
- The **best bid** is the highest bid; the **best ask** is the lowest ask.
- The **fair price** Guardian uses is the **mid**: halfway between the best bid and the best ask.
- The **spread** is the gap between the best bid and the best ask. Crossing it is the first cost of any immediate
  trade.
- Each price **level** holds only so many contracts. That is the book's **depth**.

Example book (the one from the video):

| Asks (sell) | size | | Bids (buy) | size |
|---|---|---|---|---|
| 102.50 | 100 | | 99.50 | 40 |
| 102.00 | 95 | | 99.00 | 60 |
| 101.50 | 85 | | 98.50 | 80 |
| 101.00 | 70 | | 98.00 | 90 |
| 100.50 | 45 | | 97.50 | 100 |

Here the mid is 100.00 and the spread is 1.00.

### 3.3 Takers, makers and order types
- A **taker** trades immediately against orders already in the book. A **maker** places an order that waits in the book.
- A **market order** takes whatever price is there. A **limit order** names the worst price you accept.
- **Immediate-or-cancel (IOC)** means: fill what you can right now at the limit or better, and cancel the rest.
  Guardian sends every option order as a limit IOC, so nothing ever fills beyond the trader's limit.

### 3.4 Walking the book
A big order eats the best level, then the next, then the next. In the example, selling 230 contracts at once fills:
- 40 at 99.50
- 60 at 99.00
- 80 at 98.50
- 50 at 98.00

The average price is 98.70, which is 1.3% below fair. The bigger the order, the worse its average price. The **last**
contracts fill at the worst level touched.

### 3.5 Options
- An **option** is a contract on where a price will be at a set time, the **expiry**.
- A **call** pays if the coin ends above its **strike** price. A **put** pays if it ends below its strike.
- The buyer pays the **premium**. The seller collects it and takes the risk.
- Delta India lists **daily** expiries. Guardian trades the next daily expiry that has at least 12 hours left. Closer
  to expiry the options are nearly worthless, so the spread alone is a huge share of the premium.

### 3.6 Strangles and straddles
- A **strangle** sells (or buys) a call above today's price **and** a put below it: two **legs**. A strangle seller
  keeps the premium if the price stays between the strikes. Guardian's default strikes are about 2.5% from spot.
- A **straddle** is the same idea with both legs at today's price (at the money).
- Guardian measures costs as a share of the structure's **premium**: the sum of the two legs' mid prices.

### 3.7 The perpetual future ("perp")
A perp is a future with no expiry (on Delta: ETHUSD, BTCUSD). Its book is far deeper than any single option's book,
so a modest order in it costs almost nothing. That is why Guardian hedges on the perp.

### 3.8 Delta, the Greek
- An option's **delta** is how much its value moves when the coin's price moves by one unit. Calls have positive
  delta and puts negative. Selling flips the sign.
- A strangle is roughly delta-neutral: the two legs offset each other's bet on direction.
- If only one leg fills, the trader holds a one-sided bet, a **naked leg**.
- The word is the same as the exchange's name; context tells them apart.

### 3.9 Copy trading and backtests
- On a strategy marketplace, a trader publishes a strategy and **subscribers** copy it automatically.
- When the strategy **fires**, the copy engine sends one order per subscriber, all at the same moment. Many strategies
  fire on a timer, often at the **top of the hour**.
- A **backtest** replays a strategy on past data. It assumes you trade alone. Live, every copy trades against the
  others.

### 3.10 Testnet, API keys and signatures
- Delta's **testnet** is a demo exchange with demo money. Its prices differ from the real exchange's.
- An **API key and secret** let a program trade on an account.
- Each private request is **signed**: an HMAC-SHA256 code computed from the request and the secret, which Delta checks.

---

## 4. The problem: the herd

1. A strategy fires. Say it sells an ETH strangle, 100 contracts per leg, with 400 copies of 50 contracts each. That
   is a crowd of **100 + 400 × 50 = 20,100 contracts per leg**, in the same second, on the same two books.
2. The first copies fill at the best prices. Later copies walk down the book. **Same trade, same second, worse
   price**, only because of their place in the queue.
3. Every subscriber's backtest assumed they traded alone, so live results fall short of it. That hurts subscribers,
   the strategy's reputation and, in the end, Delta's volume.

Real numbers from Guardian on Delta India's live books (16 Dec 2026, 11:55 UTC, ETH strangle, 2% limit):

| Scenario | Sent at once | Guardian's decision |
|---|---|---|
| 400 copies sell (20,100 per leg) | 1.49% vs fair on average (1.31% for one order alone); last copies 2.15% | RESIZE, 79% now |
| 600 copies buy (30,100 per leg) | 3.82% on average; last copies 8.38% | RESIZE, 34% now; clips keep ~$159 a firing with subscribers |
| 2,000 copies sell (100,100 per leg) | last copies 9.7% | BLOCK; $627 of herd cost avoided; at capacity Delta still earns $218 a firing in fees |
| Calls pulled (4% of depth left) | one leg's book nearly empty | HEDGE: sells the puts it can, cancels the calls, sells ~24 ETHUSD to flatten |

(The app's default limit is now 3%; that day's table used 2%. Live numbers change every minute.)

---

## 5. The proof, on Delta's own data

- **Data.** We recorded Delta India's public trade tape and order books in November 2026, across 24 tops of the
  hour. The recorder is in `herd/`; the analysis is in `proto/real_herds.py`; the pictures are
  `docs/real-herds.png` and `docs/hourly-herd-chart.png`.
- **What counts as a burst** (a herd's fingerprint):
  - 5 or more separate taker orders;
  - on the same option, on the same side;
  - within 2 seconds.

  "Separate" means distinct order timestamps, so one big order sweeping several levels does not count.
- **Results:**
  - Bursts hit **75% of tops of the hour**, against **13% of ordinary minutes**.
  - Two-leg herds (a call burst and a put burst together) came **1.9 times per top of the hour**, against
    **0.09 per ordinary minute**.
  - The biggest: **46 and then 47 buy orders on one BTC straddle in about 2 seconds**, each for 1 to 10 contracts.
- **Why it matters.** Many small identical orders in the same instant are what copy trading looks like on a public
  tape. The study also tested specific minutes: the daily expiry roll at 12:00 UTC, and 12:55 and 13:01 UTC (times
  linked to the AlgoTest platform's schedule).

---

## 6. What Guardian does

Four steps:
1. **Detect** the herd, live on Delta's tape.
2. **Price** the crowd with the AI model.
3. **Decide** with fixed rules.
4. **Act** through Delta's API.

**The trader's journey in the app:**
1. **The order.** A marketplace strategy fires at the top of the hour. For example: sell an ETH strangle, 100 per leg,
   with 400 other copies. The trader sets the worst price they accept (default 3% from fair).
2. **What Guardian detects, live from Delta India:**
   - both legs' books, greeks and implied volatility;
   - the perp's book;
   - option trades per second, and herds on the public tape;
   - the countdown to the firing.
3. **What the AI predicts:**
   - the whole crowd's cost at the firing (P10, P50 and P90);
   - what the last copies would pay;
   - the capacity inside the trader's limit.
4. **The decision**, in plain words, with the exact orders: PLACE, RESIZE, HEDGE or BLOCK.
5. **The action:**
   - signed orders through Delta's API (testnet, demo money);
   - the real fills;
   - a hedge if the legs filled unevenly;
   - a brief for the trader;
   - an entry in the journal.

   **Arm for the top of the hour** waits for :00 on Delta's clock and acts alongside the real herd.

---

## 7. The AI model

**What it predicts.** The cost the whole crowd pays at the next firing, measured against fair price, as a share of
the structure's premium.

**How the cost is built** (`guardian/model.py`):
```
walk(q)   walking today's visible book with q contracts per leg, vs the mid (plain arithmetic, no AI)
extra(q)  the extra cost of q contracts vs a 10-contract order: what the model predicts
total(q)  walk(10) + extra(q): what the trader pays vs fair price
```

**Why not just walk the visible book?** The book you see now is not the book at the firing. Market makers pull or
add quotes, other orders arrive, and the book refills or doesn't. In training, the model learns the change between
the book 60 seconds before a firing and the book at the firing, on top of the plain walk (its "baseline").

**The 18 inputs:**

| Input | Meaning |
|---|---|
| `u_eth` | coin: ETH or BTC |
| `strangle` | structure: strangle or straddle |
| `sell` | side: sell or buy |
| `logq` | crowd size (log of contracts per leg) |
| `q_top1`, `q_top5`, `q_top10` | crowd ÷ contracts at the best 1, 5 and 10 levels |
| `q_depth1` | crowd ÷ contracts within 1% of the best price |
| `spread_now` | the legs' spread |
| `premium_pct` | premium as a % of the coin's price |
| `hours_to_exp` | hours to expiry |
| `minute` | minute of the hour |
| `is_hour` | top-of-the-hour flag |
| `is_roll` | 12:00 UTC: the daily expiry roll |
| `is_algotest` | 12:55 UTC: a candidate firing time from the study |
| `rv_1m`, `rv_15m` | realised volatility of the perp, over the last 1 and 15 minutes |
| `baseline` | the plain walk of today's book |

**The model itself:**
- LightGBM **quantile regression**: 400 small decision trees per model, each correcting the errors of the ones
  before.
- There are **three** models:
  - **P10**, the low case;
  - **P50**, the middle;
  - **P90**, the high case.

  P90 means the real cost should come in below it 9 times out of 10.
- Guardian protects the trader's limit with the **P90**, the cautious case.

**Training and test** (`proto/impact.py`):
- About 30 hours of Delta's recorded books from November 2026: 53,001 training rows.
- The split is by time, with a 60-minute gap so no minute appears on both sides.
- The last 7 hours (from 22 Nov 2026, 13:45 UTC) were held out and never seen in training: 19,920 test rows.

**Results on the held-out hours:**
- The P10 to P90 range held **91%** of real costs. The target was 80%.
- The P50's average error was **0.128 points** of premium, against **0.137** for a plain walk of the visible book.

**Other details:**
- **Safety rule.** The predicted cost can never fall as the crowd grows (`np.maximum.accumulate` over crowd size). A
  bigger crowd never looks cheaper.
- **Capacity from the model.** The largest crowd whose P90 stays at or under the limit, searched on a 160-point
  log-spaced grid.
- **Speed.** About 1 ms per prediction. A whole decision takes about 0.4 to 1.3 s, mostly fetching fresh books
  from Delta.
- **Where it lives:**
  - training: `proto/impact.py`, with features built in `proto/extract.py`;
  - serving on live books: `guardian/model.py`;
  - model files: `proto/out/impact_p10.txt`, `impact_p50.txt` and `impact_p90.txt`.

---

## 8. Sharing the limit between two legs, and capacity

The trader's limit **L** (for example 3%) is a share of the structure's premium. A strangle has two legs, so the
limit is shared between them (`allowances()` in `guardian/engine.py`):

```
budget          = L × (mid of leg 1 + mid of leg 2)
each leg's room = its own half-spread + an equal share of (budget − both half-spreads)
limit price     = mid − room   (selling)        mid + room   (buying)
```
If the half-spreads alone exceed the budget → BLOCK: "The spread alone breaks your limit".

**Worked example** (illustrative numbers):
- The put's mid is 12.15 with a 0.20 spread; the call's mid is 7.60 with a 0.10 spread.
- Budget at 3%: 0.03 × 19.75 = 0.5925. The half-spreads are 0.10 and 0.05. The rest, 0.4425, is split into 0.221 each.
- The put's room is 0.32, so its limit is **11.83**. The call's room is 0.27, so its limit is **7.33**.
- No order is sent beyond these prices.

**Capacity** (contracts per leg) is the smaller of:
- what the model's P90 allows inside L; and
- what each leg's book really holds at or better than its own limit price.

---

## 9. The four decisions: the exact rules, in order

**Definitions:**
- **Q** is the crowd in contracts per leg: your size + copies × their size.
- **MIN_SHARE** is 1/5.
- Clips go **5 s apart**, at most **5 clips**.

The rules, checked in order (`decide()` in `guardian/engine.py`):

| # | If… | Decision and headline |
|---|---|---|
| 1 | a leg has no two-sided book (no fair price) | **BLOCK**: "No fair price on Delta right now" |
| 2 | the half-spreads alone break the budget | **BLOCK**: "The spread alone breaks your limit" |
| 3 | the crowd fits the visible book, the model's P90 ≤ L, and both legs' books hold Q inside their limit prices | **PLACE**: "Send it: the book can take the whole crowd" |
| 4 | the trader chose "fill each leg, hedge" **and** the legs are uneven (the deeper leg can take ≥ 1/5 of Q and holds more than 1.25× the thinner leg) | **HEDGE**: "Fill each leg at its own pace, hedge the gap on the perpetual" |
| 5 | capacity ≥ Q × 1/5 | **RESIZE**: "Resize: send X% of every copy now, the rest in N more clips" (or "drop the rest") |
| 6 | otherwise | **BLOCK**: "Over capacity: skip this firing" |

**In plain words:**
- **PLACE:** everything fits, so every copy is sent in full, now.
- **RESIZE:** the crowd is bigger than capacity.
  - Every copy gets the **same share** now: capacity ÷ crowd.
  - The rest follows in up to 4 more clips, 5 seconds apart, so market makers can refill the book. With the
    "Iceberg" option it rests in the book instead (section 10). With "Drop it", it is cancelled.
- **HEDGE:** one leg's book is thin. Each leg fills what its own book allows, and the unmatched delta is flattened
  on the perp.
- **BLOCK:** nothing fair is possible this firing, so nothing is sent ("capacity full").
- **Fairness:** every copy gets the same share of every clip at the same limit. No first-come advantage.
- **The AI only prices; the rules decide.** The rules are fixed and auditable on purpose, because they move money.

---

## 10. Acting on Delta

All of this is in `guardian/execute.py`.

**How orders go out:**
- **Every option order** is a limit order, immediate or cancel, at the plan's limit price. Whatever doesn't fill is
  cancelled, never chased.
- **Clips** go out 5 s apart. Guardian decides again on fresh books just before sending.
- **On the testnet** (with our key):
  - each leg maps to the same symbol, or else to the nearest strike of the same expiry;
  - each limit is set at the **same distance from fair on the testnet's own book**, because testnet prices differ
    from Delta India's.

**Hedging after the fills:**
- After the clips, Guardian checks the **real fills**.
- If the legs filled unevenly, it flattens the unmatched delta with a perp order: a limit 0.3% through the perp's
  best price, sized on the real fills. It does this whatever the plan said, so nobody is left holding one leg naked.

**The iceberg** ("Part over capacity: Iceberg" under Execution rules):
- Delta's order API has no iceberg or display-size option; we checked its official API schema. So Guardian builds
  one from post-only limit orders (`post_only`, good-till-cancelled).
- The part over capacity rests in the book a fifth at a time. Each small "tip" is placed once the previous one has
  filled, for up to 20 seconds; then the rest is cancelled, never chased.
- The price is never worse than the trader's limit, and one tick better than the best price on its side when the
  spread allows, so the order is first in the queue. Post-only means it never crosses the spread.
- **Trade-off:** it pays no spread and hides the crowd's size, but it fills only if someone trades against it. That
  is why clips stay the default: copy traders expect to trade at the firing.
- **On the testnet:** real resting orders, checked every second (`GET /v2/orders/{id}`) and cancelled at the end
  (`DELETE /v2/orders`).
- **In a simulation:** a tip counts as filled only from real trades printed on Delta India after it was posted, at
  or through its price. If it joined others at the same price rather than improving it, the trade has to go through
  its price.

**Simulation mode:** without a testnet key, the same steps run against Delta India's live book, walking the same
snapshot the limits were set on. It is clearly labelled: nothing is sent and nothing is filled.

**What the trader sees:**
- **Run log** and **"API calls made in this run"**: every request and Delta's reply, with no secrets.
- **Brief:** what happened, what Guardian did, and why.
- **Journal:** every decision Guardian acted on, newest first.

**Account controls:**
- **Close all positions** sends reduce-only market orders, to reset the demo account.
- **Arm for the top of the hour** waits for :00 on Delta's clock plus a random 1 to 3 seconds, as a copy engine
  fires. It then decides on the books of that moment and acts.

---

## 11. Delta's APIs, signing and safety

**Hosts:**
- Live public data: `https://api.india.delta.exchange` and `wss://socket.india.delta.exchange`.
- Testnet: `https://cdn-ind.testnet.deltaex.org`.

**Endpoints used:**
- **Live, public:**
  - `/v2/tickers`, `/v2/l2orderbook` (books);
  - `/v2/products` (contract details and fee rates);
  - `/v2/trades`;
  - `/v2/settings` (clock);
  - WebSocket channels `all_trades` and `v2/ticker`.
- **Testnet, signed with our key:**
  - `POST /v2/orders` (limit IOC; post-only iceberg tips; reduce-only closes);
  - `GET /v2/orders/{id}` and `DELETE /v2/orders` (iceberg status and cancel);
  - `/v2/positions/margined`;
  - `/v2/wallet/balances`;
  - `/v2/orders`.

**Signing** (`guardian/delta.py`):
```
signature = HMAC-SHA256(secret, method + timestamp + path + query_string + body)
headers:    api-key, timestamp, signature
```

**Safety guards:**
- **Clock.** Delta rejects a signature stamped more than about 5 seconds off its clock. Guardian keeps its clock in
  step with Delta's, using the newest of `/v2/settings` and the BTCUSD ticker's timestamp. (Once, the testnet's
  `/v2/settings` was cached and 76 seconds stale.) On an `expired_signature` error, it corrects its clock from the
  server time in Delta's reply and retries once.
- **Testnet only.** The code refuses to send any signed request to a host other than the testnet.
- **IP whitelist.** If the key is restricted by IP, Delta answers `ip_not_whitelisted_for_api_key` and names the IP.
  The app shows it, so it can be added to the key.
- **Secrets** come from environment variables (`DELTA_TESTNET_KEY`, `DELTA_TESTNET_SECRET`) and are never logged or
  shown.

---

## 12. The live herd monitor

All of this is in `guardian/feed.py`.

**Sources:**
- **Primary:** Delta's public WebSocket, using `all_trades` on the options of the next two daily expiries within 3%
  of spot, and `v2/ticker` on the perps for realised volatility.
- **Fallback:** some networks block WebSockets. After 3 failed connections, it polls the public REST trades of the
  6 strikes nearest spot for each coin.
  - REST trade times are whole seconds, so a REST burst needs at least 10 trades over at least 2 distinct seconds.
  - It retries the WebSocket later. Setting `GUARDIAN_FEED=rest` forces the fallback.

**What it does:**
- It finds bursts with the study's rule: 5 or more separate taker orders, same option and side, within 2 seconds.
- It logs a status line at each top of the hour, and counts down to the next one.
- It re-picks the options it watches when an expiry passes.

---

## 13. The app, screen by screen

**Header chips:**
- **Live data:** the source, Delta India via WebSocket or REST.
- **Orders:** testnet with our own key, or simulation (no testnet key).
- **Delta clock.**
- **Next herd:** the countdown to the top of the hour.
- **Light:** a light theme, for projectors.

**1. Your order.**
- **Presets:**

  | Preset | What it shows |
  |---|---|
  | Hourly ETH strangle · 400 copies | the normal case, usually RESIZE |
  | Strategy goes viral · 2,000 copies | usually BLOCK |
  | Market maker pulls the calls | 4% of the calls' depth left, "fill each leg, hedge": HEDGE |
  | BTC straddle buyers · 1,500 copies | limit 1.5% |
  | Quiet minute, on its own | no copies, sent now: usually PLACE |

- **Inputs:**
  - coin, structure and side;
  - your size, and the number of copies at the same second (only Delta knows the real number; here it is set by hand);
  - their average size;
  - when it goes out: with the herd at :00, or now;
  - your limit (the max cost, % of premium);
  - market scenario: live book, thin book, or calls pulled, with the depth % left;
  - expiry, and strangle width;
  - execution rules: equal legs or "fill each, hedge"; send the rest in clips, rest it as an iceberg, or drop it.
- **Buttons:** **Send** ("Run Guardian (simulation, no key)" when there is no key) and **Arm for the top of the
  hour**.

**2. What Guardian sees.**
- **Tiles:** when the herd fires; option trades in the last 10 s against a typical 10 s; the crowd on this order; the
  cost if sent at once (P10 to P90, and what the last copies pay).
- **Cost chart:** crowd size against cost vs fair price. It shows:
  - the model's P10 to P90 band and its P50 line;
  - a plain walk of today's book (no AI);
  - markers for your limit, this crowd and the capacity.
- **Live tape:** option trades per second, with detected herds listed underneath.
- **Leg cards:** bid, ask, fair price, delta, IV, your limit price, and how much of the book inside your limit the
  crowd would use.

**3. Guardian's decision:**
- the badge and headline;
- the reasons, with the real numbers;
- the plan, one row per order (when, side, contracts, contract, price limit);
- a note on how it decided, with the model's held-out results.

**4. Action on Delta and the trader's brief:**
- the run log, the API calls, the fills and the hedge;
- the brief;
- the testnet account, and "Close all positions".

**Value for Delta.** Firings per day (an input), the premium traded, the herd's extra cost, what subscribers keep,
and Delta's fees.

**Why we trust the model.** The tape study's results, and the model's held-out test.

**Journal.** Every decision acted on.

---

## 14. Architecture and code map

```
Browser (guardian/static: index.html, app.js, style.css)
        │  HTTP (the page only talks to our server)
        ▼
Guardian server (FastAPI, guardian/app.py)
  ├─ feed.py     live herd monitor  ◀── Delta India public WebSocket / REST
  ├─ market.py   legs, books, fees  ◀── Delta India public REST
  ├─ model.py    impact model (LightGBM P10/P50/P90 from proto/out)
  ├─ engine.py   fixed rules → PLACE / RESIZE / HEDGE / BLOCK + the plan
  └─ execute.py  runs the plan ──signed──▶ Delta testnet REST (our key)
```

**Files:**

| File | What it does |
|---|---|
| `guardian/delta.py` | Delta API client: signing, clock sync, testnet-only guard, IP-whitelist errors |
| `guardian/market.py` | picks the expiry (≥ 12 h left) and the legs; live books, perp and fee rates |
| `guardian/feed.py` | the live herd monitor (section 12) |
| `guardian/model.py` | serves the impact model on live books; walk, capacity, last-copy cost |
| `guardian/engine.py` | the limit split, the rules, the plan, the hedge size, the value numbers |
| `guardian/execute.py` | runs, clips, testnet or simulated orders, the hedge, briefs, arm, close all |
| `guardian/app.py` | web routes: `/`, `/api/status`, `/api/live`, `/api/expiries`, `/api/check`, `/api/execute`, `/api/arm`, `/api/run/{id}`, `/api/journal`, `/api/account`, `/api/close_all`, `/api/evidence` |
| `guardian/static/` | the one-page front end (plain JavaScript, hand-drawn SVG charts, dark and light themes) |
| `guardian/tests/test_guardian.py` | 19 offline tests |
| `proto/` | Round 1 models and replays: `impact.py` (training), `extract.py` (features), `real_herds.py` (tape study), `router.py` (clip replay) |
| `herd/` | the order-book and trade recorder, and the go/no-go analysis |
| `Dockerfile`, `render.yaml`, `deploy/push_to_hf_space.py` | deployment (Docker; Render; a free Hugging Face Space) |

**The 19 tests:**
- the signature matches Delta's recipe;
- orders go only to the testnet;
- an expired signature is corrected from Delta's clock and retried once;
- the IP-whitelist error names the IP;
- WebSocket bursts count separate orders;
- no burst from a few orders, or from one sweep over REST;
- WebSocket messages and late trades;
- PLACE when the book takes the crowd;
- RESIZE shares capacity fairly;
- BLOCK when the crowd needs more than five clips;
- BLOCK when the spread alone breaks the limit;
- HEDGE when one leg is thin;
- the gap delta and the hedge size;
- the walk and price ticks;
- a simulated run fills and hedges;
- RESIZE can rest the rest as an iceberg;
- the passive price never crosses the book and respects the limit;
- simulated iceberg fills come only from real trades at or through its price;
- testnet iceberg tips are post-only, and the rest is cancelled.

**Run it locally:**
```
pip install -r guardian/requirements.txt
uvicorn guardian.app:app --port 8000      # open http://localhost:8000
python -m pytest guardian/tests -q        # 19 tests
```
For real testnet orders, set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET`. The key must come from Delta's demo
account, with trading permission. Without a key, Guardian still decides on live data and simulates the orders,
labelled on screen.

---

## 15. Value for Delta

1. **Retention.** Subscribers' live results stay close to their backtests, so they keep subscribing. In the 600-copy
   buy example, clips keep ~$159 a firing with subscribers. At 24 firings a day, that is ~$114,000 a month for one
   strategy's subscribers.
2. **Fairness.** Today the last copies pay points more than the first for the same trade. With Guardian, every copy
   gets the same share at the same limit.
3. **Volume.** Capacity tells Delta how far each strategy can grow inside a given cost, so Delta can list more
   strategies instead of overfilling one.
   - A block is per firing, and only far over capacity.
   - Capped at capacity, the viral strategy still pays ~$218 a firing in fees.
   - Fees use Delta's own rates from `/v2/products`: ~$55 for the 400-copy firing.
4. **Shippable.** It needs only public market data and the standard order API: limit, immediate-or-cancel and
   reduce-only orders. Delta's copy engine already sends these orders; Guardian sets their size and timing. Inside
   Delta, the crowd size would come straight from the copy engine.

---

## 16. Honest limits (say them before the judges do)

- **Crowd size is an input.** Only Delta can see subscriptions. On the public tape we see herds only by their
  behaviour, not by account.
- **Orders go to the testnet.** Its prices differ from Delta India's, so each limit is set at the same distance from
  fair price on the testnet's own book. Without a key on the host, orders are simulated on the live book, and the
  screen says so.
- **The model learned from about 30 hours of November recordings.** It is checked on held-out hours, which is not a
  general proof. Books are deeper now, but the inputs are relative to depth. Retraining is one command
  (`proto/refresh_all.bat`).
- **Clips 5 seconds apart assume the book refills**, as it did in the Round 1 replay (`proto/router.py`).
- **The market scenarios** (thin book, calls pulled) thin the book only for the decision, to stress-test the rules.
- **WebSocket can be blocked** on some networks. Then the app polls REST, which is coarser: whole-second trade times.

---

## 17. Does Delta already have this?

**What we found in public sources (searched 17 Dec 2026):**
- Delta's algo and strategy marketplace is in a phased rollout.
- Its trading bot's order payload has no slippage or crowd field.
- Its API has **price bands**, which stop orders at extreme prices. They don't size a whole copy crowd against the
  book or share capacity fairly.

We found nothing public that does crowd-aware execution for copy trading.

**If asked:** "Not that we could find publicly. Price bands protect against extreme prices; Guardian decides how much
of a crowd the book can take, and gives every copy the same share. Delta would know best what exists internally."

---

## 18. Judge Q&A

Answers are kept short so you can say them live.

**Is the model real, or a formula?**
Both, on purpose. A plain walk of the live book is the baseline, which is arithmetic. On top of it, three LightGBM
quantile models trained on Delta's recorded books predict how the crowd's cost changes by the firing. On held-out
hours the P10 to P90 range held 91% of real costs, and the P50 beat the plain walk (0.128 vs 0.137 points). The rules
that move money are fixed, so they are predictable and auditable.

**What exactly does the AI predict?**
The whole crowd's cost at the firing, against fair price, as a share of premium: a low, a middle and a high case. The
decision uses the cautious high case, P90.

**Why a range and not one number?**
The book changes in the seconds before a firing. A range shows that uncertainty. Protecting the limit with P90 means
it holds about 9 times out of 10, even when makers pull quotes at the hour.

**Where does the crowd size come from?**
It's an input, because only Delta sees subscriptions. Inside Delta it comes straight from the copy engine. Our live
monitor shows herds by behaviour: many separate orders, same option, same side, within 2 s.

**Testnet prices differ from Delta India's. Is the decision still meaningful?**
The decision runs on Delta India's live books. On the testnet, each limit is set at the same distance from fair on
the testnet's own book, so 3% means 3% there too.

**What is real and what is simulated?**
- Always real: the live data, the herd detection, the model and the decision.
- With our key on the host: the orders are real, signed testnet orders, with demo money.
- Without a key: the same orders are simulated on the live book, and labelled.

**Why not send everything and let the book sort it out?**
Because then the last copies pay more than the first for the same trade, only because of their place in the queue.
Guardian gives every copy the same share at the same limit, and never chases: what doesn't fill is cancelled.

**Why 5 seconds between clips, and why at most 5 clips?**
5 seconds gives market makers time to refill the book; our Round 1 replay assumed that refill. Five clips is a
20-second window. If the crowd needs more, each copy's share now would be under a fifth, and we block instead of
dragging on.

**Doesn't blocking cost Delta volume?**
A block is per firing, and only when the crowd is far over capacity. Capped at capacity, the strategy still trades,
and the panel shows the fees Delta earns there. Subscribers who keep their returns keep trading next month.

**Why hedge with the perpetual?**
Its book is far deeper than any option's, so a few contracts of delta cost almost nothing. Guardian sizes the hedge
on the real fills, only for the unmatched part of the legs.

**Does Guardian trade ahead of the herd?**
No. It only sizes and times the copy crowd's own orders, with limit prices. It never takes the other side.

**How fast is it?**
About 1 ms per model prediction. A full decision takes about 0.4 to 1.3 s, mostly fetching fresh books. An armed
order fires 1 to 3 seconds after the hour, as a copy engine does.

**How much data was the model trained on?**
About 30 hours of November recordings, with clean tops of the hour. The last 7 hours were held out for the test.
Retraining is one command.

**What happens when a trader is alone, with no crowd?**
Use the "Quiet minute, on its own" preset. With no copies, the order usually fits, so it's PLACE. Guardian only
steps in when the crowd makes the price unfair.

**What if one side of the book disappears at the hour?**
Use the "Market maker pulls the calls" preset with "fill each leg, hedge". Guardian sells the puts it can, cancels
the calls it can't, and flattens the leftover delta on the perp. Nobody is left holding one leg naked.

**Could Delta ship it?**
Yes. It uses only public market data and the standard order API (limit, immediate-or-cancel, reduce-only). There is
no new infrastructure: the copy engine already sends these orders, and Guardian decides their size and timing.

**What about iceberg orders?**
Delta's API has no iceberg option (we checked its API schema), so Guardian builds one: under Execution rules,
"Iceberg" rests the part over capacity as post-only tips, a fifth shown at a time and refreshed as each fills, no
worse than the limit, for up to 20 s. It pays no spread and hides the crowd's size, but it fills only if someone
trades against it, so clips stay the default: copy traders expect to trade at the firing.

**What would you build next?** (suggested answer: agree it as a team)
Take the crowd size from the copy engine itself. Retrain on fresh recordings. Show capacity on each strategy's page,
so subscribers see "capacity full" before they join.

**Can you prove the 75% herd figure?**
Yes. It comes from our recordings of Delta's public tape and the analysis in `proto/real_herds.py`. The pictures are
in `docs/`. The live tape in the app shows bursts as they happen.

---

## 19. The 7-minute demo

The full script is in `docs/guardian-demo.md`. In short:

**Before you start (10 minutes ahead):**
- Open the live link.
- Check the header chips: live data green; orders "testnet, own key", or know you are in simulation.
- Press **Close all positions**.
- Start near **:55** if you can, so you can arm an order for :00.
- Backup: run it locally (`uvicorn guardian.app:app`). On a projector, use **Light**.

**The demo:**
1. **The problem.** Point at the header and "Why we trust the model": 75% vs 13%. Copy trading means hundreds of
   identical orders in the same second.
2. **The order.** Preset **Hourly ETH strangle · 400 copies**: 100 contracts a leg, with 400 other copies, at most
   3% from fair.
3. **What Guardian sees.**
   - Guardian reads both legs' live books and the live tape.
   - The model prices the whole crowd: the average, and what the last copies pay.
   - The meters show how much of the book inside the limit the crowd would use.
4. **The decision.**
   - The AI prices; fixed rules decide.
   - Every copy gets the same share now; the rest goes in clips 5 s apart.
   - Each order is a limit order inside the limit.
5. **The action.** Press **Send**: signed orders, filling clip by clip, then the brief.
6. **Viral.** Hand over the keyboard and move **Copies** to 2,000: BLOCK, "capacity full".
7. **Calls pulled.** Preset **Market maker pulls the calls**, then **Send**: HEDGE on the perp.
8. **Value for Delta.** Subscribers keep their returns, capacity guides growth, and fees come from Delta's own rates.
9. **Arm.** If you are near :00, press **Arm for the top of the hour** and watch it act alongside the real herd.

Say what the screen shows, not memorised numbers: they change with the market.

---

## 20. Numbers cheat sheet

| Fact | Number |
|---|---|
| Bursts at tops of the hour vs ordinary minutes | 75% vs 13% (24 tops of the hour, Nov 2026) |
| Two-leg herds | 1.9 per top of the hour vs 0.09 per ordinary minute |
| Biggest herd seen | 46 + 47 buy orders, one BTC straddle, ~2 s, lots of 1 to 10 |
| Burst rule | ≥ 5 separate taker orders, same option and side, within 2 s |
| Model | 3 LightGBM quantile models (P10, P50, P90), 400 trees each, 18 inputs |
| Training data | ~30 hours of November 2026 books; 53,001 train rows, 19,920 test rows |
| Held-out test | last 7 hours, from 22 Nov 2026, 13:45 UTC |
| P10 to P90 coverage | 91% (target 80%) |
| P50 error vs plain walk | 0.128 vs 0.137 points of premium |
| Default limit | 3% of premium |
| Expiry chosen | the next daily expiry with ≥ 12 h left |
| Strangle strikes | ~2.5% from spot |
| Clips | 5 s apart, at most 5 (20 s); minimum share 1/5 |
| Uneven legs (for HEDGE) | the deeper leg holds > 1.25× the thinner, and can take ≥ 1/5 of the crowd |
| Hedge order | perp limit 0.3% through best, sized on real fills |
| Arm | :00 on Delta's clock + a random 1 to 3 s |
| Clock tolerance | Delta rejects signatures more than ~5 s off |
| Example crowd | 100 + 400 × 50 = 20,100 contracts per leg |
| 400 copies sell (16 Dec, 2% limit) | 1.49% at once (1.31% alone), last copies 2.15%: RESIZE 79% |
| 600 copies buy | 3.82% at once, last copies 8.38%: RESIZE 34%, ~$159 a firing kept |
| 2,000 copies sell | last copies 9.7%: BLOCK, $627 avoided, $218 a firing in fees at capacity |
| Monthly retention example | ~$114,000 (24 firings a day) |
| Fees for the 400-copy firing | ~$55 (Delta's own rates) |
| Tests | 19, offline |

---

## 21. Glossary

- **Ask / offer:** a price someone will sell at.
- **Backtest:** replaying a strategy on past data; it assumes you trade alone.
- **Bid:** a price someone will buy at.
- **BLOCK:** send nothing this firing.
- **Burst / herd:** many separate identical taker orders within seconds.
- **Capacity:** the most contracts per leg the book can take inside the limit (by the model's P90 and each leg's book).
- **Clip:** the part of the crowd sent at one moment, 5 s apart.
- **Copy engine:** Delta's system that sends one order per subscriber when a strategy fires.
- **Crowd (Q):** contracts per leg sent at the same second: your size + copies × their size.
- **Delta (Greek):** how much a position gains or loses as the coin's price moves.
- **Depth:** how many contracts sit at or near the best prices.
- **Fair price / mid:** halfway between the best bid and the best ask.
- **Firing:** the moment a strategy sends its orders, often the top of the hour.
- **HEDGE:** fill each leg at its own pace, and flatten the leftover delta on the perp.
- **HMAC-SHA256:** the signature that proves a request came from the key's owner.
- **IOC (immediate or cancel):** fill now at the limit or better, and cancel the rest.
- **Iceberg:** a big order shown a small tip at a time, refreshed as each tip fills.
- **IV (implied volatility):** the volatility that an option's price implies.
- **Leg:** one option in a structure (a strangle has a call leg and a put leg).
- **Limit (L):** the most the trader will pay against fair, as a % of premium.
- **Limit order:** an order with a worst acceptable price.
- **LightGBM:** a fast gradient-boosted decision-tree library.
- **Maker / taker:** a maker waits in the book; a taker trades straight away.
- **Perp:** a perpetual future, with no expiry and a deep book.
- **PLACE:** send every copy in full, now.
- **Premium:** the price of an option; for a structure, the sum of its legs' mids.
- **P10 / P50 / P90:** costs the real result should fall below 10%, 50% and 90% of the time.
- **Post-only:** a limit order that only rests in the book, and is refused if it would trade at once.
- **Quantile regression:** a model that predicts a chosen percentile instead of an average.
- **Reduce-only:** an order that can only shrink a position.
- **RESIZE:** send every copy's fair share now, and the rest in clips (or drop it).
- **Spread:** best ask minus best bid.
- **Straddle:** a call and a put at the same, at-the-money strike.
- **Strangle:** a call above and a put below today's price.
- **Strike:** the price level an option pays relative to.
- **Testnet:** Delta's demo exchange, with demo money.
- **Top of the hour:** :00, when many strategies fire.
- **Walking the book:** a big order filling at progressively worse levels.

---

## 22. Status (17 Dec 2026)

**Done:** Guardian is merged into `main`, with 15 passing tests, a deploy script for a free Hugging Face Space, a
Render blueprint and a Dockerfile.

Since then, on the working branch: the iceberg option (4 new tests, 19 in all), a 2-page README, and
`docs/deploy.md`.

**Live app:** https://guardian-cm4u.onrender.com/ (Render, free plan). It sleeps after 15 idle minutes, so open it
a minute before judges do.

**Open items at the time of writing:**
- Create the demo-account API key with trading permission, and whitelist the server's IP if Delta asks.
- Set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` on the host.
- Give the judges access to the repository.

A 16-minute voiced video walks through the same material, chapter by chapter.
