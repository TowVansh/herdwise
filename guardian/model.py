"""The impact model on live books: what a crowd of Q contracts per leg pays at the firing.

Trained in proto/impact.py on Delta's recorded order books (LightGBM quantiles P10/P50/P90). It learns how the cost of
a crowd changes between the book you can see now and the book at the firing, on top of a plain walk of the book.
Here the same features are built from Delta's live books, so the model runs on live market data.

Costs are fractions of the structure's premium (sum of the legs' mid prices):
  walk(q)    walking today's book with q contracts per leg, vs the mid (no AI)
  extra(q)   extra cost of q vs a 10-contract order: the impact model's target
  total(q)   cost vs the mid = walk(10) + extra(q): what the trader pays vs the fair price
"""
import json
import math
import os
from datetime import timedelta

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.environ.get("GUARDIAN_MODEL_DIR", os.path.join(HERE, "..", "proto", "out"))
FEATURES = ["u_eth", "strangle", "sell", "logq", "q_top1", "q_top5", "q_top10", "q_depth1", "spread_now",
            "premium_pct", "hours_to_exp", "minute", "is_hour", "is_roll", "is_algotest", "rv_1m", "rv_15m", "baseline"]
BASE_Q = 10
TRAIN_MAX_Q = 50_000  # largest crowd in the training grid


def walk(levels, q):
    """Average fill price for q contracts against these levels, or None if the book runs out."""
    got = cost = 0.0
    for px, sz in levels:
        take = min(sz, q - got)
        got, cost = got + take, cost + take * px
        if got >= q - 1e-9:
            return cost / got
    return None


def worst_price(levels, q):
    """The last price touched when q contracts walk the book: what the last members of a herd pay."""
    got = 0.0
    for px, sz in levels:
        got += sz
        if got >= q - 1e-9:
            return px
    return None


def fillable_within(levels, limit, side):
    """Contracts available at prices no worse than the limit."""
    ok = (lambda px: px >= limit) if side == "sell" else (lambda px: px <= limit)
    return sum(sz for px, sz in levels if ok(px))


def leg_mid(leg):
    return (leg.bids[0][0] + leg.asks[0][0]) / 2 if leg.bids and leg.asks else None


