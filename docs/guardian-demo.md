# Guardian: 7-minute demo script and judge Q&A

Every number on screen is computed live from Delta's APIs, so it changes with the market. Say what the screen
shows, not the numbers below.

## Before you start (10 minutes ahead)

- Open the live app link. Check the header chips:
  - **Live data · Delta India · WebSocket** should be green.
  - **Orders · Delta testnet · own API key** should be green. If it says "simulation", the server has no testnet
    key: set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` on the host and restart.
- Press **Close all positions** so the testnet account starts flat.
- Guardian trades the next daily expiry with at least 12 hours left. Closer to expiry the options are nearly worthless and the spread alone breaks any normal limit.
- If you can choose the slot, start at about **:55**, so you can arm an order for :00 during the demo.
- Backup: the same app runs locally (`uvicorn guardian.app:app`). On a projector, use the **Light** toggle.

## The demo

| # | Do | Say |
|---|---|---|
| 1 | Point at the header and the "Why we trust the model" panel | "On Delta's real tape, same-trade herds hit 75% of tops of the hour, against 13% of ordinary minutes. That's copy trading: hundreds of subscribers sending the same order in the same second. Their backtests assumed they traded alone." |
| 2 | Preset **Hourly ETH strangle · 400 copies** | "Riya follows a strategy that sells an ETH strangle every hour. This is her order: 100 contracts a leg, with 400 other copies, and she accepts at most 3% from fair price." |
| 3 | Section 2: tiles, cost chart, leg meters | "Guardian reads both legs' live books on Delta India, and the live trade tape on the right. The model prices the whole crowd. On average it costs this much, but the last copies pay this much. Each meter shows how much of the book inside her limit the crowd uses." |
| 4 | Section 3 | "Decision and reasons. The AI only prices; fixed rules decide. Here every copy gets the same share now, and the rest goes in clips five seconds apart. Each order is a limit order inside her limit." |
| 5 | **Send with Guardian** | "These are real orders on Delta's testnet, signed with our key: watch them fill clip by clip. Then she gets a brief: what happened, what Guardian did, and why." |
| 6 | Hand the keyboard over: move **Copies** to 2,000 | "Now the strategy goes viral. The crowd is several times what the book holds inside her limit: BLOCK. Nothing is sent, and the strategy card says 'capacity full'." |
| 7 | Preset **Market maker pulls the calls**, then **Send** | "One leg's book empties at the top of the hour. Guardian sells the puts it can, cancels the calls it can't, and flattens the leftover delta on the perpetual. Nobody is left holding one leg naked." |
| 8 | **Value for Delta** panel | "For Delta: subscribers keep their returns, so they stay. Capacity tells Delta how far each strategy can grow. Every contract sent still pays Delta's fee, computed from Delta's own fee rates." |
| 9 | If near :00, **Arm for the top of the hour** | "Armed: at :00 on Delta's clock Guardian decides on the live book and acts, alongside the real herd you can see arriving on the chart." |

## Questions judges will ask

**"Is the model real, or a formula?"**
Both, on purpose. The baseline is a plain walk of the live book (arithmetic). The model is three LightGBM quantile
models trained on our recordings of Delta's books. They learn how a crowd's cost changes between the book you see
and the book at the firing. On held-out hours, the P10-P90 range held 91% of real costs, and the P50 beat the
plain walk (0.128 vs 0.137 points). The rules that move money are fixed, so they are predictable and auditable.

**"Where does the crowd size come from?"**
It's an input, because only Delta can see Marketplace subscriptions. Inside Delta it would come straight from the
copy engine. The live monitor shows herds by behaviour: many separate orders, same option, same side, within 2 s.

**"Testnet prices differ from Delta India's. Is the decision still meaningful?"**
The decision runs on Delta India's live books. On the testnet, each limit is set at the same distance from fair
price on the testnet's own book, so a 2% limit means 2% there too.

**"Why not just send everything and let the book sort it out?"**
Because the last copies pay more than the first for the same trade, purely because of their place in the queue.
Guardian gives every copy the same share at the same limit, and never chases: what doesn't fill is cancelled.

**"Doesn't blocking orders cost Delta volume?"**
A block is per firing and only when the crowd is far over capacity. Capped at capacity, the strategy still trades,
and the panel shows the fees Delta earns there. Subscribers who keep their returns keep trading next month.

**"What about iceberg orders?"**
Delta's order API has no iceberg flag (we checked its API schema), so Guardian builds one: under Execution rules,
"Iceberg" rests the part over capacity as post-only tips, no worse than the limit, a fifth shown at a time and
refreshed as each fills, for up to 20 s, then cancels the rest. It pays no spread and hides the crowd's size, but it
fills only if someone trades against it, which is why clips are the default: copy traders expect to trade at the
firing. In a simulation, a resting tip counts as filled only from real Delta trades at or through its price.

**"Why hedge with the perpetual?"**
Its book is far deeper than any option's, so a few contracts of delta cost almost nothing. Guardian sizes the hedge
on the real fills, only for the unmatched part of the legs.

**"Could Delta ship it?"**
Yes. It uses only public market data and the standard order API (limit, immediate or cancel, reduce-only). No new
infrastructure: Delta's copy engine already sends these orders; Guardian decides their size and timing.

**"How much data was the model trained on?"**
About 30 hours of recordings from November, with clean tops of the hour; results are checked on held-out hours.
Books are deeper now, and the features are relative to depth. Retraining is one command (`proto/refresh_all.bat`).
