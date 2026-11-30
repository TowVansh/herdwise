# Herdwise prototype

Runs on Delta Exchange's recorded public order books and trades (`../herd/data`, from `../herd/recorder.py`), plus
Delta's live public feed. Marketplace subscriptions and webhook orders are simulated, because only Delta can see them.

## Run

```
setup.bat          # once on a new laptop: installs requirements.txt and runs the smoke test
run_demo.bat       # the demo in the browser (http://localhost:8501)
refresh_all.bat    # rebuilds every result below from the latest recordings (about 10 min per day of data)
```

Step by step:

```
py extract.py      # one pass over the recordings -> data/ (books around each hour, trades with taker side, perp mids)
py impact.py       # impact model (LightGBM P10/P50/P90 on the change from the book walk) -> out/impact_*
py router.py       # Herd Route replay on recorded books, 20 random crowds per minute -> out/router.json
py herds.py        # herd finder on a hard simulated test -> out/herds.json, herds.png
py real_herds.py   # the same finder on Delta's real trade tape -> out/real_herds.json, real_herds.png
py forecast.py     # crowd-size forecast on simulated subscriber histories -> out/forecast.json, forecast.png
py live_route.py ETH strangle sell 20000             # Herd Route on today's live books (dry run, no orders)
py live_route.py ETH strangle sell 50 --testnet      # real IOC child orders on Delta's TESTNET (demo key needed)
py smoke_test.py   # runs the demo app headless once
py record_demo.py  # screenshots of every tab (out/shots/) and a walkthrough video (out/demo.mp4)
```

Testnet mode reads the key from the environment variables `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` (a key made
in Delta's demo account at testnet.delta.exchange). It refuses to send orders to any host but the testnet, and it
signs requests with Delta's clock, because Delta rejects signatures more than 5 s old.

## What each part shows (30 Nov 2026, data 21 Nov to 30 Nov)

| Part | Result |
|---|---|
| Detect, simulated (`herds.py`) | Hard test (1,010 orders in 10 s, decoys on the same strikes, a hidden herd under two strategy names, a herd 3 s after another): ARI 0.993, all 6 true herd legs found. 7 false herds of 5-9 orders where decoys piled up on one strike. Easy test: ARI 1.0. |
| Detect, real tape (`real_herds.py`) | Same-trade bursts (5+ separate taker orders, same option and side, within 2 s) at 75% of tops of the hour vs 13% of ordinary minutes (24 hours). Straddle or strangle herds: 1.9 per top of the hour vs 0.09. Biggest: 22 Nov 01:00 UTC, 62 + 62 buy orders on the BTC 60,000 call and put within about 3.5 s, lots of 1-10. |
| Price (`impact.py`) | Predicts the cost at the firing from the book 60 s before. Held-out later data: P10-P90 held 91% of real costs; P50 error 0.128 vs 0.137 points of premium for the plain book walk (7% better; 10% at the top of the hour). |
| Route (`router.py`) | 54 recorded hours and half hours × 20 random crowds. 5,000-contract ETH strangle sell: first-to-last gap 2.5 points (2.1-2.9); Herd Route saves 0.26 points (0.12-0.57), better in 69% of minutes. 20,000-contract ETH strangle buy: saves 3.8 points. BTC below 5,000: no saving, so the rule keeps routing off. |
| Live (`live.py`, `live_route.py`) | Live option trades per second with a countdown to the top of the hour; Herd Route on today's books. 30 Nov: 40,000-contract ETH strangle sell lost 1.8% vs 2.9% for everyone at once; at 5,000 the rule said "send at once". |
| Forecast (`forecast.py`) | Simulated subscriber histories (8 strategies, 90 days, one starts trending on day 60). Poisson LightGBM with yesterday's herd as offset. Walk-forward on days 60-89: error 9.1 copies vs 19.9 for "same as yesterday"; 90% inside P10-P90. |
| Show (`app.py`) | Strategy card with crowd slider, P10-P90 cost, crowd-adjusted profit and capacity meter; herds (simulated and real); forecast; Herd Route; stress exit; calibration; evidence; Live now. |

## Assumptions to say out loud

- Crowd sizes are inputs (no Marketplace subscriber data yet).
- Router: liquidity our own orders take comes back after 5 s (`REFILL_S` in router.py). Not measurable from public data.
- Stress exit: a built book (less depth, wider prices), not a measured crash.
- About 30 hours of recordings so far: model checks are on held-out data, not general results. The recorder runs to 19 Dec.
- The public tape shows the taker side but not who traded: real herds are herds by behaviour.
- Forecast runs on simulated subscriber histories; with Delta's real ones it is the same code.
- Testnet mode is written but not yet run with a real demo-account key.