class Impact:
    def __init__(self, model_dir=MODEL_DIR):
        import lightgbm as lgb
        self.models = {k: lgb.Booster(model_file=os.path.join(model_dir, f"impact_{k}.txt")) for k in ("p10", "p50", "p90")}
        for m in self.models.values():
            assert m.feature_name() == FEATURES, "model features differ from guardian/model.py"
        mp = os.path.join(model_dir, "impact_metrics.json")
        self.metrics = json.load(open(mp)) if os.path.exists(mp) else {}

    def book_state(self, snap, side):
        """Book features of the structure, as proto/extract.py computes them from the recorded books."""
        legs = snap.legs
        if any(not leg.bids or not leg.asks for leg in legs):
            return None
        mids = [leg_mid(leg) for leg in legs]
        premium = sum(mids)
        book = "bids" if side == "sell" else "asks"
        top = {k: min(sum(sz for _, sz in getattr(leg, book)[:k]) for leg in legs) for k in (1, 5, 10)}
        depth1 = sum(sum(sz for px, sz in leg.bids if px >= leg.bids[0][0] * 0.99) +
                     sum(sz for px, sz in leg.asks if px <= leg.asks[0][0] * 1.01) for leg in legs)
        spread = sum(leg.asks[0][0] - leg.bids[0][0] for leg in legs) / premium
        return {"mids": mids, "premium": premium, "top": top, "depth1": depth1, "spread": spread}

    def walk_cost(self, snap, side, q, state):
        """walk(q): cost vs the mid of q contracts per leg on today's book, fraction of premium (inf if it runs out)."""
        total = 0.0
        for leg, mid in zip(snap.legs, state["mids"]):
            px = walk(leg.bids if side == "sell" else leg.asks, q)
            if px is None:
                return math.inf
            total += (mid - px) if side == "sell" else (px - mid)
        return total / state["premium"]

    def last_member_cost(self, snap, side, q, state):
        total = 0.0
        for leg, mid in zip(snap.legs, state["mids"]):
            px = worst_price(leg.bids if side == "sell" else leg.asks, q)
            if px is None:
                return math.inf
            total += (mid - px) if side == "sell" else (px - mid)
        return total / state["premium"]

    def curve(self, snap, side, qs, fire_at, rv=(np.nan, np.nan)):
        qs = list(qs)
        """Predicted total cost (P10, P50, P90) and the plain walk for each q, at the firing time fire_at."""
        state = self.book_state(snap, side)
        if state is None:
            return None
        base = self.walk_cost(snap, side, BASE_Q, state)
        walks = np.array([self.walk_cost(snap, side, q, state) for q in qs])
        extra = walks - base
        hours = max((snap.expiry - fire_at).total_seconds() / 3600, 0.0)
        mnt = fire_at.minute
        rows = []
        for q, e in zip(qs, extra):
            rows.append([int(snap.u == "ETH"), int(snap.structure == "strangle"), int(side == "sell"), math.log10(q),
                         q / max(state["top"][1], 1), q / max(state["top"][5], 1), q / max(state["top"][10], 1),
                         q / max(state["depth1"], 1), state["spread"], state["premium"] / snap.spot * 100, hours, mnt,
                         int(mnt == 0), int(mnt == 0 and fire_at.hour == 12), int(mnt == 55 and fire_at.hour == 12),
                         rv[0], rv[1], e if math.isfinite(e) else np.nan])
        X = np.array(rows, dtype=float)
        pred = {k: extra + m.predict(X) for k, m in self.models.items()}
        lo = np.minimum.reduce([pred["p10"], pred["p50"], pred["p90"]])
        hi = np.maximum.reduce([pred["p10"], pred["p50"], pred["p90"]])
        mid = np.clip(pred["p50"], lo, hi)
        # A bigger crowd walks further into the same book, so its average cost can't be lower: the three quantile
        # models are trained separately and can wiggle, so each curve is made non-decreasing in q (q sorted).
        order = np.argsort(qs, kind="stable")
        for arr in (lo, mid, hi):
            vals = arr[order]
            finite = np.isfinite(vals)
            vals[finite] = np.maximum.accumulate(vals[finite])
            arr[order] = vals
        out = []
        for i, q in enumerate(qs):
            if not math.isfinite(walks[i]):
                out.append({"q": q, "walk": None, "p10": None, "p50": None, "p90": None, "over": True})
                continue
            small = q < BASE_Q  # below the 10-contract base the walk itself is the answer
            p10, p50, p90 = (walks[i],) * 3 if small else (base + max(lo[i], 0), base + max(mid[i], 0), base + max(hi[i], 0))
            out.append({"q": q, "walk": walks[i], "p10": p10, "p50": max(p50, p10), "p90": max(p90, p50), "over": False})
        return {"points": out, "base": base, "state": state, "hours_to_exp": hours}

    def at(self, snap, side, q, fire_at, rv=(np.nan, np.nan)):
        c = self.curve(snap, side, [q], fire_at, rv)
        return None if c is None else {**c["points"][0], "base": c["base"], "state": c["state"],
                                       "hours_to_exp": c["hours_to_exp"]}

    def capacity(self, snap, side, limit, fire_at, rv=(np.nan, np.nan), q_max=1_000_000, quantile="p90"):
        """Largest crowd (contracts per leg) whose predicted cost stays at or under the limit."""
        qs = sorted({int(round(x)) for x in np.logspace(0, math.log10(q_max), 160)})
        c = self.curve(snap, side, qs, fire_at, rv)
        if c is None:
            return 0
        best = 0
        for p in c["points"]:
            if p["over"] or p[quantile] > limit:
                break
            best = p["q"]
        return best


def next_top_of_hour(now):
    return (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
