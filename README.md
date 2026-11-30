# Herdwise

**Every backtest assumes you trade alone. On a marketplace you never do. Herdwise prices the crowd.**

Entry for the Delta Exchange × Techfest 2026 (IIT Bombay) Algo Trading Innovation Challenge, built for Delta's
Algo Marketplace and Trading Bot. When hundreds of bots send the same order in the same second, they trade against
each other's price. Herdwise finds these crowds ("herds"), shows what the crowd costs on the strategy card before
you subscribe, and can fill an opted-in crowd as one order at one fair price.

![Option trades per second around the top of each hour](docs/hourly-herd-chart.png)

On Delta's real order books, option trades jump about 4× in the first 10 seconds after every hour. On the real
trade tape, same-trade herds (5+ separate taker orders, same option and side, within 2 s) appear at 75% of tops
of the hour against 13% of ordinary minutes. The biggest so far: 62 + 62 buy orders on one BTC straddle in about
3.5 s, in lots of 1 to 10.

![Real herds on Delta's trade tape](docs/real-herds.png)

## What's here

| Folder | Contents |
|---|---|
| `herd/` | `recorder.py` records Delta's public order books and trades over WebSocket. `analyze.py` runs the go/no-go test, written down before any data was recorded. `report_prelim/` has the first result. |
| `proto/` | Working prototype: herd finder (simulated and real tape), crowd forecast, impact model, Herd Route replay, live Herd Route on today's books (dry run or Delta testnet), and a Streamlit demo with a live tab. See [proto/README.md](proto/README.md). |
| `docs/` | Architecture and build plan, demo script with judge Q&A, hackathon plan (Markdown and PDF). |
| `tools/` | `md2pdf.py`: turns the docs into phone-friendly PDFs with headless Edge. |

## Run the demo

```
cd proto
setup.bat           (installs requirements.txt and runs the smoke test)
run_demo.bat        (or: python -m streamlit run app.py)
```

The processed data (`proto/data`) and trained models (`proto/out`) are included, so the demo runs without the raw
recordings. A walkthrough video is in `proto/out/demo.mp4`.

## Honest limits

- About 30 hours of recordings so far (recording continues to 19 Dec); model checks are on held-out data, not
  general results.
- Marketplace subscribers and webhook orders are simulated: only Delta can see the real ones. The real-tape herds
  are herds by behaviour, since the public tape doesn't say who traded.
- The router assumes liquidity comes back 5 s after our own orders take it.
- Testnet order sending is written but not yet run with a real demo-account key.

Idea, architecture direction and fairness rules: Suvansh (TowVansh). Implementation and analysis: Claude Code
(Anthropic's AI coding agent).
