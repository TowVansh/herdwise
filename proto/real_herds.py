"""Herds on Delta's REAL public trade tape: the same trade, same side, many times within seconds.

Public trades show the symbol, size, time and which side was the taker (buyer_role / seller_role), not who traded.
A herd leaves a mark anyway: many identical taker trades on one option inside a couple of seconds.

For every top of the hour in the recordings (and the same seconds at control minutes T -11, -7, -3, +3, +7, +11),
this looks at option trades in [T, T+10 s) on the next daily expiry and counts "same-trade bursts": at least
BURST_N taker trades on one symbol and one side within BURST_S seconds. It also runs the herd finder from herds.py
on the real trades of the busiest top of the hour, for the demo picture.

Usage: py real_herds.py      reads data/trades.parquet + data/span.json, writes out/real_herds.json and out/real_herds.png
"""
import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import herds

HERE = os.path.dirname(os.path.abspath(__file__))
DATA, OUT = os.path.join(HERE, "data"), os.path.join(HERE, "out")
US = 1_000_000
BURST_N, BURST_S, WINDOW_S = 5, 2.0, 10
CONTROLS = (-11, -7, -3, 3, 7, 11)


def next_daily_expiry(t_us):
    t = datetime.fromtimestamp(t_us / US, timezone.utc)
    e = t.replace(hour=12, minute=0, second=0, microsecond=0)
    return (e + timedelta(days=1) if t >= e else e).strftime("%d%m%y")


def bursts(w, t_ref):
    """Same-trade bursts in one window. Trades with the same timestamp are one taker order sweeping several
    resting orders, so a burst counts distinct taker orders (timestamps), not trades."""
    out = []
    for (sym, side), g in w.groupby(["sym", "taker"]):
        orders = g.groupby("t")["size"].sum().sort_index()
        t = orders.index.to_numpy() / US
        if len(t) < BURST_N:
            continue
        lo, best = 0, (0, 0, 0)
        for hi in range(len(t)):
            while t[hi] - t[lo] > BURST_S:
                lo += 1
            if hi - lo + 1 > best[0]:
                best = (hi - lo + 1, lo, hi)
        if best[0] >= BURST_N:
            sel = orders.iloc[best[1]:best[2] + 1]
            out.append({"sym": sym, "side": side, "orders": int(best[0]), "contracts": float(sel.sum()),
                        "from_s": round(float(t[best[1]] - t_ref / US), 2), "to_s": round(float(t[best[2]] - t_ref / US), 2),
                        "sizes": sorted({int(x) for x in sel})[:8]})
    return out


def two_leg(bs):
    """A call burst and a put burst on the same side at overlapping times: a straddle or strangle herd."""
    pairs = []
    for a in bs:
        for b in bs:
            if a["sym"][0] == "C" and b["sym"][0] == "P" and a["side"] == b["side"] and a["sym"][2:5] == b["sym"][2:5] \
                    and a["from_s"] <= b["to_s"] and b["from_s"] <= a["to_s"]:
                pairs.append({"call": a["sym"], "put": b["sym"], "side": a["side"], "orders": [a["orders"], b["orders"]],
                              "contracts": [a["contracts"], b["contracts"]], "from_s": min(a["from_s"], b["from_s"]),
                              "to_s": max(a["to_s"], b["to_s"])})
    return pairs


