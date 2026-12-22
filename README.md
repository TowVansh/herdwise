# Guardian: a crowd-aware order guard for Delta Exchange

**When hundreds of copy-trading bots send the same order in the same second, they trade against each other's
price. Guardian checks each such order against the herd before it reaches Delta's book, then places, resizes, hedges
or blocks it, and says why.**

Prototype for the Delta Exchange × Techfest 2026 Algo Trading Innovation Challenge, built on our Round 1 idea
(Herdwise) with Delta's real APIs. **Live app:** https://guardian-cm4u.onrender.com · **Screenshots:** [resize](docs/guardian-resize.png), [hedge](docs/guardian-hedge.png) · **Demo and judge Q&A:**
[docs/guardian-demo.md](docs/guardian-demo.md) · **In depth:** [docs/guardian-team-brief.md](docs/guardian-team-brief.md)

**The problem, on Delta's own data.** On our recordings of Delta's public trade tape (Nov 2026), same-trade herds hit
**75% of tops of the hour vs 13% of ordinary minutes**. A herd is 5+ separate taker orders, same option and side,
within 2 s. The biggest was 46 + 47 buy orders on one BTC straddle in about 2 s. Backtests assume you trade alone;
live, the last copies fill worse than the first.

## The trader's journey

1. **Order.** A strategy fires at the top of the hour: sell an ETH strangle, 100 per leg, with 400 other copies,
   accepting at most 3% from fair price.
2. **Detect.** Live from Delta India: both legs' books, greeks and IV, the perp, option trades per second, herds, and
   the countdown to the firing.
3. **Predict.** The AI prices the whole crowd at the firing (P10, P50, P90): what the last copies pay, and the
   capacity inside the limit.
4. **Decide.** PLACE, RESIZE, HEDGE or BLOCK, in plain words, with the exact orders.
5. **Act.** Signed orders through Delta's API with our key (testnet, demo money), a hedge if the legs fill unevenly,
   and a brief. **Arm** acts at :00 on Delta's clock.

Judges can change every input and the market scenario (live book, thin book, calls pulled) and watch the decision
change.

| Decision | When | What Guardian sends |
|---|---|---|
| **PLACE** | The P90 cost of the crowd is inside the limit and both books hold it | Every copy, now |
| **RESIZE** | The crowd is bigger than the book takes inside the limit | The same share of every copy now; the rest in clips 5 s apart, as an iceberg, or dropped |
| **HEDGE** | One leg's book is thin and the trader chose "fill each, hedge" | What each book allows; the gap hedged on the perp |
| **BLOCK** | No two-sided book, the spread alone breaks the limit, or more than 5 clips needed | Nothing: "capacity full" |

**How orders go out.** Every option order is a limit order inside the trader's limit; clips are immediate-or-cancel.
Delta's API has no iceberg flag, so Guardian builds one from post-only tips, a fifth shown at a time, for up to 20 s.
Uneven legs are hedged on the real fills.

## The AI and the rules

**Impact model** (`proto/impact.py`, served by `guardian/model.py`). Three LightGBM quantile models trained on our
recordings of Delta's books learn how a crowd's cost changes between the book you see and the book at the firing.
Inputs include crowd ÷ depth, spread, premium, time to expiry, the hour flag and volatility. On held-out hours,
P10 to P90 held **91%** of real costs (target 80%); the P50's error was **0.128 vs 0.137** points for a plain walk of
the book.

**Herd detection** (`guardian/feed.py`): Delta's WebSocket trade feed, with a REST fallback. **Fixed rules decide;
the model only prices** (`guardian/engine.py`). Each leg gets its half-spread plus an equal share of the rest of the
limit, and every copy gets the same share of every clip.

**Delta APIs.** Live: `/v2/tickers`, `/v2/l2orderbook`, `/v2/products`, `/v2/trades`, `/v2/settings`, and the
WebSocket. Testnet, signed with our key: `/v2/orders` (place, check, cancel), positions and balances. Signed calls go
only to the testnet.

## Value for Delta: the prototype's own numbers

Live output, 16 Dec 2026, ETH strangle, 2% limit:

| Scenario | Decision | What the app computed |
|---|---|---|
| 400 copies sell | RESIZE, 79% now | At once 1.49% vs fair (1.31% alone); last copies 2.15% |
| 600 copies buy | RESIZE, 34% now | Last copies 8.38%; clips keep **~$159 a firing** with subscribers |
| 2,000 copies sell | BLOCK | **$627** herd cost avoided; at capacity Delta still earns **$218 a firing** |
| Calls pulled | HEDGE | Sells the puts it can, cancels the calls, sells ~24 ETHUSD |

**Retention:** ~$114K a month stays with one strategy's subscribers (24 firings a day). **Fairness:** the same share
at the same limit for every copy. **Volume:** capacity shows how far each strategy can grow, and fees use Delta's own
rates. **Shippable:** public data and the standard order API; the copy engine already sends these orders, and
Guardian sets their size and timing.

## Run it

```
pip install -r guardian/requirements.txt
uvicorn guardian.app:app --port 8000          # open http://localhost:8000
python -m pytest guardian/tests -q            # 19 offline tests
```

Real orders: set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` (without them, orders are simulated and labelled).
No WebSocket: `GUARDIAN_FEED=rest`. Deploying: [docs/deploy.md](docs/deploy.md).

**Honest limits.** Crowd size is an input (only Delta sees subscriptions). Orders go to the testnet, where each limit
keeps the same distance from fair on its own book. The model learned from about 30 hours of November data, checked on
held-out hours. Clips assume the book refills within 5 s.

**Repository:** `guardian/` (app and tests), `proto/` (models and replays), `herd/` (recorder), `docs/` (demo
script, brief, deployment).

Team Bulls and Beers. Idea, architecture direction and fairness rules: Suvansh (TowVansh).
