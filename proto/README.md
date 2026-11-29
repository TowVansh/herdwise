# Herdwise prototype

Runs on Delta Exchange's recorded public order books (`../herd/data`, from `../herd/recorder.py`). Marketplace
subscriptions and webhook orders are simulated, because only Delta can see them.

## Run

```
py extract.py      # one pass over the recordings -> data/  (about 6 min per day of data)
py herds.py        # herd detection test -> out/herds.json, out/herds.png
py impact.py       # impact model (LightGBM P10/P50/P90) -> out/impact_*.txt, impact_metrics.json, impact_calibration.png
py router.py       # Herd Route replay on recorded books -> out/router.json
py forecast.py     # crowd-size forecast on simulated subscriber histories -> out/forecast.json, forecast.png
py smoke_test.py   # runs the demo app headless once
py record_demo.py  # screenshots of every tab (out/shots/) and a walkthrough video (out/demo.mp4)
run_demo.bat       # the demo in the browser (http://localhost:8501)
```

Needs Python 3.11+, numpy, pandas, pyarrow, scikit-learn 1.3+ (HDBSCAN), lightgbm, streamlit, matplotlib.

## What each part shows (first run, 27 Nov 2026, data 21-22 Nov)

| Part | Result |
|---|---|
| Detect (`herds.py`) | Hard simulated test (1,010 orders in 10 s, decoys on the same strikes, a hidden herd under two strategy names, a herd 3 s after another): ARI 0.993, all 6 true herd legs found, hidden herd found. 7 false herds of 5-9 orders where random decoys piled up on one strike. Easy test: ARI 1.0. |
| Price (`impact.py`) | Predicts the cost at the firing from the book 60 s before. On the held-out last 6 hours: P10-P90 range held the real cost 90% of the time (target 80%, so the range is a bit wide); P50 error 0.160 points of premium vs 0.176 for the plain book walk (9% better), 0.403 vs 0.434 on ETH crowds of 5,000+. |
| Route (`router.py`) | 49 recorded hours and half hours. At 5,000 contracts per leg on an ETH strangle sell, members who arrive last pay a median 4.4 points of premium more than the first. Herd Route gives all of them one price and saves a median 0.26 points (helped in 69% of cases). At 20,000 contracts the saving is 0.2-5.1 points on ETH and 0.5-0.8 on BTC strangles. Below 5,000 on BTC it saves nothing, so the rule "route only if saving > waiting cost" keeps it off. |
| Forecast (`forecast.py`) | Simulated subscriber histories (8 strategies, 90 days, one starts trending on day 60). Poisson LightGBM with yesterday's herd as offset. Walk-forward on days 60-89: error 9.1 copies vs 19.9 for "same as yesterday"; 90% inside P10-P90; follows the homepage surge. |
| Show (`app.py`) | Card with a crowd slider, P10-P90 cost, crowd-adjusted profit and capacity meter; hidden-herd view; router comparison; stress exit; calibration chart; evidence chart. |

## Assumptions to say out loud

- Crowd sizes are inputs (no Marketplace subscriber data yet).
- Router: liquidity our own orders take comes back after 5 s (`REFILL_S` in router.py). Not measurable from public data.
- Stress exit: a built book (less depth, wider prices), not a measured crash.
- Two days of history: the model check is "held-out last 6 hours", not a general result. Re-run all steps after more
  recording days.
- Forecast runs on simulated subscriber histories; with Delta's real ones it is the same code.
- Not built: live order sending on Delta's testnet (planned for the 72-hour build).
