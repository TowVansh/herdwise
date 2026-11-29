"""Herdwise prototype, step 4: Herd Route on real recorded books.

For every recorded top-of-the-hour and half-hour minute, a crowd sells (or buys) the same strangle or straddle:
- naive: every member sends a market order 0-2 s after the firing, in random order; early members eat the best prices;
- Herd Route: one parent order per leg, random start 0-5 s, slices every 2 s (each at most half the visible depth
  within 1% of the best price), rest sent at once at 20 s; every member gets the same average price.
Fills walk the real recorded book of that second, minus what our own orders took in the last REFILL_S seconds.
REFILL_S is an assumption (we can't see how the market would refill after our own orders), so it is a parameter.

Usage: py router.py        writes proto/out/router.json and router.png
"""
import gzip
import json
import os
import statistics
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA, OUT = os.path.join(HERE, "data"), os.path.join(HERE, "out")
REFILL_S = 5.0
CROWDS = [1000, 5000, 20000]


def load_books():
    snaps = defaultdict(lambda: defaultdict(dict))  # (M, u, st) -> k -> sym -> (bids, asks)
    with gzip.open(os.path.join(DATA, "books.jsonl.gz"), "rt", encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            snaps[(o["M"], o["u"], o["st"])][o["k"]][o["sym"]] = (o["bids"], o["asks"])
    return snaps


class Replay:
    """One symbol's recorded book by second, minus what our own orders took in the last REFILL_S seconds."""

    def __init__(self, by_k, refill_s=REFILL_S):
        self.by_k, self.keys, self.refill, self.taken = by_k, sorted(by_k), refill_s, []

    def levels(self, t, side):
        k = max([k for k in self.keys if k <= t] or [self.keys[0]])
        bids, asks = self.by_k[k]
        rows = bids if side == "sell" else asks
        out = []
        for px, sz in rows:
            used = sum(s for tt, p, s in self.taken if p == px and t - tt < self.refill)
            if sz - used > 0:
                out.append((px, sz - used))
        return out

    def mid(self, t):
        k = max([k for k in self.keys if k <= t] or [self.keys[0]])
        bids, asks = self.by_k[k]
        return (bids[0][0] + asks[0][0]) / 2

    def fill(self, t, side, q, limit=None):
        got = cost = 0.0
        for px, sz in self.levels(t, side):
            if limit is not None and (px < limit if side == "sell" else px > limit):
                break
            take = min(sz, q - got)
            got, cost = got + take, cost + take * px
            self.taken.append((t, px, take))
            if got >= q - 1e-9:
                break
        return got, cost


def allocate(qty, filled, rng):
    """His fairness rule: everyone gets the same share of their own quantity; whole lots left over go by random draw."""
    total = sum(qty)
    if filled >= total:
        return list(qty)
    base = [int(q * filled // total) for q in qty]
    left = int(filled) - sum(base)
    room = [i for i, q in enumerate(qty) if base[i] < q]
    for i in rng.choice(room, size=left, replace=False) if left else []:
        base[i] += 1
    return base


def crowd(rng, q_total):
    sizes = np.maximum(1, np.round(rng.lognormal(2.0, 1.0, size=400))).astype(int)
    sizes = sizes[np.cumsum(sizes) <= q_total]
    rest = q_total - int(sizes.sum())
    return list(sizes) + ([rest] if rest > 0 else [])


def naive(books, legs, members, side, rng):
    reps = {s: Replay(books_by_sym(books, s)) for s in legs}
    order = rng.permutation(len(members))
    delays = np.sort(rng.uniform(0, 2, size=len(members)))
    prices = [None] * len(members)
    for pos, i in enumerate(order):
        total = 0.0
        for s in legs:
            got, cost = reps[s].fill(float(delays[pos]), side, members[i])
            if got < members[i] - 1e-9:
                return None  # the book ran out: over capacity
            total += cost / got
        prices[i] = total
    return prices


def routed(books, legs, q, side, rng):
    reps = {s: Replay(books_by_sym(books, s)) for s in legs}
    start = float(rng.uniform(0, 5))
    left = {s: float(q) for s in legs}
    got = {s: [0.0, 0.0] for s in legs}
    t = start
    while t < start + 20 and any(v > 0 for v in left.values()):
        for s in legs:
            lv = reps[s].levels(t, side)
            if not lv or left[s] <= 0:
                continue
            best = lv[0][0]
            band = [sz for px, sz in lv if (px >= best * 0.99 if side == "sell" else px <= best * 1.01)]
            limit = best * (0.98 if side == "sell" else 1.02)  # slippage cap per child order
            g, c = reps[s].fill(t, side, min(left[s], max(1.0, 0.5 * sum(band))), limit)
            left[s] -= g
            got[s][0] += g
            got[s][1] += c
        t += 2
    for s in legs:  # the rest goes at once, so nobody is left holding one leg
        if left[s] > 0:
            g, c = reps[s].fill(min(t, start + 20), side, left[s])
            if g < left[s] - 1e-9:
                return None, start
            got[s][0] += g
            got[s][1] += c
    return sum(c / g for g, c in got.values()), start


def books_by_sym(books, sym):
    return {k: v[sym] for k, v in books.items() if sym in v}


def main():
    os.makedirs(OUT, exist_ok=True)
    rng = np.random.default_rng(11)
    # self-check of the fairness rule
    a = allocate([100, 300, 600], 550, rng)
    assert sum(a) == 550 and all(abs(x - q * 0.55) < 1 for x, q in zip(a, [100, 300, 600])), a
    snaps = load_books()
    results = []
    for (M, u, st), books in sorted(snaps.items()):
        if -1 not in books or len(books[-1]) < 2:
            continue
        legs = sorted(books[-1])
        if any(len(books_by_sym(books, s)) < 20 for s in legs):
            continue
        mid0 = sum(Replay(books_by_sym(books, s)).mid(-1) for s in legs)
        for side in ("sell", "buy"):
            for q in CROWDS:
                members = crowd(rng, q)
                nv = naive(books, legs, members, side, rng)
                rt, start = routed(books, legs, q, side, rng)
                if nv is None or rt is None:
                    results.append({"M": M, "u": u, "st": st, "side": side, "q": q, "over_capacity": True})
                    continue
                sign = 1 if side == "sell" else -1
                slip = [sign * (mid0 - p) / mid0 * 100 for p in nv]  # % of premium lost vs the mid 1 s before
                avg_naive = sum(s * m for s, m in zip(slip, members)) / sum(members)
                slip_rt = sign * (mid0 - rt) / mid0 * 100
                results.append({"M": M, "u": u, "st": st, "side": side, "q": q, "over_capacity": False,
                                "minute": int((M // 60_000_000) % 60), "members": len(members),
                                "naive_avg": avg_naive, "naive_first": min(slip), "naive_last": max(slip),
                                "routed": slip_rt, "saving": avg_naive - slip_rt, "start_s": start})
    summary = defaultdict(list)
    for r in results:
        summary[(r["u"], r["st"], r["side"], r["q"])].append(r)
    table = []
    for (u, st, side, q), rs in sorted(summary.items()):
        ok = [r for r in rs if not r["over_capacity"]]
        if not ok:
            continue
        table.append({"u": u, "st": st, "side": side, "q": q, "cases": len(rs), "over_capacity": len(rs) - len(ok),
                      "naive_avg_median": round(statistics.median(r["naive_avg"] for r in ok), 2),
                      "naive_spread_first_to_last_median": round(statistics.median(r["naive_last"] - r["naive_first"] for r in ok), 2),
                      "routed_median": round(statistics.median(r["routed"] for r in ok), 2),
                      "saving_median": round(statistics.median(r["saving"] for r in ok), 2),
                      "share_routing_helped": round(sum(r["saving"] > 0 for r in ok) / len(ok), 2)})
    json.dump({"refill_s": REFILL_S, "table": table, "cases": results}, open(os.path.join(OUT, "router.json"), "w"), indent=1)
    for row in table:
        print(row)


if __name__ == "__main__":
    main()
