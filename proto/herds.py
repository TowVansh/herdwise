"""Herdwise prototype, step 2: find herds in order flow and score the finder against known answers.

Marketplace copies and webhook orders are only visible to Delta, so the flow is simulated. Two tests:
- easy: clean herds far apart in time, no decoys;
- hard: mixed sizes, two strategies with different names doing the same strangle (a hidden herd), a webhook herd
  with 0-2 s delays, a herd on the same strike 3 s after another, and decoy orders that look similar but are not
  the same trade.
Score: adjusted Rand index (ARI). Decoys and points the finder calls noise each count as their own group.

Usage: py herds.py     writes proto/out/herds.json and proto/out/herds.png
"""
import json
import os

import numpy as np
from sklearn.cluster import HDBSCAN
from sklearn.metrics import adjusted_rand_score

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
SPOT = {"BTC": 60000.0, "ETH": 1670.0}
STEP = {"BTC": 200.0, "ETH": 20.0}
# Fingerprint scales: orders closer than these count as "the same trade at the same moment".
T_SCALE_S, DIST_SCALE_PCT, CAT_SCALE = 1.0, 0.5, 100.0


def strike(u, pct):
    return round(SPOT[u] * (1 + pct / 100) / STEP[u]) * STEP[u]


def herd(rng, label, sources, n, u, legs, side, t, delay, sizes, member0):
    """n members; each sends one order per leg within `delay` seconds of t (copy or webhook delay)."""
    rows = []
    for i in range(n):
        dt, size = rng.uniform(0, delay), int(rng.integers(sizes[0], sizes[1] + 1))
        for cp, pct in legs:
            rows.append({"t": t + dt + rng.uniform(0, 0.05), "u": u, "cp": cp, "strike": strike(u, pct), "side": side,
                         "size": size, "source": sources[i % len(sources)], "member": member0 + i,
                         "truth": f"{label}/{cp}"})
    return rows


def decoys(rng, n, t_max, member0, near=None):
    rows = []
    for i in range(n):
        u = "ETH" if near or rng.random() < 0.6 else "BTC"
        cp, pct = (near if near and rng.random() < 0.5 else
                   (rng.choice(["P", "C"]), rng.uniform(-4, 4)))
        side = rng.choice(["sell", "buy"])
        rows.append({"t": rng.uniform(0, t_max), "u": u, "cp": cp, "strike": strike(u, pct), "side": side,
                     "size": int(rng.integers(1, 30)), "source": f"user{member0 + i}", "member": member0 + i,
                     "truth": f"decoy{i}"})
    return rows


def scenario(kind, seed=7):
    rng = np.random.default_rng(seed)
    strangle = [("P", -2.5), ("C", 2.5)]
    if kind == "easy":
        rows = herd(rng, "A", ["Alpha Strangle"], 150, "ETH", strangle, "sell", 0, 0.5, (5, 5), 0)
        rows += herd(rng, "B", ["webhook:EMA cross"], 200, "ETH", [("C", 1.0)], "buy", 30, 0.5, (5, 5), 1000)
        rows += herd(rng, "D", ["BTC Straddle Pro"], 60, "BTC", [("C", 0.0), ("P", 0.0)], "buy", 60, 0.5, (2, 2), 2000)
        return rows
    rows = herd(rng, "A", ["Alpha Strangle", "Theta Bot Pro"], 180, "ETH", strangle, "sell", 0, 0.5, (1, 20), 0)
    rows += herd(rng, "B", ["webhook:EMA cross"], 300, "ETH", [("C", 1.0)], "buy", 0, 2.0, (1, 50), 1000)
    rows += herd(rng, "C", ["Put Seller X"], 80, "ETH", [("P", -2.0)], "sell", 3.0, 0.5, (1, 10), 2000)  # same strike as A's put
    rows += herd(rng, "D", ["BTC Straddle Pro"], 40, "BTC", [("C", 0.0), ("P", 0.0)], "buy", 1.0, 0.5, (1, 5), 3000)
    rows += decoys(rng, 150, 10, 4000)
    rows += decoys(rng, 40, 10, 5000, near=("P", -2.5))   # same strike as herd A's put, random side and time
    return rows


def fingerprint(rows):
    return np.array([[CAT_SCALE * (r["u"] == "ETH"), CAT_SCALE * (r["cp"] == "C"), CAT_SCALE * (r["side"] == "sell"),
                      (r["strike"] / SPOT[r["u"]] - 1) * 100 / DIST_SCALE_PCT, r["t"] / T_SCALE_S] for r in rows])


def burst_core(times, window=2.0, pad=0.5):
    """Indices (into times) of the densest `window`-second burst, padded; a herd fires together, decoys don't."""
    order = np.argsort(times)
    ts_ = np.asarray(times)[order]
    best, lo = (0, 0, 0), 0
    for hi in range(len(ts_)):
        while ts_[hi] - ts_[lo] > window:
            lo += 1
        if hi - lo + 1 > best[0]:
            best = (hi - lo + 1, ts_[lo], ts_[hi])
    return [int(i) for i in order if best[1] - pad <= times[i] <= best[2] + pad]