def main():
    os.makedirs(OUT, exist_ok=True)
    tr = pd.read_parquet(os.path.join(DATA, "trades.parquet"))
    if "taker" not in tr.columns:
        raise SystemExit("trades.parquet has no taker side: run extract.py again")
    tr = tr[tr.sym.str.match(r"^[CP]-(BTC|ETH)-") & (tr.taker != "")].copy()
    tr["exp"] = tr.sym.str.split("-").str[3]
    span = json.load(open(os.path.join(DATA, "span.json")))
    gaps = span["gaps"]
    t_sorted = tr.sort_values("t").reset_index(drop=True)
    times = t_sorted.t.to_numpy()

    def window(T):
        a, b = np.searchsorted(times, T), np.searchsorted(times, T + WINDOW_S * US)
        w = t_sorted.iloc[a:b]
        return w[w.exp == next_daily_expiry(T)]

    def clean(T):
        return not any(x < T + (WINDOW_S + 2) * US and y > T - US for x, y in gaps)

    first = (span["t0"] // (3600 * US) + 1) * 3600 * US
    rows = []
    for T in range(first, span["t1"] - 12 * 60 * US, 3600 * US):
        ctrl = [T + k * 60 * US for k in CONTROLS]
        if not clean(T) or sum(clean(c) for c in ctrl) < 4:
            continue
        ev = bursts(window(T), T)
        cs = [bursts(window(c), c) for c in ctrl if clean(c)]
        rows.append({"T": T, "utc": datetime.fromtimestamp(T / US, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                     "event_bursts": len(ev), "event_burst_orders": sum(b["orders"] for b in ev),
                     "event_two_leg_herds": len(two_leg(ev)),
                     "control_bursts_mean": float(np.mean([len(c) for c in cs])),
                     "control_windows_with_burst": float(np.mean([len(c) > 0 for c in cs])),
                     "control_two_leg_mean": float(np.mean([len(two_leg(c)) for c in cs])),
                     "top": sorted(ev, key=lambda b: -b["orders"])[:3], "pairs": two_leg(ev)})
    if not rows:
        raise SystemExit("no clean top-of-hour windows")
    df = pd.DataFrame(rows)
    res = {"definition": f">= {BURST_N} separate taker orders (distinct timestamps), same option and side, within "
                         f"{BURST_S:g} s, in the first {WINDOW_S} s after the minute",
           "tops_of_hour": len(df),
           "share_of_tops_of_hour_with_a_burst": round(float((df.event_bursts > 0).mean()), 3),
           "share_of_control_minutes_with_a_burst": round(float(df.control_windows_with_burst.mean()), 3),
           "bursts_per_top_of_hour": round(float(df.event_bursts.mean()), 2),
           "bursts_per_control_minute": round(float(df.control_bursts_mean.mean()), 2),
           "two_leg_herds_per_top_of_hour": round(float(df.event_two_leg_herds.mean()), 2),
           "two_leg_herds_per_control_minute": round(float(df.control_two_leg_mean.mean()), 2),
           "biggest": sorted(([r["utc"], b] for r in rows for b in r["top"]), key=lambda x: -x[1]["orders"])[:8],
           "biggest_two_leg": sorted(([r["utc"], p] for r in rows for p in r["pairs"]), key=lambda x: -sum(x[1]["orders"]))[:6],
           "rows": [{k: v for k, v in r.items() if k not in ("top", "pairs")} for r in rows]}

    # The herd finder from herds.py on the busiest real top of the hour (no sources on the public tape).
    busiest = max(rows, key=lambda r: r["event_burst_orders"])
    w = window(busiest["T"])
    recs = []
    for i, r in enumerate(w.itertuples(index=False)):
        _, u, k, _ = r.sym.split("-")
        recs.append({"t": (r.t - busiest["T"]) / US, "u": u, "cp": r.sym[0], "strike": float(k), "side": r.taker,
                     "size": int(r.size), "source": "public tape", "member": i, "truth": ""})
    if recs:
        labels, found = herds.find_herds(recs)
        res["busiest_top_of_hour"] = {"utc": busiest["utc"], "trades": len(recs),
                                      "herds_found": [{k: h[k] for k in ("u", "leg", "strike", "side", "t_from", "t_to",
                                                                          "members", "contracts")} for h in found]}
        plot(recs, labels, busiest["utc"], os.path.join(OUT, "real_herds.png"))
    json.dump(res, open(os.path.join(OUT, "real_herds.json"), "w"), indent=1, default=float)
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1, default=float))


def plot(recs, labels, when, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 4))
    for i, r in enumerate(recs):
        y = f"{r['u']} {r['strike']:g} {'call' if r['cp'] == 'C' else 'put'}"
        r["y"] = y
    ys = sorted({r["y"] for r in recs})
    pos = {y: i for i, y in enumerate(ys)}
    noise = [i for i, lab in enumerate(labels) if lab == -1]
    herd = [i for i, lab in enumerate(labels) if lab != -1]
    ax.scatter([recs[i]["t"] for i in noise], [pos[recs[i]["y"]] for i in noise], s=14, c="#bbbbbb", label="single trades")
    ax.scatter([recs[i]["t"] for i in herd], [pos[recs[i]["y"]] for i in herd], s=22, c=[labels[i] for i in herd],
               cmap="tab10", label="herd (same trade, same side, same moment)")
    ax.set_yticks(range(len(ys)))
    ax.set_yticklabels(ys, fontsize=7)
    ax.set_xlabel("seconds after the top of the hour")
    ax.set_title(f"Real Delta option trades, {when} UTC: herds found by the same finder")
    ax.legend(fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(path, dpi=110)


if __name__ == "__main__":
    main()
