# Herdwise: plan for the hackathon (15-18 Dec, IIT Bombay)

Team Bulls and Beers · version of 30 Nov 2026 · shortlist announced 5 Dec

## Where we stand

Already working:

- **Evidence on Delta's real data.**
  - Option trades jump about 4× in the first 10 s after every hour.
  - Same-trade herds show up at 75% of tops of the hour, against 13% of ordinary minutes.
  - The biggest real herd: 62 + 62 buy orders on one BTC straddle in about 3.5 s, in lots of 1 to 10.
- **A demo with 8 tabs:** strategy card, hidden herds (simulated and real), crowd forecast, Herd Route, stress exit, calibration, evidence, and **Live now**. Live now shows Delta's option trades second by second and runs Herd Route on today's books.
- **Three models with checks on held-out data:**
  - herd finder: match score 0.99 on a hard test;
  - impact model: 91% inside its range, 7% better than reading the book;
  - crowd forecast: half the error of "same as yesterday".
- **Testnet code:** `live_route.py --testnet` sends real child orders to Delta's testnet. It has not been run yet, because it needs our demo-account key.
- **The recorder** saves Delta's order books until 19 Dec. The laptop has to stay on, and the recorder needs restarting after every shutdown.

## Before 5 Dec (shortlist)

- Nothing urgent. Keep the recording laptop on.
- Rhythm: check the portal and email on 5 Dec.

## If we're shortlisted (5-14 Dec)

| Who | What | By |
|---|---|---|
| Rhythm | Ask in the portal's Doubts section whether teams may bring code they wrote before the hackathon, and what the judges expect to see. | 6 Dec |
| Suvansh | Make a Delta demo account (testnet.delta.exchange) and an API key with trading on. Run `live_route.py ETH strangle sell 50 --testnet` once, to see real testnet fills. | 8 Dec |
| Shreya | Run `setup.bat` and `refresh_all.bat`. Learn `impact.py`, `herds.py` and `real_herds.py` well enough to explain every line to a judge. | 10 Dec |
| Nirvan | Learn the demo script, and practise the demo twice with a timer (5 minutes). | 12 Dec |
| Everyone | Each person answers 4 of the judge questions in the Q&A sheet out loud, without notes. | 14 Dec |

## The 72 hours

| Hours | Build | Owner |
|---|---|---|
| 0-12 | Set up on site. Run the testnet path end to end. Retrain all models on every recording up to 18 Dec. | Suvansh, Shreya |
| 12-36 | Herd Route on testnet with a simulated crowd of 50 members: one parent order, child orders on real testnet books, one price for all, live in the demo. | Suvansh |
| 12-36 | Real-tape herd finder running live in the demo: herds flagged as they happen at the top of the hour. | Shreya |
| 24-48 | Strategy card mock-up that looks like Delta's own Marketplace card, with the crowd cost, range and capacity meter. | Nirvan |
| 36-60 | Final slides and the 5-minute story. Every number comes from our runs, with its source. | Rhythm |
| 60-72 | Freeze the code. Two full rehearsals. Record a backup video of the final demo. | Everyone |

## Demo day

- If we can choose the time, start the demo at about **:57**, so the top of the hour lands on the Live now tab. Judges watch the burst happen live.
- Open the Live now tab 10 minutes before, so the "typical 10 s" number has history.
- Backup: if the wifi fails, the recorded tabs still work offline, and `out/demo.mp4` shows everything.
- Never claim a number we didn't measure. Simulated parts are labelled on screen; say so out loud.

## Risks

| Risk | What we do |
|---|---|
| Delta's API or wifi is down | Recorded tabs work offline; play the backup video for the live part. |
| Testnet options have no liquidity | Run Herd Route on testnet perps (BTCUSD) instead, and say why. |
| Laptop clock is off | Already handled: testnet orders are signed with Delta's clock. |
| A judge asks "doesn't Delta already do this?" | Q&A sheet: public pages don't say; real herds look like one order per account; the card stands on its own. |
| A judge asks about the 4.4 vs 2.5 points | Q&A sheet: the Round 1 number came from one random crowd; 20 crowds give 2.1-2.9. |

---

*Architecture direction and fairness rules: Suvansh. Write-up, recorder, analysis and prototype code: Claude Code (Anthropic's AI coding agent).*
