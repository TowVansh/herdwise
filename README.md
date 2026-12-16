# Guardian: a crowd-aware order guard for Delta Exchange

**When hundreds of copy-trading bots send the same order in the same second, they trade against each other's
price. Guardian checks each such order against the herd before it reaches Delta's book, then places, resizes, hedges
or blocks it, and says why.**

Prototype for the Delta Exchange × Techfest 2026 Algo Trading Innovation Challenge, running the core journey of our
Round 1 idea (Herdwise) on Delta's real APIs. **Live app:** _add the deployed link here_ · **Demo script and judge
Q&A:** [docs/guardian-demo.md](docs/guardian-demo.md)

**The problem, on Delta's own data.** On our recordings of Delta's public trade tape (Nov 2026), same-trade herds
hit **75% of tops of the hour vs 13% of ordinary minutes**. A herd here means 5+ separate taker orders, same option
and side, within 2 s. The biggest was 46 + 47 buy orders on one BTC straddle in about 2 s, in lots of 1 to 10.
Every subscriber's backtest assumed they traded alone; live, the last copies fill worse than the first.

## The trader's journey

1. **The order.** A Marketplace strategy fires at the top of the hour: say, sell an ETH strangle, 100 contracts per
   leg, with 400 other copies. The trader sets the worst price they accept (for example 2% from fair price).
2. **What Guardian detects, live from Delta India.** Both legs' books, greeks and IV, the perpetual's book, option
   trades per second, herds on the public tape, and the countdown to the firing.
3. **What the AI predicts.** The cost of the whole crowd at the firing (P10/P50/P90), what the last copies would pay,
   and the capacity inside the trader's limit.
4. **The decision and why:** PLACE, RESIZE, HEDGE or BLOCK, in plain words, with the exact orders.
5. **The action.** Signed orders through Delta's API with our own key (testnet, demo money), then a brief for the
   trader. **Arm for the top of the hour** waits for :00 on Delta's clock and acts with the real herd.

Judges can change the size, copies, limit, coin, structure, side, timing and market scenario (live book, thin book,
calls pulled) and watch the decision change.

| Decision | When | What Guardian sends |
|---|---|---|
| **PLACE** | The model's P90 cost for the whole crowd is inside the limit, and both legs' books hold it | Every copy at once |
| **RESIZE** | The crowd is bigger than the book takes inside the limit | Every copy gets the same share now (capacity ÷ crowd); the rest in up to 4 more clips 5 s apart, or dropped |
| **HEDGE** | One leg's book is thin and the trader chose "fill each, hedge" | Each leg fills what its book allows; the unmatched delta is flattened on the perpetual |
| **BLOCK** | No two-sided book, the spread alone breaks the limit, or more than 5 clips needed | Nothing: "capacity full" for this firing |

Every option order is a limit order, immediate or cancel, so no copy fills beyond the trader's limit. After each
run Guardian checks the real fills and hedges any uneven legs, so nobody is left holding one leg naked.

## The AI and the rules

- **Impact model** (trained in `proto/impact.py`, served live by `guardian/model.py`). Three LightGBM quantile
  models trained on our recordings of Delta's books. They learn how a crowd's cost changes between the book you see
  and the book at the firing. Inputs include crowd ÷ depth, spread, premium, time to expiry, the top-of-hour flag
  and realised volatility.
  - On held-out hours, P10-P90 held **91%** of real costs (target 80%).
  - P50 error was **0.128 vs 0.137** points for a plain walk of the book.
- **Herd detection** (`guardian/feed.py`): Delta's WebSocket trade feed, with the burst definition of the Round 1
  study.
- **Fixed rules decide; the model only prices** (`guardian/engine.py`). The limit is split across the legs (each
  gets its half-spread plus an equal share of the rest), and every copy gets the same share of every clip.

**Delta APIs used.**
- Delta India, live: `/v2/tickers`, `/v2/l2orderbook`, `/v2/products` (fee rates), `/v2/trades`, `/v2/settings`
  (clock), and the WebSocket `all_trades` and `v2/ticker` channels.
- Testnet, with our own HMAC-signed key: `POST /v2/orders` (limit IOC, reduce-only closes), `/v2/positions/margined`,
  `/v2/wallet/balances`, `/v2/orders`. Signed calls refuse any host but the testnet.

## Value for Delta: the prototype's own numbers

Live output at 11:55 UTC on 16 Dec 2026, ETH strangle, 2% limit. Crowd size is an input.

| Scenario | Decision | What the app computed |
|---|---|---|
| 400 copies sell (20,100 per leg) | RESIZE, 79% now | At once: 1.49% vs fair (1.31% alone), last copies 2.15% |
| 600 copies buy (30,100 per leg) | RESIZE, 34% now | At once: 3.82%, last copies 8.38%; clips keep **~$159 a firing** with subscribers |
| 2,000 copies sell (100,100 per leg) | BLOCK | Last copies 9.7%; **$627** herd cost avoided; at capacity Delta still earns **$218 a firing** in fees |
| Calls pulled (4% depth) | HEDGE | Sells the puts it can, cancels the calls, sells ~24 ETHUSD to flatten |

- **Retention.** Subscribers' live results stay close to the backtest; in the buy case that is ~$114K a month kept
  for one strategy's subscribers (24 firings a day).
- **Fairness.** Today the last copies pay points more than the first for the same trade. Guardian gives every copy
  the same share at the same limit.
- **Volume.** Capacity tells Delta how far each strategy can grow inside a given cost, so it can list more
  strategies instead of overfilling one. Fees use Delta's own rates ($55 for the 400-copy firing).
- **Shippable.** Public market data plus the standard order API. Delta's copy engine already sends these orders;
  Guardian sets their size and timing.

## Run it

```
pip install -r guardian/requirements.txt
uvicorn guardian.app:app --port 8000          # open http://localhost:8000
python -m pytest guardian/tests -q            # 15 offline tests
```

- **Real testnet orders.** Set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET`: a key with trading permission from
  Delta's demo account. If the header shows `ip_not_whitelisted_for_api_key`, it names the server IP to add to the
  key. Without a key, Guardian still decides on live data and simulates the orders on the live book, labelled
  on screen.
- **No WebSocket** (some proxies): set `GUARDIAN_FEED=rest` to poll public trades instead.
- **Deploy (Hugging Face Space, free).** With a write token from huggingface.co (Settings > Access Tokens):
  `py -m pip install huggingface_hub`, then `py deploy/push_to_hf_space.py <hf-username>/guardian`. If
  `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` are set in that shell, they become Space secrets. The app is at
  `https://<hf-username>-guardian.hf.space` a few minutes later. Or use `render.yaml` on Render (fixed outbound IPs).

## Honest limits

- **Crowd size is an input.** Only Delta sees subscriptions; the tape shows herds by behaviour, not by account.
- **Orders go to the testnet.** Its prices differ from Delta India's, so each limit is set as the same distance from
  fair price on the testnet's own book.
- **The model has about 30 hours of November recordings.** It is checked on held-out hours, not a general result.
  Books are deeper now, but the inputs are relative to depth.
- **Clips 5 s apart assume the book refills**, as in the Round 1 replay. The market scenario thins the book for the
  decision only.

**Repository.**
- `guardian/`: this app (API client, herd feed, model, decision rules, executor, front end, tests).
- `proto/`: Round 1 models and replays ([proto/README.md](proto/README.md)).
- `herd/`: the order-book recorder and go/no-go test.
- `docs/`: architecture, the Round 1 README, the demo script.

Team Bulls and Beers. Idea, architecture direction and fairness rules: Suvansh (TowVansh).