def find_herds(rows, min_size=5):
    labels = HDBSCAN(min_cluster_size=min_size, min_samples=3, cluster_selection_epsilon=0.5,
                     copy=True).fit_predict(fingerprint(rows))
    # Keep only the time burst of each cluster: orders on the same strike spread over many seconds are not a herd.
    for c in set(labels) - {-1}:
        idx = np.where(labels == c)[0]
        core = {idx[i] for i in burst_core([rows[i]["t"] for i in idx])}
        for i in idx:
            if i not in core or len(core) < min_size:
                labels[i] = -1
    herds = []
    for c in sorted(set(labels) - {-1}):
        idx = np.where(labels == c)[0]
        rs = [rows[i] for i in idx]
        srcs = sorted({r["source"] for r in rs if not r["source"].startswith("user")})
        herds.append({"id": int(c), "u": rs[0]["u"], "leg": rs[0]["cp"], "strike": rs[0]["strike"], "side": rs[0]["side"],
                      "t_from": round(min(r["t"] for r in rs), 2), "t_to": round(max(r["t"] for r in rs), 2),
                      "members": len(rs), "contracts": int(sum(r["size"] for r in rs)), "sources": srcs,
                      "hidden": len(srcs) >= 2, "member_ids": {r["member"] for r in rs}})
    # Join legs of one structure: clusters whose members are mostly the same people.
    group = {h["id"]: h["id"] for h in herds}
    for a in herds:
        for b in herds:
            if a["id"] < b["id"] and len(a["member_ids"] & b["member_ids"]) >= 0.5 * min(len(a["member_ids"]), len(b["member_ids"])):
                group[b["id"]] = group[a["id"]]
    for h in herds:
        h["structure"] = int(group[h["id"]])
        del h["member_ids"]
    return labels, herds


def score(rows, labels):
    truth = [r["truth"] if not r["truth"].startswith("decoy") else f"{r['truth']}#" for r in rows]
    pred = [str(l) if l != -1 else f"noise{i}" for i, l in enumerate(labels)]
    return adjusted_rand_score(truth, pred)


def plot(rows, labels, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 4.5))
    eth = [i for i, r in enumerate(rows) if r["u"] == "ETH"]
    x = [rows[i]["t"] for i in eth]
    y = [(rows[i]["strike"] / SPOT["ETH"] - 1) * 100 + (0.15 if rows[i]["side"] == "sell" else -0.15) for i in eth]
    c = [labels[i] for i in eth]
    noise = [k for k, v in enumerate(c) if v == -1]
    ax.scatter([x[k] for k in noise], [y[k] for k in noise], s=8, c="#bbbbbb", label="not a herd")
    herd_pts = [k for k, v in enumerate(c) if v != -1]
    ax.scatter([x[k] for k in herd_pts], [y[k] for k in herd_pts], s=10, c=[c[k] for k in herd_pts], cmap="tab10")
    ax.set_xlabel("seconds")
    ax.set_ylabel("ETH strike vs spot, % (sells drawn slightly above buys)")
    ax.set_title("Herds found in one 10-second window of simulated ETH option orders")
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=110)


def main():
    os.makedirs(OUT, exist_ok=True)
    res = {}
    for kind in ("easy", "hard"):
        rows = scenario(kind)
        labels, herds = find_herds(rows)
        truth = {r["truth"] for r in rows if not r["truth"].startswith("decoy")}
        found, false = 0, []
        for c in set(labels) - {-1}:
            members = [rows[i]["truth"] for i in range(len(rows)) if labels[i] == c]
            top = max(set(members), key=members.count)
            size_true = sum(1 for r in rows if r["truth"] == top)
            if top in truth and members.count(top) >= 0.8 * size_true and members.count(top) >= 0.8 * len(members):
                found += 1
            else:
                false.append(len(members))
        res[kind] = {"orders": len(rows), "ari": round(score(rows, labels), 3), "true_herd_legs": len(truth),
                     "found": found, "false_herds": len(false), "largest_false_herd": max(false, default=0), "herds": herds}
        if kind == "hard":
            plot(rows, labels, os.path.join(OUT, "herds.png"))
            # self-check: the hidden herd (two strategy names, one trade) must come out as one herd per leg
            assert any(h["hidden"] and set(h["sources"]) >= {"Alpha Strangle", "Theta Bot Pro"} for h in herds), "hidden herd missed"
    json.dump(res, open(os.path.join(OUT, "herds.json"), "w"), indent=1)
    for kind, r in res.items():
        print(f"{kind}: {r['orders']} orders, ARI {r['ari']}, true herd legs found {r['found']}/{r['true_herd_legs']}, "
              f"false herds {r['false_herds']} (largest {r['largest_false_herd']} orders)")
        for h in r["herds"]:
            print(f"   {h['u']} {h['leg']} {h['strike']:g} {h['side']} t {h['t_from']}-{h['t_to']} s, {h['members']} orders, "
                  f"{h['contracts']} contracts, structure {h['structure']}, sources {h['sources']}{' HIDDEN HERD' if h['hidden'] else ''}")


if __name__ == "__main__":
    main()
