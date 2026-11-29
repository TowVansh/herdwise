# Herdwise

**Every backtest assumes you trade alone. On a marketplace you never do. Herdwise prices the crowd.**

Entry for the Delta Exchange × Techfest 2026 (IIT Bombay) Algo Trading Innovation Challenge, built for Delta's
Algo Marketplace and Trading Bot. When hundreds of bots send the same order in the same second, they trade against
each other's price. Herdwise finds these crowds ("herds"), shows what the crowd costs on the strategy card before
you subscribe, and can fill an opted-in crowd as one order at one fair price.

![Option trades per second around the top of each hour](docs/hourly-herd-chart.png)

On Delta's real order books, option trades jump about 4× in the first 10 seconds after every hour (21-22 Nov 2026).

## What's here

| Folder | Contents |
|---|---|
| `herd/` | `recorder.py` records Delta's public order books and trades over WebSocket. `analyze.py` runs the go/no-go test, which was written down before any data was recorded. `report_prelim/` has the first result. |
| `proto/` | Working prototype: herd detection, crowd forecast, impact model, Herd Route replay, and a Streamlit demo. See [proto/README.md](proto/README.md). |
| `docs/` | Architecture and build plan, demo script with judge Q&A (Markdown and PDF). |
| `tools/` | `md2pdf.py`: turns the docs into phone-friendly PDFs with headless Edge. |

## Run the demo

```
cd proto
pip install numpy pandas pyarrow scikit-learn lightgbm streamlit matplotlib
run_demo.bat        (or: python -m streamlit run app.py)
```

The processed data (`proto/data`) and trained models (`proto/out`) are included, so the demo runs without the raw
recordings. A 95-second walkthrough is in `proto/out/demo.mp4`.

## Honest limits

- About 2 days of recorded data; model checks are on held-out hours, not general results.
- Marketplace subscribers and webhook orders are simulated: only Delta can see the real ones.
- The router assumes liquidity comes back 5 s after our own orders take it.

Idea, architecture direction and fairness rules: Suvansh (TowVansh). Implementation and analysis: Claude Code
(Anthropic's AI coding agent).
